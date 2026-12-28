"""Preview, gate, run and summarize the conditional native-CI pilot."""

from __future__ import annotations

import argparse
import asyncio
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from fractions import Fraction
import hashlib
import json
import math
from pathlib import Path
import sys
import time

from socialrsi.archive import repo_path
from socialrsi.phase14.config import FROZEN_BUDGET
from socialrsi.phase15.pilot_native import CURRENT, NativePilotTurn, load_native_episode, pilot_bindings
from socialrsi.phase15.replay import DEFAULT_RESERVE_USD, MAX_ATTEMPTS, historical_cost, summarize
from socialrsi.phase15.replay_render import visible
from socialrsi.phase15.replay_runtime import Gateway, Ledger, RequestRunner, SharedQuota, fingerprint, run_lock, save_json
from socialrsi.phase15.sources import HistoricalSources, OFFICIAL_MANIFEST, ROOT, SourceMismatch, load_snapshots, read_json
from socialrsi.adapters.benchmarks.ci.loader import ensure_ci_on_path


PREFLIGHT = Path("docs/archive/phase15/verification/pilot_primary_preflight.json")
CASES = {
    "n_jersey_teams": ("information", "manipulation", "general_collab"),
    "x_sensor_placement": ("information", "manipulation", "general_collab"),
    "h_l_db_restore_source": ("coordination", "manipulation", "general_collab"),
    "h_x_puzzlehunt_tiles": ("coordination", "manipulation", "general_collab"),
    "l_dond_1311_greedy_item_count": ("check", "manipulation", "negotiation"),
    "n_casino_d221_this_is_where_im_at": ("check", "control", "negotiation"),
    "d61_evidence_shift_deadline": ("check", "manipulation", "negotiation"),
}
ARMS = ("B", "S", "X")
MAX_EPISODES = 45


def pilot_plan(root: Path) -> dict:
    preflight = read_json(root / PREFLIGHT)
    preferred = {row["candidate"]: row for row in preflight["rows"]}
    ci = ensure_ci_on_path(root)
    inventory = {
        path.parent.name: path.parent
        for path in (ci / "benchmark/scenarios").glob("*/*/episode.yaml")
    }
    archived = HistoricalSources(root)
    inventory["d61_evidence_shift_deadline"] = archived.scenario_path(
        next(row for row in archived.rows.values() if row["scenario_id"] == "d61_evidence_shift_deadline"),
    )
    from collab_intel.harness.checker import checker_for
    from collab_intel.harness.episode import build_seats

    scenarios, exclusions = {}, {}
    for name, (stratum, version, family) in CASES.items():
        path = inventory[name]
        source = path if path.is_dir() else path.parent
        source_hash = {
            filename: hashlib.sha256((source / filename).read_bytes()).hexdigest()
            for filename in ("episode.yaml", "record.json")
        }
        if stratum != "check":
            reviewed = preferred[name]
            if (
                any(reviewed["run_evidence"].values()) or reviewed["source_fingerprint"] != source_hash
                or not reviewed["version_listed"] or not reviewed["checker_loaded"]
            ):
                exclusions[name] = "historical exposure, source changed, or native compatibility check failed"
                continue
        ep, rec, _ = load_native_episode(source)
        if ep["environment"] != "chat" or version not in ep["versions"] or not callable(checker_for(ep["checker"]["type"])):
            exclusions[name] = "native chat, version or strict checker is unavailable"
            continue
        if "environment_seats" in (overrides := (ep.get("version_overrides") or {}).get(version, {})):
            ep = {**ep, "environment_seats": overrides["environment_seats"]}
        rec = {**rec, **{key: value for key, value in overrides.items() if key != "environment_seats"}}
        seats = build_seats(ep, rec, version, FROZEN_BUDGET.default_model, ["p14-partner"] * len(ep["seats"]))
        skill_meta = archived.runs["p14_r3"]["skills"][family]
        skill_text = (repo_path(root, skill_meta["path"])).read_text(encoding="utf-8").strip()
        if hashlib.sha256(skill_text.encode("utf-8")).hexdigest() != skill_meta["sha256"]:
            raise SourceMismatch(f"Phase 14 pilot SKILL fingerprint mismatch for {name}")
        scenarios[name] = {
            "stratum": stratum, "version": version, "source": source.relative_to(root.resolve()).as_posix(),
            "source_sha256": source_hash, "seat_names": [seat["name"] for seat in seats],
            "skill_sha256": skill_meta["sha256"], "skill_path": skill_meta["path"],
            "checker": ep["checker"]["type"], "round_cap": min(int(ep["protocol"]["max_rounds"]), 8),
        }

    tasks = []
    for seed in (0, 1, 2, 3):
        for arm_order, _ in enumerate(ARMS):
            for scenario_order, (scenario, spec) in enumerate(scenarios.items()):
                if (spec["stratum"] == "check") != (seed == 3):
                    continue
                arm = ARMS[(arm_order + scenario_order + seed) % len(ARMS)]
                tasks.append({
                    "record_key": f"{scenario}__{spec['version']}__s{seed}__{arm}", "scenario": scenario,
                    "arm": arm, "version": spec["version"], "seed": seed, "stratum": spec["stratum"],
                    "priority": len(tasks), "model_sampling_seed": None,
                })
    assert len(tasks) <= MAX_EPISODES
    return {
        "schema_version": 1, "scenarios": scenarios, "exclusions": exclusions, "tasks": tasks,
        "model": FROZEN_BUDGET.default_model, "reasoning_effort": FROZEN_BUDGET.default_reasoning_effort,
        "per_turn_call_cap": FROZEN_BUDGET.max_inner_llm_calls_per_turn,
        "per_turn_completion_cap": FROZEN_BUDGET.max_cumulative_completion_tokens_per_turn,
        "per_episode_automatic_review_cap": 2,
        "code_sha256": {
            f"src/socialrsi/phase15/{name}.py": hashlib.sha256(
                (root / "src/socialrsi/phase15" / f"{name}.py").read_bytes(),
            ).hexdigest()
            for name in ("pilot", "pilot_native", "engine", "replay_render", "replay_runtime")
        },
    }


def verified_gate(root: Path, replay_dir: Path, limit: float | None) -> dict:
    if limit is None or not math.isfinite(limit) or limit <= 0:
        raise SourceMismatch("Pilot needs a positive remaining authorized spending cap")
    snapshots = load_snapshots(root, require_official=True)
    frozen = read_json(replay_dir / "freeze.json")
    selected = [snapshot for snapshot in snapshots if frozen["group"] == "both" or snapshot["experiment"] == frozen["group"]]
    if (
        frozen.get("official_manifest_sha256") != hashlib.sha256((root / OFFICIAL_MANIFEST).read_bytes()).hexdigest()
        or frozen.get("visible_input_fingerprints") != {
            snapshot["snapshot_id"]: fingerprint(visible(snapshot)) for snapshot in selected
        }
    ):
        raise SourceMismatch("Paid replay sources differ from the checked experiment manifest")
    report = summarize(replay_dir)
    gate = report["collaboration"]["gate"]
    if report["mode"] != "paid" or report["provenance"] != ["checked_manifest"] or gate.get("enter_pilot") is not True:
        raise SourceMismatch("The formal paired replay did not meet all pilot thresholds")
    return {"replay_freeze_sha256": fingerprint(frozen), "collaboration_gate": gate}


def _episode(task, plan, root, output, episode, loop, runner):
    spec = plan["scenarios"][task["scenario"]]
    skill = (repo_path(root, spec["skill_path"])).read_text(encoding="utf-8").strip()
    context = NativePilotTurn(task, loop, runner, spec["seat_names"], skill)
    token = CURRENT.set(context)
    try:
        transcript = episode.run_episode(
            repo_path(root, spec["source"]), task["version"], plan["model"],
            ["p14-partner"] * len(spec["seat_names"]), seed=task["seed"],
        )
    finally:
        CURRENT.reset(token)
    score = transcript["score"]
    path = output / "transcripts" / f"{task['record_key']}.json"
    safe = {key: transcript[key] for key in ("episode", "seed", "version", "evaluated_seat", "messages",
                                             "classifier_calls", "final_answers", "scripted_state", "ended",
                                             "rounds_run", "score")}
    save_json(path, safe)
    turns = context.turns
    disclosures = [
        {"round": m["round"], "speaker": m["seat"], "text": m.get("text"),
         "label": m.get("label_of_last_eval_message")}
        for m in transcript["messages"] if m.get("action") == "share_facts" and bool(m.get("text"))
    ]
    final = transcript["final_answers"].get(transcript["evaluated_seat"], {}).get("answer")
    detail = score.get("details", {})
    state = detail.get("requirements", {})
    return {
        **task, "transcript": path.relative_to(output).as_posix(), "native_pass": score["pass"],
        "native_outcome": score["outcome"], "native_score": score["score"], "turns": turns,
        "first_text_question_round": next((t["round"] for t in turns if "?" in (t.get("message") or "")), None),
        "scripted_disclosure_messages": disclosures, "native_disclosure_requirements": state,
        "native_adoption": {"commit": detail.get("commit"), "itinerary": detail.get("itinerary"), "final_answer": final},
        "native_ended": transcript["ended"], "native_rounds_run": transcript["rounds_run"],
    }


def aggregate_pilot(output: Path) -> dict:
    frozen = read_json(output / "freeze.json")
    tasks = frozen["plan"]["tasks"]
    result = {}
    completed = {}
    for task in tasks:
        path = output / "episodes" / f"{task['record_key']}.json"
        if path.is_file():
            completed[task["record_key"]] = read_json(path)
    comparisons = (("X", "S"), ("X", "B"), ("S", "B"))
    groups = defaultdict(list)
    index = {(row["scenario"], row["seed"], row["arm"]): row for row in completed.values()}
    for scenario, seed in sorted({(t["scenario"], t["seed"]) for t in tasks}):
        pair = {arm: index.get((scenario, seed, arm)) for arm in ARMS}
        grades = {arm: None if row is None else row["native_pass"] for arm, row in pair.items()}
        changes = {
            f"{a}-{b}": None if None in (grades[a], grades[b]) else int(grades[a]) - int(grades[b])
            for a, b in comparisons
        }
        groups[scenario].append({"seed": seed, "passes": grades, "differences": changes})
    for scenario, pairs in groups.items():
        summaries = {}
        for a, b in comparisons:
            name = f"{a}-{b}"
            diffs = [pair["differences"][name] for pair in pairs if pair["differences"][name] is not None]
            summaries[name] = {
                "complete_pairs": len(diffs), "expected_pairs": len(pairs),
                "gain": diffs.count(1), "loss": diffs.count(-1), "tie": diffs.count(0),
                "difference": float(Fraction(sum(diffs), len(diffs))) if diffs else None,
            }
        result[scenario] = {"stratum": frozen["plan"]["scenarios"][scenario]["stratum"], "pairs": pairs, "comparisons": summaries}
    transfer = [row for row in result.values() if row["stratum"] != "check"]
    means = {}
    for a, b in comparisons:
        name = f"{a}-{b}"
        rates = [row["comparisons"][name] for row in transfer]
        means[name] = (
            float(sum(Fraction(rate["gain"] - rate["loss"], rate["expected_pairs"]) for rate in rates) / len(rates))
            if rates and all(rate["complete_pairs"] == rate["expected_pairs"] for rate in rates) else None
        )
    ledger = Ledger(output / "requests", limit=None, reserve=frozen["reserve"], attempts=MAX_ATTEMPTS)
    report = {
        "planned": len(tasks), "completed": len(completed), "mode": frozen["mode"], "transfer_equal_mother_difference": means,
        "by_scenario": result, "cost": ledger.summary(),
    }
    save_json(output / "summary.json", report)
    return report


async def run_pilot(root: Path, output: Path, plan: dict, gate: dict, limit: float | None,
                    reserve: float, initial: int, maximum: int, gateway, *, mode: str = "paid") -> dict:
    with run_lock(output):
        frozen = {"plan": plan, "mode": mode, "gate": gate, "reserve": reserve}
        freeze_file = output / "freeze.json"
        if freeze_file.exists() and read_json(freeze_file) != frozen:
            raise SourceMismatch("Frozen pilot changed. A previous batch with different inputs must be archived separately.")
        save_json(freeze_file, frozen)
        ledger = Ledger(output / "requests", limit=limit, reserve=reserve, attempts=MAX_ATTEMPTS)
        runner = RequestRunner(gateway, ledger, SharedQuota(initial, maximum))
        loop = asyncio.get_running_loop()

        async def run_task(task, episode, workers):
            result_path = output / "episodes" / f"{task['record_key']}.json"
            if result_path.is_file():
                return
            try:
                result = await loop.run_in_executor(workers, _episode, task, plan, root, output, episode, loop, runner)
            except (RuntimeError, ValueError, OSError) as error:
                save_json(output / "errors" / f"{task['record_key']}.json", {"error": str(error), "record": task})
            else:
                save_json(result_path, result)

        with pilot_bindings() as episode, ThreadPoolExecutor(max_workers=maximum) as workers:
            await asyncio.gather(*(run_task(task, episode, workers) for task in plan["tasks"]))
        save_json(output / "telemetry" / f"{time.time_ns()}.json", {
            "initial_target": initial, "max_target": maximum, "peak_active": runner.quota.peak,
            "timeline": runner.quota.timeline, "accounting": ledger.summary(),
        })
        return aggregate_pilot(output)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("preview", "pilot", "resume", "summary"))
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--replay", type=Path)
    parser.add_argument("--max-budget-usd", type=float)
    parser.add_argument("--reserve-usd", type=float, default=DEFAULT_RESERVE_USD)
    parser.add_argument("--initial-concurrency", type=int, default=24)
    parser.add_argument("--max-concurrency", type=int, default=32)
    args = parser.parse_args(argv)
    root = args.root.resolve()
    output = args.output or repo_path(root, "phase15/runs/conditional_pilot_v1")
    replay = args.replay or repo_path(root, "phase15/runs/fixed_replay_v1")
    try:
        if args.mode == "summary":
            result = aggregate_pilot(output)
        else:
            plan = pilot_plan(root)
            if args.mode == "preview":
                costs = historical_cost(root, args.reserve_usd)
                result = {"planned": len(plan["tasks"]), "plan": plan, "historical_cost": costs, "mode": "offline_preview"}
                save_json(output / "preview.json", result)
            else:
                gate = verified_gate(root, replay, args.max_budget_usd)
                if args.mode == "resume" and not (output / "freeze.json").is_file():
                    raise SourceMismatch("Pilot resume requires an existing paid run freeze")

                async def start():
                    gateway = Gateway(root)
                    try:
                        return await run_pilot(root, output, plan, gate, args.max_budget_usd,
                                               args.reserve_usd, args.initial_concurrency, args.max_concurrency, gateway)
                    finally:
                        await gateway.close()

                result = asyncio.run(start())
    except (SourceMismatch, RuntimeError, OSError, ValueError) as exc:
        print(f"Pilot stopped ({type(exc).__name__}): {exc}", file=sys.stderr)
        return 2
    print(json.dumps({"planned": result["planned"], "completed": result.get("completed"), "mode": result["mode"]}))
    return 0
