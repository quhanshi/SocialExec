"""P46. Preview all four CT pairs without credentials. Only --live permits sampling."""
import argparse
from copy import deepcopy
import json
from pathlib import Path
from types import SimpleNamespace

from reports.SocialExec_20261220.p35 import run as base
from reports.SocialExec_20261220.p41 import run as cross
from socialrsi.experiments import ct, social_tom_suite as suite
from .groups import HERE, ROOT, MODEL, EFFORT, locked, rows, check, read, sha256_file

p = base.p
A, V = "A", "SocialExecV4.5"
REFERENCE = ROOT / "runs/ct/ct_as01234_screen_p4/frozen_manifest.json"
PROBE = """python -m w <<'PY'
import w
w.test({'probe':lambda view:'propose'},use='probe')
PY"""


def directory(slot):
    return ROOT / "runs/ct" / f"ct_strata_p46_{int(slot):02d}"


def planned(row):
    first = row["first_arm"]
    tasks = ct.plan(SimpleNamespace(split="screen", items=[row["item"]], seats=[row["seat"]],
                    opponents=[row["other"]], arms=[A, V], model=MODEL, effort=EFFORT))
    tasks.sort(key=lambda t: t.arm_alias != first)
    check(len(tasks) == 2 and {t.arm_alias for t in tasks} == {A, V} and tasks[0].arm_alias == first
          and len({t.pair_key for t in tasks}) == 1 and all(t.env_seed == int(row["env_seed"]) for t in tasks),
          "not one planned pair")
    return tasks


def manifest(row, tasks):
    m = ct.build_manifest(tasks)
    old = read(REFERENCE)
    check(all(m[k] == old[k] for k in ("upstream", "budget", "model", "effort", "protocol_version", "split", "run_mode"))
          and next(t for t in tasks if t.arm_alias == A).manifest_entry() in old["tasks"], "P4 mismatch")
    check(m["docker_image_id"] and set(m["shell_workspaces"]) == {"socialexec_v45"}
          and m["shell_workspaces"]["socialexec_v45"]["revision"] == 8, "workspace or image")
    m["extra"].update(p46_slot=int(row["slot"]), order=[t.arm_alias for t in tasks],
                      limits=dict(**base.LIMITS, max_requests=base.MAX_REQUESTS), concurrency=1,
                      selection_sha256=sha256_file(HERE / "selection.json"), reference_sha256=sha256_file(REFERENCE))
    for path in (Path(__file__), Path(base.__file__), Path(cross.__file__), HERE / "groups.py", HERE / "PLAN.md",
                 HERE / "selection.json", *sorted((ROOT / "src/socialrsi/workspace").rglob("*.py"))):
        m["hashes"][path.resolve().relative_to(ROOT).as_posix()] = sha256_file(path)
    return json.loads(json.dumps(m, default=str))


def initialize(task):
    adapter = ct.ColoredTrailsAdapter()
    state = adapter.initialize(dict(**task.item_payload, item_id=task.item_id, evaluated_seat=task.evaluated_seat,
                                   other_roles=task.other_roles, protocol_version=task.protocol_version), seed=task.env_seed)
    return adapter, state


def episode(task, m, root=None, chat=None, sem=None):
    """No reference traces or previous workspaces enter the episode."""
    adapter, state = initialize(task)
    seat = task.evaluated_seat
    if adapter.current_actor(state) != seat:
        adapter.advance_non_evaluated(state, None)
    check(adapter.current_actor(state) == seat, "no opening move")
    cross.safe_view(adapter, state, seat, 1)
    native, turn = adapter.render_turn_prompt(state, seat)
    opening = {}
    using = task.arm_alias == V

    def send(name, system, messages, tools=None, **opts):
        check(name == MODEL and opts["reasoning_effort"] == EFFORT
              and 0 < opts["max_tokens"] <= m["budget"]["max_tokens_per_call"], "call protocol")
        first = not opening
        if first:
            check(messages == turn and len(turn) == 1 and turn[0]["role"] == "user" and system.startswith(native),
                  "opening differs from native")
            if using:
                check([t["name"] for t in tools or []] == ["bash"], "unexpected workspace capabilities")
            else:
                check(not tools and system == native, "text arm drift")
            opening.update(system=system, user=messages[0]["content"], tools=deepcopy(tools))
            check(not any(k in system + opening["user"] for k in
                          ("opponent_goal", task.other_roles, "offline_truth", "p46_slot", "env_seed")), "hidden field")
            if chat is not None:
                check(p._digest(opening) == m["extra"]["opening_hashes"][task.record_key], "preview drift")
        if chat is not None:
            return chat(name, system, messages, tools=tools, **opts)
        calls = [dict(name="bash", id="local", input=dict(command=PROBE))] if using and first else []
        return dict(text="" if calls else json.dumps({"action":"withdraw"}), tool_calls=calls,
                    finish_reason="tool_calls" if calls else "stop", usage=dict(input_tokens=1, output_tokens=1))

    record, trace = suite.play_social_tom_episode(
        episode=task, adapter_factory=lambda _: ct.ColoredTrailsAdapter(),
        partner_controller_factory=lambda *_: None, call_model=send, semaphore=sem,
        docker_image=m["docker_image_id"], run_dir=root, resume_on_budget_stop=False)
    check(opening, "no first prompt")
    return record, trace, opening


def preview(root, tasks, m):
    openings, events = {}, []
    for task in tasks:
        result, trace, opening = episode(task, m)
        check(not result["parse_failed"] and result["termination_reason"] == "withdrawn", "invalid local response")
        check(result["tool_calls"] == int(task.arm_alias == V), "unexpected tools")
        if task.arm_alias == V:
            audit = trace["turns"][0]["audit"]
            check(audit.get("forecast", {}).get("primary") == "probe" and not audit.get("program_submitted"),
                  "probe failed")
        events.append(trace["events"])
        openings[task.record_key] = opening
    check(events[0] == events[1] and len({o["user"] for o in openings.values()}) == 1, "native parity")
    m["extra"]["opening_hashes"] = {k:p._digest(o) for k, o in openings.items()}
    p.save_snapshot(root / "openings.json", openings)
    p.save_snapshot(root / "preview_manifest.json", m)
    print(tasks[0].item_id, "preview passed, zero gateway requests", flush=True)


def live(root, tasks, m):
    openings = read(root / "openings.json")
    m["extra"]["opening_hashes"] = {k:p._digest(o) for k, o in openings.items()}
    check(set(openings) == set(m["keys"]) and m == read(root / "preview_manifest.json"), "refuse preflight drift")
    credentials, profiles = p.load_gateway_credentials_checked(tasks)
    profile, = profiles
    billing = p.load_billing(ROOT, credentials, evaluated_credentials=tuple(profiles))

    def worker(task, scheduler):
        with base.request_cap(), p.ToolChat(profile) as chat:
            rec, _, _ = episode(task, m, root, chat, scheduler.docker_semaphore)
        print(task.item_id, task.arm_alias, rec["primary_score"], rec["model_calls"],
              rec["input_tokens"] + rec["output_tokens"], "invalid", rec["parse_failed"], flush=True)
        return rec

    status = p.execute_batch(tasks=tasks, run_dir=root, frozen=m, prepare=lambda _: None, worker=worker,
                             prices=p.load_prices(ROOT), billing_provider=billing, initial_concurrency=1,
                             max_concurrency=1, docker_concurrency=1, show_progress=False,
                             secrets=(profile.api_key,), **base.LIMITS)
    print({k:status[k] for k in ("state", "completed_now", "pending", "error_count", "stop_reason")}, flush=True)
    return status


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--slot", type=int, choices=range(1, 5))
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    locked()
    pilot = rows(HERE / "pilot.csv")
    check([int(r["slot"]) for r in pilot] == [1, 2, 3, 4], "pilot order")
    for row in pilot:
        if args.slot and int(row["slot"]) != args.slot:
            continue
        root = directory(row["slot"])
        if any((root / f).exists() for f in ("frozen_manifest.json", "requests.jsonl", "episodes.jsonl")):
            print(root.name, "already launched, skipping", flush=True)
            continue
        tasks = planned(row)
        m = manifest(row, tasks)
        if args.live:
            status = live(root, tasks, m)
            if status["error_count"]:
                raise RuntimeError("Stop on unexpected infrastructure failure")
        else:
            preview(root, tasks, m)


if __name__ == "__main__":
    main()
