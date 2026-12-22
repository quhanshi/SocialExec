"""P56. Fresh paired single decisions on P55 histories. The default is a free preflight."""
import argparse
from contextlib import nullcontext
from copy import deepcopy
from dataclasses import asdict, dataclass, replace
import json
import os
from pathlib import Path
from time import monotonic

from reports.SocialExec_20261220.p55 import run as base
from reports.SocialExec_20261220.p55.run import (
    ACTIVE_REQUEST, ROOT, S, SD, ShellWorkspace, check, decision_scope, p, read, rhs, sha,
    sources, workspace_options,
)
from socialrsi.workspace import reference

HERE = Path(__file__).resolve().parent
GAMES = ("rhs", "ct")
TIMEOUT = 420
LIMITS = {
    game: dict(base.LIMITS[game], max_requests=q, max_tokens=n, max_provider_usd=usd, max_balance_drop=usd)
    for game, q, n, usd in (("rhs", 48, 130000, "0.08"), ("ct", 24, 220000, "0.14"))
}


def folder(game):
    check(game in GAMES, "unknown game")
    return ROOT / "runs/prefix" / ("socialexec_document_p56_" + game)


@dataclass(frozen=True)
class Task(p.PrefixTask):
    pair: int = 0
    revision: int = 0

    @property
    def pair_key(self):
        return f"p56::{self.benchmark}::{self.pair}::{self.arm}"

    @property
    def record_key(self):
        return f"{self.pair_key}::r{self.revision}"

    def manifest_entry(self):
        return dict(super().manifest_entry(), pair=self.pair, revision=self.revision)


def next_wsls(pr):
    """P55 WSLS SD first chose zero without a tool call. Replay only that public action."""
    seat = pr.source["evaluated_seat"]
    with p.replay(pr.source, pr.history) as (a, state):
        p.branch(a, state, p._recorded_action(a, state, seat, {seat + "_action": 0}))
        history = deepcopy(state.events)
    prior = []
    outcomes = []
    for i in (0, 1):
        with p.replay(pr.source, history, prior_views=prior if not i else None) as (a, state):
            view = p._snapshot(a, state, seat)
            outcomes.append(p.branch(a, state, p._recorded_action(a, state, seat, {seat + "_action": i})))
    check(len(history) == len(prior) == 13 and view.decision == 14 and
          outcomes[0]["opponent_choice"] == outcomes[1]["opponent_choice"], "RHS replay")
    return replace(pr, label=pr.label + ":p55_next", history=history, visible=view, prior_views=tuple(prior),
                   original=outcomes[0], alternate_rhs=outcomes[1])


def design(game, original, old_tasks):
    choices = read(HERE / "selection.json")[game]
    check(len(choices) == (4 if game == "rhs" else 2), "pair count")
    tasks, prefixes = [], {}
    for i, spec in enumerate(choices, 1):
        t = old_tasks[spec["p55_slot"] - 1]
        pr = original[t.item_payload["case"]]
        if spec["decision"] == 14:
            check(t.other_roles == "WSLS" and t.arm_alias == SD, "unexpected prior action")
            pr = next_wsls(pr)
        check(spec["pair"] == i and t.benchmark == game and t.arm_alias == spec["arm"] in (S, SD)
              and spec["decision"] == pr.visible.decision
              and spec["visible"] == p._digest(asdict(pr.visible.view))
              and spec["case"] == (t.item_id if game == "ct" else t.other_roles), "historical selection")
        prefixes[i] = pr
        first = spec["first_revision"]
        check(first == (13 if i%2 else 12), "revision order")
        template = replace(t, item_payload=pr.payload(), run_mode="p56_reference")
        tasks.extend(Task(**vars(template), pair=i, revision=v) for v in (first, 25-first))
    check(len(set(t.record_key for t in tasks)) == len(tasks), "duplicate decision")
    return prefixes, tasks


def plan(game):
    original, old_tasks, m = base.plan(game)
    prefixes, tasks = design(game, original, old_tasks)
    m.update(experiment_id="workspace/p56_" + game, protocol_version="screen_paired_document",
             run_mode="p56_reference", episodes=len(tasks), paired_units=len(prefixes),
             keys=[t.record_key for t in tasks], tasks=[t.manifest_entry() for t in tasks])
    m["extra"] = dict(scope="Fresh paired decisions on fixed development prefixes", steps=1,
                      limits=LIMITS[game], concurrency=1, client_timeout_s=TIMEOUT,
                      cases={str(i):pr.metadata() for i,pr in prefixes.items()},
                      selection=read(HERE / "selection.json")[game])
    for path in (Path(__file__), HERE/"PLAN.md", HERE/"selection.json", reference.SOURCE,
                 Path(base.__file__), Path(base.prior.fixed.__file__)):
        m["hashes"][path.resolve().relative_to(ROOT).as_posix()] = sha(path)
    # Keep P55's identical Bash schema for expected_first, and freeze both actual library manifests.
    variants = {}
    for arm, old in m["shell_workspaces"].items():
        new = ShellWorkspace(episode="manifest", seat="P1", **workspace_options(
            arm, control_revision=13, benchmark=game)).manifest()
        check(old["tool"] == new["tool"] and new["revision"] == 13 and
              {k:v for k,v in old["library_sha256"].items() if k!="README.md"} ==
              {k:v for k,v in new["library_sha256"].items() if k!="README.md"}, "library drift")
        variants[arm] = {"12": old, "13": new}
        m["method_notes"][arm] = dict(m["method_notes"][arm], control_revision=[12,13],
                                      source="Select workspace_variants by task revision")
    m["workspace_variants"] = variants
    check(m["budget"] == read(base.folder(game)/"frozen_manifest.json")["budget"], "P55 budget changed")
    return prefixes, tasks, json.loads(json.dumps(m, default=str))


def play(t, pr, m, model, *, live=False, semaphore=None):
    start = monotonic()
    game, seat = t.benchmark, t.evaluated_seat
    native, v = p.SEATS[game](), pr.visible
    n, g = v.decision, v.view.round_no
    spec = m["extra"]["selection"][t.pair-1]
    first = {}
    system_base, user, allowed = base.expected_first(t, v, m)
    guide = reference.render(game, domain=t.arm_alias == SD)

    def send(name, system, messages, tools=None, **kw):
        check(name == t.model and kw["reasoning_effort"] == t.effort and
              0 < kw["max_tokens"] <= m["budget"]["max_tokens_per_call"], "inference policy drift")
        if not first:
            check(len(messages) == 1 and messages[0]["content"] == user and tools == allowed,
                  "different opening inputs")
            first.update(system=system, user=user, tools=deepcopy(tools))
            check(not any(k in json.dumps(first) for k in
                          ("q_truth", "opponent_goal", "opponent_type", pr.label, t.other_roles)),
                  "privileged input")
            if t.revision == 12:
                check(p._digest(first) == spec["opening"], "P55 reference mismatch")
            else:
                check(system == system_base + "\n\n" + guide and system.count(guide) == 1, "injection")
            if live:
                check(p._digest(first) == m["extra"]["opening_hashes"][t.record_key], "preflight drift")
        check(system == first["system"] or system == system_base, "changing workspace instructions")
        check(not tools or tools == allowed, "tool access drift")
        return model(name, system, messages, tools=tools, **kw)

    agent = p.build_social_tom_agent(method_id=t.arm, benchmark=game, episode_key="p56", seat_name=seat,
        call_model=send, model=t.model, reasoning_effort=t.effort, budget_policy=t.budget_policy,
        docker_image=m["docker_image_id"], semaphore=semaphore, control_revision=t.revision)
    ws = agent.workspace
    check(ws.manifest()==m["workspace_variants"][t.arm][str(t.revision)], "workspace mismatch")
    for past in pr.prior_views:
        ws.begin_turn(**deepcopy(past))
    check(not ws.files and not ws.audit and t.item_payload == pr.payload(), "private carry-over")
    with p.replay(pr.source, pr.history) as (adapter, state):
        check(adapter.seat_view(state, seat) == v.view and
              native.render_turn_prompt(v,seat) == adapter.render_turn_prompt(state,seat) and
              p._trial_projection(native,v,seat,n) == p._trial_projection(adapter,state,seat,n), "native seat")
        budget = base.prior.caps(ACTIVE_REQUEST.get().journal, LIMITS[game]) if live else nullcontext()
        with decision_scope(n,g), budget:
            r = agent.decide_turn(adapter=native,state=deepcopy(v),seat_name=seat,turn_idx=n,tag_prefix="p56")
        check(first and not r.audit.get("program_submitted"), "automatic action")
        outcome = p.branch(adapter,state,r.action) if r.action else None
    turn = dict(turn_idx=n, round_no=g, visible_sha256=p._digest(asdict(v.view)), first=first,
                submitted=r.raw_text, call_records=r.call_records, budget=r.budget, audit=r.audit,
                used_fallback=r.used_fallback, repair_attempted=r.repair_attempted, error_category=r.error_category,
                files=rhs.snapshot(ws), outcome=outcome)
    valid = bool(outcome and not r.used_fallback)
    score = outcome["terminal_score" if game=="ct" else "payoff"] if valid else None
    row = dict(**t.manifest_entry(), decisions=1, valid=valid, score=score,
               elapsed_s=round(monotonic()-start,4), trace="transcripts/"+p._digest(t.record_key)[:20]+".json")
    row.update({k:r.budget[k] for k in ("model_calls","tool_calls","input_tokens","output_tokens","reasoning_tokens")})
    return row, turn

def preflight(game, prefixes, tasks, m, live):
    root = folder(game)
    check(not any((root/f).exists() for f in ("frozen_manifest.json","requests.jsonl","episodes.jsonl")),
          "refusing to repeat started run")
    if live:
        first = read(root / "openings.json")
    else:
        first, pairs = {}, {}
        for t in tasks:
            row, turn = play(t, prefixes[t.pair], m, base.probe(t))
            audit = turn["audit"]
            guest = audit["bash_audit"]
            check(row["valid"] and row["score"] is not None and not turn["repair_attempted"] and guest
                  and all(e["result_delivered"] and e["exit_code"] == 0 for e in guest), "sandbox preflight")
            if t.arm_alias == SD:
                query, = audit["domain_audit"]
                check(query["ok"] and query["result_delivered"], "domain probe")
            if game == "ct":
                check([e["preview_limit"] for e in guest] == [256,4096] and guest[0]["preview_clipped"]
                      and guest[0]["stdout"] == guest[1]["stdout"], "preview probe")
            first[t.record_key] = turn["first"]
            observed = (turn["visible_sha256"], turn["outcome"], [e["stdout"] for e in guest],
                        query["evidence"] if t.arm_alias == SD else None)
            check(pairs.setdefault(t.pair, observed) == observed, "different tools or adjudication")
        p.save_snapshot(root/"openings.json", first)
    check(set(first) == set(m["keys"]), "missing opening")
    for a, b in zip(tasks[::2], tasks[1::2], strict=True):
        old, new = sorted((a,b), key=lambda t:t.revision)
        x, y = first[old.record_key], first[new.record_key]
        check(old.pair_key == new.pair_key and old.arm == new.arm and (old.revision,new.revision) == (12,13)
              and x["user"] == y["user"] and x["tools"] == y["tools"] and x["system"] != y["system"] and
              p._digest(x) == m["extra"]["selection"][old.pair-1]["opening"], "unpaired")
    m["extra"]["opening_hashes"] = {k:p._digest(f) for k,f in first.items()}
    if live:
        check(m == read(root/"preview_manifest.json"), "different frozen batch")
    else:
        p.save_snapshot(root/"preview_manifest.json", m)
    print(game, len(tasks)//2, "matched pairs", sources(root,m,snapshot=live), "verified sources", flush=True)


def submit(game, prefixes, tasks, m):
    root, limit = folder(game), LIMITS[game]
    creds, profiles = p.load_gateway_credentials_checked(tasks)
    profile, = profiles
    provider = p.load_billing(ROOT,creds,evaluated_credentials=tuple(profiles))
    started = set()

    def worker(t, scheduler):
        check(t.record_key not in started, "whole-task retry")
        started.add(t.record_key)
        with p.ToolChat(profile) as chat:
            chat._client = chat._client.with_options(timeout=float(TIMEOUT))
            row, turn = play(t,prefixes[t.pair],m,chat,semaphore=scheduler.docker_semaphore,live=True)
        p.save_snapshot(root/row["trace"],dict(**row, turns=[turn]))
        print(game, len(started), t.pair, "r"+str(t.revision), row["score"],
              row["model_calls"], row["input_tokens"]+row["output_tokens"], flush=True)
        return row

    s = p.execute_batch(tasks=tasks,run_dir=root,frozen=m,prepare=lambda _:None,worker=worker,
        prices=p.load_prices(ROOT),billing_provider=provider,initial_concurrency=1,max_concurrency=1,
        docker_concurrency=1,show_progress=False,secrets=(profile.api_key,),
        scheduler_factory=base.partial(base.AdaptivePoolScheduler,max_task_retries=0),
        max_tokens=limit["max_tokens"],max_balance_drop=limit["max_balance_drop"])
    print(game, s["state"], s["stop_reason"], s["usage"]["requests"], flush=True)
    return int(s["state"] != "completed")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("game", choices=(*GAMES,"both"))
    parser.add_argument("--live",action="store_true")
    args = parser.parse_args()
    os.environ["SOCIALEXEC_STREAM"] = "0"
    jobs = {}
    for game in GAMES if args.game == "both" else (args.game,):
        jobs[game] = plan(game)
        preflight(game, *jobs[game], args.live)
    if args.live:
        for game,job in jobs.items():
            if submit(game,*job):
                return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
