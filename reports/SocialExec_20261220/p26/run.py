"""Two-turn RHS continuations. Only --live can contact the model."""
import argparse
from copy import deepcopy
from dataclasses import asdict, replace
from hashlib import sha256
import json
from pathlib import Path
from time import monotonic

from reports.SocialExec_20261220.p25 import run as prev
from reports.SocialExec_20261220.p25.run import DIGEST, PROGRAM, check, read
from socialrsi.agents.social_tom.methods import extract_json_object
from socialrsi.experiments import social_tom_prefix as p
from socialrsi.experiments.resources import ROOT, sha256_file
from socialrsi.runtime.accounting import decision_scope
from socialrsi.workspace.unified import check_ready

HERE = Path(__file__).resolve().parent
RUN = ROOT / "runs/prefix/socialexec_revision_p26"
ANCHORS = tuple(prev.CASES[i] for i in (3, 5, 0))
ARMS = ("carry", "fresh")
LIMITS = {"max_tokens": 300000, "max_balance_drop": "0.35"}
SEAT = "seeker"
STEPS = 2


def original_rule(history):
    # Independent reduction of the pinned binary hider hypothesis.
    fit = sum(a["my_choice"] != b["opponent_choice"] for a, b in zip(history, history[1:]))
    pred = 1 - history[-1]["my_choice"]
    return pred, f"WSLS_fit={fit}/{len(history)-1} pred_opp={pred} action={pred}"


def resume(base, row):
    """Replay P25's actual action even where the P2 continuation was different."""
    with p.replay(base.source, base.history) as (adapter, state):
        check(adapter.seat_view(state, SEAT) == base.visible.view, "round 10 view")
        public = p._trial_projection(adapter, state, SEAT, 10)
        action = p._recorded_action(adapter, state, SEAT, {"seeker_action": row["choice"]})
        out = p.branch(adapter, state, action)
        check(all(out[k] == row[k] for k in ("choice", "opponent_choice", "payoff")), "round 10 feedback")
        history = deepcopy(state.events)
        visible = p._snapshot(adapter, state, SEAT)
        check(visible.decision == 11 and len(history) == 10, "cursor")
        check(p._trial_projection(adapter, state, SEAT, 11) ==
              p._trial_projection(p.SEATS["rhs"](), visible, SEAT, 11), "public projection")
    label = f"p25:{row['item_id']}:seeker:{row['other_roles']}:full0:11"
    return replace(base, label=label, history=history, visible=visible, prior_views=(*base.prior_views, public))


def blind_branch(prefix):
    outcomes = []
    with p.replay(prefix.source, prefix.history) as (adapter, state):
        for _ in range(STEPS):
            vis = p._snapshot(adapter, state, SEAT)
            pred, _ = original_rule(vis.history)
            action = p._recorded_action(adapter, state, SEAT, {"seeker_action": pred})
            out = p.branch(adapter, state, action)
            outcomes.append({k: out[k] for k in ("choice", "opponent_choice", "payoff")})
    return outcomes


def new_agent(task, model, image, semaphore=None):
    return p.build_social_tom_agent(method_id="SocialExec", benchmark="rhs", seat_name=SEAT,
                                    episode_key="window", call_model=model, model=task.model,
                                    reasoning_effort=task.effort, budget_policy=task.budget_policy,
                                    semaphore=semaphore, docker_image=image)


def restore(base, prefix, task, image, expected_prompt):
    """Rebuild only the two pinned executions. Never restore files from the P2 behavior agent."""
    agent = new_agent(task, None, image)
    ws = agent.workspace
    source = PROGRAM.read_bytes()
    check(sha256(source).hexdigest() == DIGEST, "source changed")
    data = {"auto.py": source.decode()}
    for i, projection in enumerate(prefix.prior_views, 1):
        ws.begin_turn(**deepcopy(projection))
        if i < 9:
            continue
        if i == 9:
            ws.files["auto.py"] = source
        _, e = agent._dispatch_shell("bash", {"command": "python auto.py"}, phase="check" if i == 10 else "bash")
        check(check_ready(ws.files, ws.audit) and e["armed_sha256"] == DIGEST
              and not e["stderr"] and e["stdout"].strip() == original_rule(prefix.visible.history[:i-1])[1],
              f"unexpected historical output at {i}")
        if i == 9:
            data["note_round_9"] = json.loads(ws.files[".notes.json"])
        else:
            data["stdout_round_10"] = e["stdout"].strip()
    prompt = prev.Probe(data, "full").render_turn_prompt(base.visible, SEAT)
    check(p._digest(prompt) == expected_prompt, "P25 full prompt mismatch")
    check(set(ws.files) == {"auto.py", ".notes.json"}, "unexpected work files")
    return ws


def snapshot(ws):
    return dict(auto=sha256(ws.files["auto.py"]).hexdigest() if "auto.py" in ws.files else None,
                armed=check_ready(ws.files, ws.audit),
                notes=ws.files.get(".notes.json", b"")[:4096].decode("utf8", "replace"),
                scripts={k: sha256(v).hexdigest() for k, v in ws.files.items() if k.endswith((".py", ".sh"))})


def plan():
    previous = read(prev.RUN / "frozen_manifest.json")
    old = read(prev.PRIOR / "frozen_manifest.json")
    check(sha256_file(prev.RUN / "frozen_manifest.json") == read(PROGRAM.parent.parent / "p25/summary.json")[
          "manifest_sha256"], "P25 identity")
    args = p.parse_args(["--dry-run", "--prior-views", "--run-dir", str(RUN), "--arms", "SocialExec",
                         "--model", previous["model"], "--effort", previous["effort"], "--repeats", "2",
                         "--concurrency", "2", *[x for c in ANCHORS for x in ("--case", c)]])
    bases, originals, m = p.plan(args)
    check(m["docker_image_id"] and all(m[k] == old[k] for k in ("docker_image_id", "budget", "model", "effort"))
          and m["shell_workspaces"]["socialexec"] == old["shell_workspaces"]["socialexec"], "P24 settings")
    prefixes, fixtures, anchors, specs = {}, {}, {}, {}
    for c, base in bases.items():
        row, = [r for r in p.read_jsonl(prev.RUN / "episodes.jsonl")
                if r["case"] == c and r["arm"] == "full" and r["repeat"] == 0]
        expected = 0 if c == ANCHORS[-1] else 1
        check(base.metadata() == previous["extra"]["cases"][c] and row["record_key"] in previous["keys"]
              and row["prompt_sha256"] == previous["extra"]["prompt_sha256"][c]["full"]
              and row["choice"] == row["prediction"] == expected and row["opponent_choice"] == 0, "anchor")
        prefix = resume(base, row)
        label = prefix.label
        prefixes[label], anchors[c] = prefix, label
        template = next(t for t in originals if t.item_payload["case"] == c)
        ws = restore(base, prefix, template, m["docker_image_id"], row["prompt_sha256"])
        fixtures[label] = ws
        specs[label] = dict(anchor=c, source_record=row["record_key"], record_sha256=p._digest(row),
                            group="confirmed" if expected == 0 else "miss", private=snapshot(ws),
                            history_sha256=p._digest(prefix.history), visible_sha256=p._digest(asdict(prefix.visible.view)),
                            blind=blind_branch(prefix))
    tasks = []
    for i, t in enumerate(originals):
        prefix = prefixes[anchors[t.item_payload["case"]]]
        for arm in ARMS[::(-1 if i % 2 else 1)]:
            tasks.append(replace(t, arm=arm, arm_alias=arm, run_mode="revision_window",
                                 item_payload=prefix.payload()))
    m.update(experiment_id="workspace/rhs_revision", protocol_version="screen_rhs_revision_v1",
             benchmark="rhs", run_mode="revision_window", arms=list(ARMS),
             method_notes={"carry": "SocialExec with P25 program and notes", "fresh": "SocialExec without files"},
             episodes=len(tasks), tasks=[t.manifest_entry() for t in tasks], keys=[t.record_key for t in tasks])
    m["extra"].update(scope="RHS rounds 11 and 12 after P25 full repeat 0", cases=specs, steps=STEPS,
                      limits=LIMITS, concurrency=2, base_method="socialexec")
    for path in (Path(__file__).resolve(), HERE / "PLAN.md", Path(prev.__file__).resolve(), PROGRAM,
                 PROGRAM.with_name("witness.py"), prev.RUN / "frozen_manifest.json", prev.RUN / "episodes.jsonl"):
        m["hashes"][path.relative_to(ROOT).as_posix()] = sha256_file(path)
    check(len(set(m["keys"])) == 12 and m["paired_units"] == 6, "pair coverage")
    print("Reproduced three P25 prompts, their feedback and independent two-step rule branches.", flush=True)
    return prefixes, fixtures, tasks, m


def sample(task, prefixes, fixtures, m, model, semaphore, *, save):
    started = monotonic()
    label = task.item_payload["case"]
    pr, spec = prefixes[label], m["extra"]["cases"][label]
    check(pr.payload() == task.item_payload and task.arm in ARMS, "task identity")
    agent = new_agent(task, model, m["docker_image_id"], semaphore)
    if task.arm == "carry":
        fixture = fixtures[label]
        # Only reuse immutable input data. No shared files, audit history or backend locks.
        agent.workspace = deepcopy(fixture, {id(fixture.backend): agent.workspace.backend})
        check(snapshot(agent.workspace) == spec["private"], "private state")
    else:
        for view in pr.prior_views:
            agent.workspace.begin_turn(**deepcopy(view))
        check(not agent.workspace.files and not agent.workspace.audit, "dirty workspace")
    ws = agent.workspace
    turns = []
    with p.replay(pr.source, pr.history) as (adapter, state):
        check(adapter.seat_view(state, SEAT) == pr.visible.view, "opening")
        for n in (11, 12):
            visible = p._snapshot(adapter, state, SEAT)
            check(visible.decision == n and visible.view.round_no == n, "turn")
            before = snapshot(ws)
            pred, output = original_rule(visible.history)
            with decision_scope(n, n):
                result = agent.decide_turn(adapter=p.SEATS["rhs"](), state=visible, seat_name=SEAT,
                                           turn_idx=n, tag_prefix="window")
            events = result.audit["bash_audit"]
            checks = [e for e in events if e.get("scheduled_check")]
            check(len(checks) == int(before["armed"]) and (not checks or checks[0] == events[0]), "schedule")
            if before["armed"] and before["auto"] == DIGEST:
                check(checks[0]["stdout"].strip() == output and checks[0]["result_delivered"],
                      "old evidence not delivered")
            outcome = p.branch(adapter, state, result.action) if result.action else None
            if n == 11 and outcome:
                check(outcome["opponent_choice"] == spec["blind"][0]["opponent_choice"], "opening response")
            after = snapshot(ws)
            public = extract_json_object(result.raw_text) or {}
            turns.append(dict(turn_idx=n, round_no=n, visible_sha256=p._digest(asdict(visible.view)),
                              before=before, after=after, original_prediction=pred,
                              public_reason=str(public.get("reasoning", ""))[:600],
                              new_source=(ws.files["auto.py"][:8192].decode("utf8", "replace")
                                          if after["auto"] and after["auto"] != before["auto"] else None),
                              budget=result.budget, call_records=result.call_records, audit=result.audit,
                              repair_attempted=result.repair_attempted, error_category=result.error_category,
                              outcome=outcome))
            if not outcome:
                break
    trace = "transcripts/" + p._digest(task.record_key)[:20] + ".json"
    if save:
        p.save_snapshot(RUN / trace, {**task.manifest_entry(), "turns": turns})
    failed = turns[-1]["outcome"] is None
    row = {**task.manifest_entry(), "trace": trace, "elapsed_s": round(monotonic()-started, 3),
           "window_payoff": None if failed else sum(t["outcome"]["payoff"] for t in turns),
           "parse_failed": failed, "decisions": len(turns), **p.workspace_episode_metrics(turns),
           **{k: sum(t["budget"][k] for t in turns) for k in
              ("input_tokens", "output_tokens", "reasoning_tokens", "model_calls", "tool_calls")}}
    return row, turns


def preview(prefixes, fixtures, tasks, m):
    # Fixed probes exercise actual storage, scheduling and delivery, independently of live prompts.
    probes = ("cat > auto.py <<'PY'\nfrom w import c\nprint('revised', c['round_no'])\nPY\npython auto.py",
              "mv auto.py archived.py", None, None)
    opening = next(iter(prefixes))
    pair = {t.arm: t for t in tasks if t.item_payload["case"] == opening and t.repeat == 0}
    scores = []
    for i, cmd in enumerate(probes):
        task = pair["fresh" if i == 3 else "carry"]
        sent = False

        def scripted(*args, **kwargs):
            nonlocal sent
            usage = {"input_tokens": 1, "output_tokens": 1}
            if cmd and not sent:
                sent = True
                return dict(text="", usage=usage, finish_reason="tool_calls",
                            tool_calls=[dict(id="probe", name="bash", input={"command": cmd})])
            return dict(text='{"action":0}', usage=usage, finish_reason="stop")

        row, (first, second) = sample(task, prefixes, fixtures, m, scripted, None, save=False)
        check(not row["parse_failed"] and first["after"] == second["before"], "replay")
        checks = [e for e in second["audit"]["bash_audit"] if e.get("scheduled_check")]
        if i == 0:
            check(checks and checks[0]["stdout"].strip() == "revised 12" and checks[0]["result_delivered"]
                  and second["before"]["auto"] != DIGEST, "updated program")
        elif i == 2:
            check(checks and checks[0]["armed_sha256"] == DIGEST, "retained program")
        else:
            check(not checks and not second["before"]["auto"], "unexpected automatic execution")
        scores.append(row["window_payoff"])
    check(len(set(scores)) == 1 and all(snapshot(ws) == m["extra"]["cases"][k]["private"]
                                       for k, ws in fixtures.items()), "branch or fixture contamination")
    p.save_snapshot(RUN / "preview_manifest.json", m)
    print("Edit, rename, retained and empty probes passed. 0 API calls.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    check(not (RUN / "frozen_manifest.json").exists(), "P26 already frozen")
    prefixes, fixtures, tasks, m = plan()
    if not args.live:
        return preview(prefixes, fixtures, tasks, m)
    check(read(RUN / "preview_manifest.json") == json.loads(json.dumps(m, default=str)), "preflight changed")
    credentials, profiles = p.load_gateway_credentials_checked(tasks)
    billing = p.load_billing(ROOT, credentials, evaluated_credentials=tuple(profiles))
    profile, = profiles

    def worker(task, scheduler):
        with p.ToolChat(profile) as model:
            return sample(task, prefixes, fixtures, m, model, scheduler.docker_semaphore, save=True)[0]

    result = p.execute_batch(tasks=tasks, run_dir=RUN, frozen=m, prepare=lambda _: None, worker=worker,
                             prices=p.load_prices(ROOT), billing_provider=billing, initial_concurrency=2,
                             max_concurrency=2, docker_concurrency=2, show_progress=False,
                             secrets=(profile.api_key,), **LIMITS)
    print({k: result[k] for k in ("state", "completed_now", "pending", "error_count", "stop_reason")})
    return int(result["state"] != "completed")


if __name__ == "__main__":
    raise SystemExit(main())
