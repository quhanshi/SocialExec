"""Read-only RHS intervention. Default mode never contacts the gateway."""
import argparse
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import json
from pathlib import Path
from time import monotonic

from reports.SocialExec_20261220.p24.witness import DIGEST, RUN as PRIOR
from socialrsi.experiments import social_tom_prefix as p
from socialrsi.experiments.resources import ROOT, sha256_file
from socialrsi.experiments.social_tom_suite import _docker_image_id
from socialrsi.runtime.accounting import decision_scope
from socialrsi.workspace.shell import ShellWorkspace
from socialrsi.workspace.shell_backend import ShellBackend
from socialrsi.workspace.unified import check_ready

HERE = Path(__file__).resolve().parent
RUN = ROOT / "runs/prefix/socialexec_intervention_p25"
PROGRAM = HERE.parent / "p24/observed_program.txt"
CASES = ("p2:rhs_s03:seeker:WSLS:C1:10", "p2:rhs_s03:seeker:ToM2:A:10",
         "p2:rhs_s04:seeker:WSLS:A:10", "p2:rhs_s04:seeker:ToM2:A:10",
         "p2:rhs_s05:seeker:WSLS:C:10", "p2:rhs_s05:seeker:ToM2:A:10")
FIELDS = {"full": ("note_round_9", "auto.py", "stdout_round_10"),
          "code": ("note_round_9", "auto.py"), "note": ("note_round_9",), "empty": ()}
ARMS = tuple(FIELDS)
LIMITS = {"max_balance_drop": "0.30", "max_tokens": 200000}
CONCURRENCY = 3
MODE = "readonly_intervention"
HEADER = ("\n\nOptional private material may be wrong. Any note is from before round 9 was played. "
          "Use your own judgment and return the requested JSON only.\n")


def check(ok, why):
    if not ok:
        raise ValueError(why)


def read(path):
    return json.loads(path.read_bytes())


def archive():
    m = read(PRIOR / "frozen_manifest.json")
    row, = [r for r in p.read_jsonl(PRIOR / "episodes.jsonl")
            if r["arm_alias"] == "SocialExec" and r["case"] == CASES[0].rsplit(":", 1)[0] + ":8"]
    path = PRIOR / row["trace"]
    trace = read(path)
    check(trace["record_key"] == row["record_key"] in m["keys"], "P24 identity")
    turns = trace["turns"]
    create = turns[1]["audit"]["bash_audit"][-1]
    auto = turns[2]["audit"]["bash_audit"][0]
    check(sha256_file(PROGRAM) == create["changed"]["auto.py"] == DIGEST, "unexpected source")
    check(auto["scheduled_check"] and auto["command"] == "python auto.py", "P24 automatic execution")
    check(_docker_image_id(m["docker_image"]) == m["docker_image_id"] and m["docker_image_id"], "P24 image")
    return m, turns, sha256_file(path)


def materialize(prefix, old, turns):
    """Replay a pinned guest, exposing only the stale note and current stdout separately."""
    source = PROGRAM.read_bytes()
    check(sha256(source).hexdigest() == DIGEST, "program changed")
    ws = ShellWorkspace(episode="probe", seat="seeker", unified_mode=True,
                        backend=ShellBackend(image=old["docker_image_id"]))
    check(ws.manifest() == old["shell_workspaces"]["socialexec"], "guest changed")
    for view in prefix.prior_views:
        ws.begin_turn(**deepcopy(view))
    ws.files["auto.py"] = source
    current = p._trial_projection(p.SEATS["rhs"](), prefix.visible, "seeker", 10)
    history = prefix.visible.history
    check(len(history) == 9 and current["public_moves"] == history, "history")
    natural = prefix.label == CASES[0]
    if natural:
        check(prefix.metadata()["visible_sha256"] == turns[2]["visible_sha256"], "P24 observation")
        for turn, move in zip(turns[:2], history[-2:], strict=True):
            o = turn["outcome"]
            check((o["choice"], o["opponent_choice"], o["payoff"]) ==
                  (move["my_choice"], move["opponent_choice"], move["my_payoff"]), "P24 continuation")
    data = {"auto.py": source.decode()}
    for n in (9, 10):
        if n == 10:
            ws.begin_turn(**current)
        ws.dispatch("bash", {"command": "python auto.py"}, scheduled=n == 10)
        event = ws.audit[-1]
        check(ws.round == n and check_ready(ws.files, ws.audit) and event["armed_sha256"] == DIGEST
              and not event["stderr"] and event["exit_code"] == 0, "guest did not pass")
        h = history[:n-1]
        fit = sum(a["my_choice"] != b["opponent_choice"] for a, b in zip(h, h[1:]))
        pred = 1 - h[-1]["my_choice"]
        check(event["stdout"].strip() == f"WSLS_fit={fit}/{n-2} pred_opp={pred} action={pred}", "guest output")
        if natural:
            original = turns[n-8]["audit"]["bash_audit"][-1 if n == 9 else 0]
            check(original["result_delivered"] and original["armed_sha256"] == DIGEST
                  and original["input_sha256"] == event["input_sha256"] and original["stdout"] == event["stdout"]
                  and original["changed"][".notes.json"] == sha256(ws.files[".notes.json"]).hexdigest(),
                  f"P24 receipt, inputs or note changed at {n}")
        if n == 9:
            data["note_round_9"] = json.loads(ws.files[".notes.json"])
            check(set(data["note_round_9"]) == {"fact", "hypothesis", "question"}, "note fields")
        else:
            data["stdout_round_10"] = event["stdout"].strip()
    return data


class Probe(p.SEATS["rhs"]):
    def __init__(self, data, arm):
        self.block = {key: data[key] for key in FIELDS[arm]}

    def render_turn_prompt(self, state, seat_name):
        system, messages = super().render_turn_prompt(state, seat_name)
        check(len(messages) == 1 and messages[0]["role"] == "user", "native message structure")
        messages[0]["content"] += HEADER + json.dumps(self.block, separators=(",", ":"))
        return system, messages


def plan():
    old, turns, trace_sha = archive()
    args = p.parse_args(["--dry-run", "--prior-views", "--run-dir", str(RUN), "--arms", "A",
                         "--model", old["model"], "--effort", old["effort"], "--repeats", "2",
                         "--concurrency", str(CONCURRENCY), *[x for c in CASES for x in ("--case", c)]])
    prefixes, base, m = p.plan(args)
    check(len({p._digest(pr.visible.history) for pr in prefixes.values()}) == 6, "duplicate histories")
    check(m["budget"] == old["budget"] and m["upstream"] == old["upstream"], "budget or RHS changed")
    print("Verified six native histories and both action branches.", flush=True)
    data, prompts = {}, {}
    for label, pr in prefixes.items():
        data[label] = materialize(pr, old, turns)
        prompts[label] = {a: p._digest(Probe(data[label], a).render_turn_prompt(pr.visible, "seeker"))
                          for a in ARMS}
    check(len({h for x in prompts.values() for h in x.values()}) == 24, "duplicate prompts")
    caps = dict(max_model_calls_per_turn=1, max_private_steps_per_turn=0,
                max_tool_calls_per_turn=0, max_subcalls_per_turn=0)
    tasks = []
    for i, t in enumerate(base):
        shift = i % len(ARMS)
        for arm in ARMS[shift:] + ARMS[:shift]:
            tasks.append(replace(t, arm=arm, arm_alias=arm, run_mode=MODE, budget_policy=replace(t.budget_policy, **caps)))
    m.update(experiment_id="workspace/rhs_intervention", protocol_version="screen_rhs_intervention_v1",
             benchmark="rhs", run_mode=MODE, arms=list(ARMS), method_notes=FIELDS, episodes=len(tasks),
             tasks=[t.manifest_entry() for t in tasks], keys=[t.record_key for t in tasks])
    m["budget"].update(caps)
    m["extra"].update(scope="Read-only round 10, one fresh text decision", natural=CASES[0], limits=LIMITS,
                      p24_trace_sha256=trace_sha, offline_image=old["docker_image_id"], concurrency=CONCURRENCY,
                      guest=old["shell_workspaces"]["socialexec"], prompt_sha256=prompts)
    for path in (Path(__file__).resolve(), HERE / "PLAN.md", PROGRAM, PROGRAM.with_name("witness.py"),
                 ROOT / "src/socialrsi/workspace/unified.py"):
        m["hashes"][path.relative_to(ROOT).as_posix()] = sha256_file(path)
    check(len(set(m["keys"])) == 48 and m["paired_units"] == 12, "incomplete pairs")
    return prefixes, data, tasks, m


def sample(task, prefixes, data, manifest, model):
    start = monotonic()
    key = task.item_payload["case"]
    pr = prefixes[key]
    digest = manifest["extra"]["prompt_sha256"][key][task.arm]

    def checked(name, system, messages, **kwargs):
        check(name == task.model and kwargs["tools"] is None and p._digest((system, messages)) == digest,
              "unexpected request")
        return model(name, system, messages, **kwargs)

    agent = p.build_social_tom_agent(method_id="A", benchmark="rhs", seat_name="seeker", episode_key="probe",
                                    call_model=checked, model=task.model, reasoning_effort=task.effort,
                                    budget_policy=task.budget_policy, semaphore=None)
    with decision_scope(10, 10):
        result = agent.decide_turn(adapter=Probe(data[key], task.arm), state=deepcopy(pr.visible),
                                   seat_name="seeker", turn_idx=10, tag_prefix="probe")
    check(result.budget["model_calls"] == 1 and not result.budget["tool_calls"]
          and not result.repair_attempted and not result.used_fallback, "non-single decision")
    choice = result.action.payload["action"] if result.action else None
    outcomes = {o["choice"]: o for o in (pr.original, pr.alternate_rhs)}
    check(set(outcomes) == {0, 1}, "binary scoring")
    return {**task.manifest_entry(), "prompt_sha256": digest, "elapsed_s": round(monotonic()-start, 3),
            "parse_failed": choice is None, "error_category": result.error_category, "choice": choice,
            "prediction": 1-pr.visible.history[-1]["my_choice"], "opponent_choice": pr.original["opponent_choice"],
            "payoff": outcomes.get(choice, {}).get("payoff"),
            **{k: result.budget[k] for k in ("input_tokens", "output_tokens", "reasoning_tokens",
                                            "model_calls", "tool_calls", "cost_usd")}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    check(not (RUN / "frozen_manifest.json").exists(), "P25 already frozen")
    prefixes, data, tasks, m = plan()
    preview = RUN / "preview_manifest.json"
    if not args.live:
        for t in tasks:
            def fake(*args, **kwargs):
                return dict(text=json.dumps({"action": t.repeat}), usage={"input_tokens": 1, "output_tokens": 1})
            r = sample(t, prefixes, data, m, fake)
            check(r["choice"] == t.repeat and r["payoff"] == (1 if t.repeat == r["opponent_choice"] else -1),
                  "scripted action mismatch")
        p.save_snapshot(preview, m)
        print("48 scripted choices verified with 24 distinct prompts, 0 model calls.")
        return
    check(read(preview) == json.loads(json.dumps(m, default=str)), "preflight changed")
    credentials, profiles = p.load_gateway_credentials_checked(tasks)
    billing = p.load_billing(ROOT, credentials, evaluated_credentials=tuple(profiles))
    profile, = profiles

    def worker(task, scheduler):
        with p.ToolChat(profile) as model:
            return sample(task, prefixes, data, m, model)

    result = p.execute_batch(tasks=tasks, run_dir=RUN, frozen=m, prepare=lambda _: None, worker=worker,
                             prices=p.load_prices(ROOT), billing_provider=billing, initial_concurrency=CONCURRENCY,
                             max_concurrency=CONCURRENCY, docker_concurrency=1, show_progress=False,
                             secrets=(profile.api_key,), **LIMITS)
    print({k: result[k] for k in ("state", "completed_now", "pending", "error_count", "stop_reason")})
    return int(result["state"] != "completed")


if __name__ == "__main__":
    raise SystemExit(main())
