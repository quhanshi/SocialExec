"""Run generated self-tests and one real projected decision in the normal isolated shell."""
from __future__ import annotations

import argparse
import json
from concurrent.futures import ThreadPoolExecutor

from reports.SocialExec_20261220.p64.evaluate import opening, legal
from socialrsi.workspace.shell import ShellWorkspace
from socialrsi.workspace.shell_backend import ShellBackend
from socialrsi.workspace.paths import digest
from .design import HERE, RUN, seed, save_snapshot, read, suite
from .schedule import tasks


def image_id():
    pinned = suite._docker_image_id("socialexec-ci:py312")
    if not pinned:
        raise RuntimeError("Missing socialexec-ci:py312")
    return pinned


def workspace(t, template, image):
    ws = ShellWorkspace(episode=t["pair_key"], seat=t["evaluated_seat"],
                        unified_mode=True, backend=ShellBackend(image=image, timeout_s=8))
    ws.install_initial(template, t["benchmark"])
    return ws


def start(ws, engine, state, turn):
    seat = ws.seat
    assert engine.current_actor(state)==seat
    ws.begin_turn(**engine.shell_projection(state, seat, turn), public_moves=engine.workspace_moves(state, seat))
    return engine.seat_view(state, seat).extra_visible


def execute(ws, command):
    auto = command == "python auto.py"
    if auto:
        assert ws.ready_for_auto()
    ws.dispatch("bash", {"command":command}, scheduled=auto)
    row = ws.audit[-1]
    if row["exit_code"] != 0 or row["timed_out"] or row["warning"] or row["truncated"]:
        return None, (row["stderr"] or row["warning"] or "Command failed")[-1400:]
    return row["stdout"], ""


def parse(engine, state, seat, view, raw):
    try:
        report = json.loads(raw)
        if not isinstance(report, dict) or not isinstance(report.get("evidence"), dict):
            raise ValueError("Missing evidence dictionary")
        payload = report.get("move")
        if not legal(engine.name, view, payload):
            raise ValueError("Not a legal native move: "+str(payload)[:180])
        action, err, _ = engine.parse_action(state, seat, json.dumps(payload))
        if action is None or payload != action.payload:
            raise ValueError(err or "Non-canonical move")
        return action, report
    except (TypeError, ValueError) as exc:
        raise ValueError(f"Malformed auto.py output: {str(exc)[:320]}") from exc


def check(name, case, image):
    template = seed(name)
    seat = case["evaluated_seat"]
    record = HERE/"checks"/(name+".json")
    if record.is_file():
        previous = read(record)
        assert (previous["sha256"],previous["image"]) == (template.sha256, image)
        return previous
    with opening(case) as (engine, state):
        check_ws = workspace(case, template, image)
        start(check_ws, engine, state, 1)
        _, test_error = execute(check_ws, "python checks.py")
        ws = workspace(case, template, image)
        view = start(ws, engine, state, 1)
        raw, error = execute(ws, "python auto.py")
        report = {}
        if not error:
            try:
                _, report = parse(engine,state,seat,view,raw)
            except ValueError as exc:
                error = str(exc)
        unchanged = all(ws.files.get(k)==v for k,v in template.checkout(engine.name).items())
        assert unchanged and ws.initial_workspace_sha256==template.sha256
        outcome = dict(name=name, pair=case["pair_key"], image=image, sha256=template.sha256,
                       test_error=test_error, error=error, report=report, initial_files_unchanged=unchanged,
                       file_hashes={k:digest(v) for k,v in template.checkout(engine.name).items()},
                       memory_sha256=digest(ws.files.get("memory.json", b"")), armed=ws.ready_for_auto())
        if test_error or error:
            save_snapshot(RUN/"errors"/(name+".json"), dict(error=error or test_error))
        save_snapshot(record, outcome)
        return outcome


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("names",nargs="+")
    args = p.parse_args()
    cases, image = tasks()["offline_dev"], image_id()
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs=[pool.submit(check,n,cases[n.split("-")[0]][0],image) for n in args.names]
        for job in jobs:
            d=job.result()
            print(d["name"],d["error"],d["test_error"],d["report"],flush=True)


if __name__=="__main__":
    main()
