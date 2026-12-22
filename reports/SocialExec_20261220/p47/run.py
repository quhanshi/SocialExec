"""P47 pair trial. Offline previews are the default. --live runs the sealed independent arms once."""
import argparse
import json
import os
from pathlib import Path

from reports.SocialExec_20261220.p46 import run as native
from .select import HERE, ROOT, check, read, sha256_file, frozen, A, V

p, base = native.p, native.base
STUDY = ROOT / "runs/ct/ct_repeat_p47"
LIMITS = dict(max_requests=40, max_tokens=80_000, max_balance_drop="0.12")


def folder(row, task):
    check(task.arm_alias in (A,V) and int(row["slot"]) in range(1,5), "condition outside pilot")
    return STUDY / f"{int(row['slot']):02d}_{'base' if task.arm_alias==A else 'v45'}"


def manifest(row, task):
    check(LIMITS == dict(**base.LIMITS, max_requests=base.MAX_REQUESTS), "changed runtime limits")
    m = native.ct.build_manifest([task])
    reference = read(native.REFERENCE)
    check(all(m[k] == reference[k] for k in
              ("upstream", "budget", "model", "effort", "protocol_version", "split", "run_mode")), "P4 protocol")
    if task.arm_alias == A:
        check(not m["shell_workspaces"] and task.manifest_entry() in reference["tasks"], "text identity")
    else:
        check(m["docker_image_id"] and set(m["shell_workspaces"]) == {"socialexec_v45"}
              and m["shell_workspaces"][task.arm]["revision"] == 8, "workspace build")
    check(m["keys"] == [task.record_key] and not m.get("domain_tools"), "arm isolation")
    m["transport_streaming"] = False
    m["extra"] = dict(p47_slot=int(row["slot"]), sample=int(row["sample"]), first_arm=row["first_arm"],
                      per_episode_limits=LIMITS, selection_sha256=sha256_file(HERE/"selection.json"),
                      reference_sha256=sha256_file(native.REFERENCE), checkpoint_on_budget=True)
    for path in (Path(__file__), HERE/"select.py", HERE/"selection.json", HERE/"PLAN.md",
                 Path(native.__file__), Path(base.__file__), Path(native.cross.__file__),
                 *sorted((ROOT/"src/socialrsi/workspace").rglob("*.py"))):
        m["hashes"][path.resolve().relative_to(ROOT).as_posix()] = sha256_file(path)
    return json.loads(json.dumps(m, default=str))


def prepare(row, tasks, live):
    outputs = []
    for task in tasks:
        root, m = folder(row, task), manifest(row, task)
        if live:
            opening = read(root / "opening.json")
        else:
            rec, trace, opening = native.episode(task, m)
            check(rec["termination_reason"] == "withdrawn" and not rec["parse_failed"] and
                  rec["tool_calls"] == int(task.arm_alias == V), "local probe")
            if task.arm_alias == V:
                audit = trace["turns"][0]["audit"]
                check(audit["forecast"]["primary"] == "probe" and not audit["program_submitted"], "workspace probe")
        m["extra"]["opening_hashes"] = {task.record_key:p._digest(opening)}
        if live:
            check(m == read(root / "preview_manifest.json"), "preflight changed")
        else:
            p.save_snapshot(root / "opening.json", opening)
            p.save_snapshot(root / "preview_manifest.json", m)
        outputs.append((task, root, m, opening))
    check(len(outputs) == 2 and outputs[0][3]["user"] == outputs[1][3]["user"] and
          tasks[0].arm_alias == row["first_arm"] and tasks[0].pair_key == tasks[1].pair_key, "matched pair")
    return outputs


def submit(task, root, m, opening):
    check(not any((root/file).exists() for file in ("frozen_manifest.json","requests.jsonl","episodes.jsonl"))
          and not (root/"checkpoints").exists(), "refuse repeat")
    credentials, profiles = p.load_gateway_credentials_checked([task])
    profile, = profiles
    billing = p.load_billing(ROOT, credentials, evaluated_credentials=tuple(profiles))

    def worker(t, scheduler):
        first = True
        with base.request_cap(), p.ToolChat(profile) as chat:
            def checked(name, system, messages, tools=None, **kwargs):
                nonlocal first
                check(name == m["model"] and kwargs["reasoning_effort"] == m["effort"] and
                      0 < kwargs["max_tokens"] <= m["budget"]["max_tokens_per_call"], "request protocol")
                check(not tools or (t.arm_alias == V and [x["name"] for x in tools] == ["bash"]), "capabilities")
                if first:
                    check(messages == [dict(role="user", content=opening["user"])] and
                          system == opening["system"] and tools == opening["tools"], "opening changed")
                    first = False
                return chat(name, system, messages, tools=tools, **kwargs)

            rec, _ = native.suite.play_social_tom_episode(episode=t, adapter_factory=lambda _:native.ct.ColoredTrailsAdapter(),
                partner_controller_factory=lambda *_:None, call_model=checked, semaphore=scheduler.docker_semaphore,
                docker_image=m["docker_image_id"], run_dir=root, resume_on_budget_stop=True)
            check(not first, "no first prompt")
        print(root.name, t.item_id, t.arm_alias, rec["primary_score"], rec["model_calls"],
              rec["input_tokens"]+rec["output_tokens"], flush=True)
        return rec

    return p.execute_batch(tasks=[task], run_dir=root, frozen=m, prepare=lambda _:None, worker=worker,
                           prices=p.load_prices(ROOT), billing_provider=billing, initial_concurrency=1,
                           max_concurrency=1, docker_concurrency=1, show_progress=False,
                           secrets=(profile.api_key,), **base.LIMITS)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    os.environ["SOCIALEXEC_STREAM"] = "0"
    pilot = frozen()
    check([int(r["slot"]) for r in pilot] == [1,2,3,4], "sealed pilot")
    jobs, starts = [], {}
    for row in pilot:
        tasks = native.planned(row)
        if not args.live:
            check(not any((folder(row,t)/"frozen_manifest.json").exists() for t in tasks),
                  "leave launched previews intact")
        for t, d, m, o in prepare(row, tasks, args.live):
            check(starts.setdefault(t.record_key, o) == o, "repeat opening mismatch")
            jobs.append((t,d,m,o))
    check(len(jobs) == len({job[1] for job in jobs}) == 8 and len(starts) == 4, "episode layout")
    if not args.live:
        print("4 matched pairs, identical repeats, separate budgets, no gateway calls")
        return
    failures = 0
    for job in jobs:
        t, d, m, _ = job
        if (d/"frozen_manifest.json").exists():
            print(d.name, "already attempted, skipping", flush=True)
            continue
        check(t.arm_alias != V or native.suite._docker_image_id(m["docker_image_id"]) == m["docker_image_id"],
              "missing frozen image")
        status = submit(*job)
        print(d.name, status["state"], status["stop_reason"], status["usage"]["requests"], flush=True)
        if status["error_count"]:
            failures += 1
        else:
            failures = 0
        if failures >= 2 or status["stop_reason"] not in (None,"token_budget_reached","request_limit_reached",
                                                          "balance_budget_reached"):
            print("Stopped further scheduling for a service or account check.", flush=True)
            break


if __name__ == "__main__":
    main()
