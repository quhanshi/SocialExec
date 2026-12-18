"""Independent follow-up. Five conditions on eight fresh long-history instances."""
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from random import Random
import argparse
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
import deepseek as base
from pilot_cases import quotes, roster

HINT = ("若选择计算，优先直接读取已有的完整记录，避免手抄；跨轮可复用的程序可保存在当前目录"
        "（/tmp 不保留），更新后直接重跑。")
CONDITIONS = {"A": "A", "B": "B", "C": "C", "D": "B", "E": "C"}
CASES = {str(n): (roster if n < 17 else quotes)(str(n)) for n in range(13, 21)}


def plan(roster_only=False):
    rng = Random(180014)
    tasks = []
    for case in rng.sample(list(CASES), len(CASES)):
        tasks.extend(base.Task(case, arm, 1) for arm in rng.sample(list(CONDITIONS), 5))
    if roster_only:
        tasks = [t for t in base.plan(False) + tasks if t.scenario in {"09", "10", "13", "14", "15", "16"}
                 and t.arm != "A"]
    return tasks


def run(roster_only=False):
    tasks = plan(roster_only)
    directory = base.RUNS / ("flash1214_roster_v5" if roster_only else "flash1214_reuse_v5")
    image = base.image_id("socialexec-ci:py312")
    default, credentials = base.resolve_role_credentials(base.DEFAULT_MODEL, base.ROOT)
    provider = base.load_billing(base.ROOT, default, evaluated_credentials=[credentials])
    reading = provider.read()
    if reading.remaining <= 0:
        raise RuntimeError("No active balance")
    base.CASES.update(CASES)
    frozen = base.protocol(tasks, image)
    frozen.update(experiment_id="workspace/bash_reuse", conditions=CONDITIONS, hint=HINT, guided=["D", "E"])
    frozen["source"][Path(__file__).name] = sha256(Path(__file__).read_bytes()).hexdigest()

    def worker(task, scheduler):
        with base.ToolChat(credentials) as chat:
            def invoke(model, system, history, **kwargs):
                if task.arm in ("D", "E"):
                    system += HINT
                return chat(model, system, history, **kwargs)

            row = base.play(replace(task, arm=CONDITIONS[task.arm]), invoke, scheduler,
                            base.shell_backend.ShellBackend(image=image))
            row.update(arm=task.arm, record_key=task.record_key)
            for turn in row["turns"]:
                # All follow-up answers are unordered team selections.
                turn["correct"] = (turn["answer"] is not None and
                                   sorted(turn["answer"]) == sorted(turn["expected"]))
                for entry in turn["audit"]:
                    entry["episode"] = task.record_key
            row["passed"] = all(t["correct"] for t in row["turns"])
            return row

    result = base.execute_batch(tasks=tasks, run_dir=directory, frozen=frozen, prepare=lambda _: None,
                                worker=worker, prices=base.load_prices(base.ROOT), billing_provider=provider,
                                max_balance_drop=float(reading.remaining), initial_concurrency=10,
                                max_concurrency=16, docker_concurrency=4, show_progress=False,
                                secrets=(default.api_key, credentials.api_key))
    print({k: result[k] for k in ("state", "completed_now", "error_count", "pending", "stop_reason")})
    base.report_usage(directory)
    if result["pending"]:
        raise SystemExit(1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["preview", "run"])
    parser.add_argument("--roster-only", action="store_true", help="Repeat all 24 roster tool episodes")
    args = parser.parse_args()
    if args.action == "run":
        run(args.roster_only)
    else:
        tasks = plan(args.roster_only)
        cases = base.CASES | CASES
        print(len(tasks), "episodes", sum(len(cases[t.scenario]) for t in tasks), "turns")
