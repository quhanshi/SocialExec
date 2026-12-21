"""Frozen input probe. Simulated warmup, real isolated Bash, gateway only with --live."""
import argparse
from copy import deepcopy
from dataclasses import asdict, replace
import json
from pathlib import Path
from time import monotonic

from reports.SocialExec_20261220.p26 import context_audit as source
from reports.SocialExec_20261220.p26.run import check, original_rule, p, read, ROOT, RUN as OLD, PROGRAM
from socialrsi.experiments.resources import sha256_file
from socialrsi.runtime.accounting import decision_scope
from socialrsi.workspace.unified import check_ready

HERE = Path(__file__).resolve().parent
RUN = ROOT / "runs/prefix/socialexec_feedback_p27"
ARMS = ("SocialExec+Compact", "SocialExecV2")
LIMITS = {"max_tokens": 140000, "max_balance_drop": "0.22"}
CODE = PROGRAM.read_bytes() + b"\n    import w\n    w.predict(pred)\n"


def agent(task, model, image, semaphore=None):
    return p.build_social_tom_agent(method_id=task.arm, benchmark="rhs", seat_name="seeker",
                                    episode_key="probe", model=task.model, call_model=model,
                                    reasoning_effort=task.effort, budget_policy=task.budget_policy,
                                    docker_image=image, semaphore=semaphore)


def fake(action, command=None):
    return dict(text="" if command else json.dumps({"action": action}),
                tool_calls=[dict(name="bash", id="warmup", input={"command": command})] if command else [],
                usage=dict(input_tokens=1, output_tokens=1), finish_reason="tool_calls" if command else "stop")


def warmup(task, plays, image):
    actions = iter((fake(0, "python auto.py"), fake(plays[8][0]), fake(plays[9][0])))
    a = agent(task, lambda *args, **kw: next(actions), image)
    seat, ws = p.SEATS["rhs"](), a.workspace
    for i in range(8):
        ws.begin_turn(**p._trial_projection(seat, source.visible(plays[:i]), "seeker", i+1))
    ws.files["auto.py"] = CODE
    for n in (9, 10):
        view = source.visible(plays[:n-1])
        result = a.decide_turn(adapter=seat, state=view, seat_name="seeker", turn_idx=n, tag_prefix="offline")
        pred, output = original_rule(view.history)
        check(result.audit["forecast"] and result.audit["forecast"]["value"] == pred
              and ws.audit[-1]["stdout"].strip() == output and check_ready(ws.files, ws.audit), "warmup")
    return ws


def sample(task, fixtures, m, model, semaphore=None, *, save=False):
    start = monotonic()
    label = task.item_payload["case"]
    view, stored = fixtures[label]
    first = []

    def record(name, system, messages, **opts):
        if not first:
            body = messages[0]["content"]
            check(len(messages) == 1 and body.count("Private scheduled data: ") == 1, "unexpected context")
            check(("Last resolved forecast" in body) == (task.arm_alias == ARMS[1]), "feedback switch")
            check(not any(x in body for x in ("ToM2", "q_truth", "b_truth", "Round 11: you=")), "leak")
            first.append(dict(system=system, user=body, tools=opts["tools"]))
            if save:
                check(p._digest(first[0]) == m["extra"]["prompts"][label][task.arm_alias], "prompt drift")
        return model(name, system, messages, **opts)

    a = agent(task, record, m["docker_image_id"], semaphore)
    ws = deepcopy(stored, {id(stored.backend): a.workspace.backend})
    ws.show_feedback = a.workspace.show_feedback
    check(ws.manifest() == m["shell_workspaces"][task.arm], "workspace mismatch")
    a.workspace = ws
    with decision_scope(11, 11):
        result = a.decide_turn(adapter=p.SEATS["rhs"](), state=deepcopy(view), seat_name="seeker",
                               turn_idx=11, tag_prefix="probe")
    audit = result.audit
    entries = audit["bash_audit"]
    pred, expected = original_rule(view.history)
    check(entries[0].get("scheduled_check") and entries[0]["result_delivered"]
          and entries[0]["stdout"].strip() == expected, "old script delivery")
    stats = audit["forecast_feedback"]
    hits = sum(int(plays["opponent_choice"] == 1-prev["my_choice"])
               for prev, plays in zip(view.history[7:9], view.history[8:10]))
    check(stats["resolved"] == 2 and stats["correct"] == hits and stats["turn"] == 10
          and stats["observed"] == view.history[-1]["opponent_choice"], "feedback timing")
    choice = result.action.payload["action"] if result.action else None
    opp = m["extra"]["cases"][label]["opponent"]
    program = ws.files.get("auto.py")
    status = ("removed" if program is None else "edited" if program != CODE else
              "retained" if check_ready(ws.files, ws.audit) else "paused")
    trace = "transcripts/" + p._digest(task.record_key)[:20] + ".json"
    row = {**task.manifest_entry(), "trace": trace, "elapsed_s": round(monotonic()-start, 3),
           "choice": choice, "opponent": opp, "suggestion": pred, "parse_failed": choice is None,
           "payoff": None if choice is None else 1 if choice == opp else -1,
           "program": status, "manual": len(entries)-1, "repair": result.repair_attempted,
           "prompt_sha256": p._digest(first[0]), **{k: result.budget[k] for k in
                    ("input_tokens", "output_tokens", "reasoning_tokens", "model_calls", "tool_calls")}}
    if save:
        p.save_snapshot(RUN / trace, dict(**row, audit=audit, call_records=result.call_records))
    return row, first[0]


def plan():
    archive = read(OLD / "frozen_manifest.json")
    check(sha256_file(OLD / "frozen_manifest.json") == read(source.HERE / "summary.json")["manifest_sha256"],
          "P26 identity")
    cases, specs = archive["extra"]["cases"], []
    for rep in range(2):
        for label in cases:
            prior = next(t for t in archive["tasks"] if t["case"] == label)
            specs.append(dict(prior, repeat=rep, payload={"case": label, "turn": 11}))
    base = p.build_counterbalanced_episodes(benchmark="rhs", protocol_version=p.ADAPTERS["rhs"].protocol_version,
            split="screen", unit_specs=specs, arms=ARMS, model=archive["model"], effort=archive["effort"],
            run_mode="feedback_probe")
    caps = dict(max_tokens_per_call=6144, max_tool_calls_per_turn=5, max_private_steps_per_turn=5,
                max_model_calls_per_turn=6)
    tasks = [replace(p.PrefixTask(**vars(t)), budget_policy=replace(t.budget_policy, **caps)) for t in base]
    m = p.frozen_with_transport(p.rhs.build_manifest(tasks))
    check(m["docker_image_id"] and m["docker_image_id"] == archive["docker_image_id"], "image changed")
    check(len(set(m["keys"])) == 12 and m["paired_units"] == 6, "incomplete pairing")
    m.update(experiment_id="workspace/feedback_probe", protocol_version="p27_fixed_history_v1")
    m["extra"].update(limits=LIMITS, cases={}, prompts={}, program_sha256=source.digest(CODE))
    for f in (Path(__file__).resolve(), HERE / "PLAN.md", PROGRAM, Path(source.__file__).resolve(),
              source.HERE / "run.py", OLD / "frozen_manifest.json"):
        m["hashes"][f.relative_to(ROOT).as_posix()] = sha256_file(f)
    fixtures = {}
    for label, spec in cases.items():
        plays = source.opening(spec)
        view = source.visible(plays)
        check(p._digest(asdict(view.view)) == spec["visible_sha256"], "P26 view")
        m["extra"]["cases"][label] = dict(group=spec["group"], visible=spec["visible_sha256"],
                                          opponent=spec["blind"][0]["opponent_choice"])
        fixtures[label] = view, warmup(tasks[0], plays, m["docker_image_id"])
    return tasks, fixtures, m


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    check(not (RUN / "frozen_manifest.json").exists(), "P27 already frozen")
    tasks, fixtures, m = plan()
    for label in fixtures:
        variants = {}
        for t in tasks:
            if t.item_payload["case"] == label and not t.repeat:
                _, prompt = sample(t, fixtures, m, lambda *a, **kw: fake(0))
                variants[t.arm_alias] = prompt
        m["extra"]["prompts"][label] = {k: p._digest(v) for k, v in variants.items()}
        control, shown = (variants[k] for k in ARMS)
        text = shown["user"]
        a, b = text.index("\n\nLast resolved forecast"), text.index("\n\nPrivate scheduled data")
        check({**shown, "user": text[:a] + text[b:]} == control, "different intervention inputs")
    print("Three P26 openings restored. Only the feedback line differs.", flush=True)
    if not args.live:
        p.save_snapshot(RUN / "preview_manifest.json", m)
        return
    check(read(RUN / "preview_manifest.json") == json.loads(json.dumps(m, default=str)), "preflight changed")
    credentials, profiles = p.load_gateway_credentials_checked(tasks)
    billing = p.load_billing(ROOT, credentials, evaluated_credentials=tuple(profiles))
    profile, = profiles

    def worker(task, scheduler):
        with p.ToolChat(profile) as model:
            return sample(task, fixtures, m, model, scheduler.docker_semaphore, save=True)[0]

    result = p.execute_batch(tasks=tasks, run_dir=RUN, frozen=m, prepare=lambda _: None, worker=worker,
                             prices=p.load_prices(ROOT), billing_provider=billing, initial_concurrency=2,
                             max_concurrency=2, docker_concurrency=2, show_progress=False,
                             secrets=(profile.api_key,), **LIMITS)
    print({k: result[k] for k in ("state", "completed_now", "pending", "error_count", "stop_reason")})
    return int(result["state"] != "completed")


if __name__ == "__main__":
    raise SystemExit(main())
