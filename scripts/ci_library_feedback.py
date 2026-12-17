"""Replay frozen first-turn programs with randomized presentation of the saved receipts."""
import argparse
import ast
from collections import Counter
from dataclasses import replace
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
from random import Random
from threading import Timer

from socialrsi.agents.tool_loop import run_private_chat_turn
from socialrsi.workspace import coverage
from ci_library import RUNS, Study, ci, plan
from analyze_ci_information import records

SOURCE = RUNS / "check_lib_main_1214_v1"
ARMS = ("code", "result", "review")
NOTE = (
    "A private sandbox check was prepared from this same opening using only your visible information. "
    "Its code and possible replies are hypotheses, not evidence about the world. "
    "In the table, pairs require different decisions, conflicts share a possible reply, "
    "unknown means missing predictions, and witnesses are examples. "
    "Decide for yourself what to say. Do not rerun the check or mention it to the team."
)


def extract(text):
    # Recover plain printed dictionaries only. No submitted program is executed.
    for line in text[:2000].splitlines():
        if "witnesses" not in line or "{" not in line:
            continue
        try:
            table = ast.literal_eval(line[line.index("{"):])
            if table and all(isinstance(v, dict) and "witnesses" in v for v in table.values()):
                return coverage.coverage(table)
        except (SyntaxError, TypeError, ValueError, KeyError, AttributeError, RecursionError):
            continue


def receipts():
    saved = {}
    for r in records(SOURCE / "episodes.jsonl"):
        if r.get("error") or r["arm"] != "kit":
            continue
        private = json.loads((SOURCE / r["private_trace_path"]).read_bytes())
        first = private["turns"][0]["round"]
        if not any(e["kind"] == "component" and e["round"] == first and e["ok"]
                   for e in private["workspace_events"]):
            continue
        folder = SOURCE / "attempts" / sha256(r["record_key"].encode()).hexdigest()[:24]
        paths = list(folder.glob("*/ci_events.jsonl"))
        if len(paths) != 1:
            continue
        for e in records(paths[0]):
            if e["kind"] != "private_chat_tool" or e["round"] != first or e["name"] != "private_run_python":
                continue
            code = e["args"].get("code", "")
            output = json.loads(e["output"])
            if not output.get("ok") or "distinguish" not in code:
                continue
            text = output.get("stdout", "")
            review = extract(text)
            if review:
                saved[r["opening_sha256"]] = (code, text, review)
                break
    return saved


def message(data, arm):
    code, output, review = data
    suffix = NOTE + "\nPrivate code:\n" + code
    if arm != "code":
        suffix += "\nRecorded output:\n" + output
    if arm == "review":
        suffix += "\nCoverage check:\n" + review
    return suffix


class Replay:
    def __init__(self, prompt):
        self.prompt = prompt
        self.log = []

    def tool_definitions(self, tools):
        return tools

    def __call__(self, *, system, **kwargs):
        if not self.log:
            system += "\n\n" + self.prompt
        self.log.append({"round": kwargs["round_no"], "first": not self.log})
        return run_private_chat_turn(system=system, **kwargs)


class FeedbackStudy(Study):
    def __init__(self, data):
        self.data = data

    def configure_scope(self, arm, scope):
        scope.chat_turn_runner = Replay(message(self.data[scope.opening_replay.sha256], arm))

    def freeze(self, frozen, tasks, run_dir):
        frozen.update(experiment_id="workspace/library_feedback", use_skill=True,
                      arm_config={a: dict(workspace_mode="chat_exec", use_skill=True) for a in ARMS})
        for path in (Path(__file__).resolve(), Path(coverage.__file__)):
            frozen["code_hashes"][path.relative_to(ci.ROOT).as_posix()] = ci.sha(path)
        protocol = frozen["protocol"]
        protocol.update(source=SOURCE.name, note=NOTE, primary="result minus code, strict pass",
                        secondary="review minus result", receipts={
                            k: [sha256(s.encode()).hexdigest() for s in parts] for k, parts in self.data.items()})
        frozen["protocol_sha256"] = sha256(json.dumps(protocol, sort_keys=True).encode()).hexdigest()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--max-balance-drop", type=float)
    p.add_argument("--stop-at")
    args = p.parse_args()
    data = receipts()
    frozen = json.loads((SOURCE/"frozen_manifest.json").read_bytes())
    keys = {(o["scenario"], o["seed"]) for o in frozen["opening_sources"] if o["sha256"] in data}
    tasks = [replace(t, arm=a) for t in plan("main") if t.arm == "exec" and (t.scenario,t.seed) in keys for a in ARMS]
    assert len(tasks) == len(data)*3
    Random(121421).shuffle(tasks)
    study = FeedbackStudy(data)
    print(len(keys), "eligible", Counter(r for _, _, r in data.values()).most_common(2))
    if args.max_balance_drop is None:
        def check(t, system, messages, opening):
            assert system.endswith(message(data[opening], t.arm))
            assert ("Recorded output:" in system) == (t.arm != "code")
            assert ("Coverage check:" in system) == (t.arm == "review")
        print(ci.check_openings_offline(tasks, on_decision=check, study=study))
        return
    assert json.loads((SOURCE/"progress.json").read_bytes())["state"] == "completed"
    if not 0 < args.max_balance_drop <= 4 or not args.stop_at:
        p.error("Require a positive balance threshold <= 4 USD and --stop-at")
    delay = (datetime.fromisoformat(args.stop_at) - datetime.now().astimezone()).total_seconds()
    if delay <= 0:
        p.error("Stop time has passed")
    run_id = "feedback_lib_main_1214_v1"
    timer = Timer(delay, (RUNS / run_id / ".pause.request").touch)
    timer.daemon = True
    timer.start()
    try:
        result = ci.execute(tasks, run_id=run_id, runs_root=RUNS, study=study, fixed_openings=True,
                            max_balance_drop=args.max_balance_drop, max_tokens=60000*len(tasks),
                            concurrency=24, max_concurrency=32, docker_concurrency=4, show_progress=False)
        print(result["state"], "USD drawdown", result["balance"]["drawdown"])
    finally:
        timer.cancel()


if __name__ == "__main__":
    main()
