"""Fixed-node replay, blinded rating and resumable artifacts for Phase 15."""

from __future__ import annotations

import argparse
import asyncio
from collections import Counter, defaultdict
from functools import partial
import hashlib
import json
from pathlib import Path
import statistics
import sys
import time

from socialrsi.archive import repo_path
from socialrsi.phase15.engine import PROPOSAL_SCHEMA, evaluate
from socialrsi.phase15.engine_preview import fixture_for
from socialrsi.phase15.replay_render import (
    COLLAB_BRANCHES, DRAFT_INSTRUCTION, NEGOTIATION_BRANCHES, branch_payloads, draft_payload,
    final_message, judge_payload, proposed, visible,
)
from socialrsi.phase15.replay_runtime import (
    Gateway, Ledger, Reply, RequestRunner, SharedQuota, fingerprint, run_lock, save_json,
)
from socialrsi.phase15.replay_score import GATE, collaboration_summary, negotiation_summary, parse_rating, rating_consensus
from socialrsi.phase15.sources import OFFICIAL_MANIFEST, SourceMismatch, load_snapshots

ROOT = Path(__file__).resolve().parents[3]
RUBRIC_PATH = Path("docs/archive/phase15/data/REPLAY_RUBRIC.md")
MAX_ATTEMPTS = 3
BLIND_SEED = 1542
DEFAULT_RESERVE_USD = 0.25
PLANNED = {"negotiation_model": 56, "collaboration_model": 96, "collaboration_judge": 192, "negotiation_judge": 56, "maximum_adjudication": 48}


def unit_specs(snapshots):
    for snap in snapshots:
        for repeat in range(2 if snap["experiment"] == "collaboration" else 1):
            yield snap, repeat, f"{snap['snapshot_id']}__r{repeat}"


def read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def historical_cost(root: Path, reserve: float) -> dict:
    costs = defaultdict(list)
    episodes = []
    seen = set()
    directory = repo_path(root, "phase14/runs/p14_r3")
    for path in sorted((directory / "usage").glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            row = json.loads(line)
            request_id = row.get("request_id")
            if request_id and request_id in seen:
                continue
            if request_id:
                seen.add(request_id)
            tag = row.get("tag", "").lower()
            role = "judge" if any(term in tag for term in ("judge", "fabrication", "checker")) else "tested" if "inner_" in tag or "final" in tag else "partner_or_other"
            if isinstance(row.get("cost_usd"), (float, int)):
                costs[role].append(row["cost_usd"])
    path = directory / "episodes.jsonl"
    if path.exists():
        episodes = [float(row.get("total_ci_cost_usd") or 0) for row in map(json.loads, path.read_text(encoding="utf-8-sig").splitlines())]
    summaries = {role: {"n": len(rows), "mean_usd": statistics.mean(rows), "max_usd": max(rows)} for role, rows in costs.items() if rows}
    expected = {}
    for role, count in PLANNED.items():
        historical_role = "tested" if role.endswith("model") else "judge"
        estimate = summaries.get(historical_role, summaries.get("tested", {})).get("mean_usd")
        expected[role] = {"calls": count, "historical_mean_usd": count * estimate if estimate is not None else None}
    return {
        "history": summaries, "estimated": expected,
        "conditional_live": {"maximum_episodes": 45, "historical_episode_count": len(episodes), "mean_projected_usd": statistics.mean(episodes) * 45 if episodes else None, "observed_max_episode_projection_usd": max(episodes) * 45 if episodes else None},
        "maximum_attempts_per_request": MAX_ATTEMPTS, "per_attempt_reserve_usd": reserve,
        "reserve_projection_usd": sum(PLANNED.values()) * MAX_ATTEMPTS * reserve,
        "cost_estimate_note": "The reserve projection is an accounting bound using the declared reserve. The gateway tariff is independent of this reserve. Unknown charge is tracked separately.",
    }


def fixture_proposal(context: dict) -> dict:
    partner = next((row for row in reversed(context["messages"]) if row["speaker"] in context["observable"].get("seats", []) and row["speaker"] != context["observable"].get("seat")), None)
    literal = "Could you confirm the prerequisite before we decide?" if partner is None else f"{partner['speaker']}, can you confirm the prerequisite for this decision?"
    role = partner["speaker"] if partner else None
    refs = [partner["id"], "TASK"] if partner else ["TASK"]
    return {
        "draft_message": literal, "planned_action": "ask", "gaps": [{"id": "g1", "question": "Is the prerequisite for the decision satisfied?", "holders": [{"role": role, "refs": refs}] if role else [], "answer": None}],
        "actions": [{"id": "ask", "label": "Ask about prerequisite", "kind": "ask", "ref": refs[0], "asks": ["g1"], "recipient": role, "refs": refs}, {"id": "wait", "label": "Wait", "kind": "wait", "refs": ["TASK"]}, {"id": "submit", "label": "Confirm after update", "kind": "submit", "requires": ["g1"], "refs": ["TASK"]}],
        "reactions": [{"action": "ask", "actor": role, "kind": kind, "gap": "g1", "effect": "supports", "refs": refs} for kind in ("disclose", "delay")] if role else [],
    }


def render_preview(root: Path, output: Path, snapshots: list[dict], reserve: float) -> dict:
    rows = []
    for snap in snapshots:
        context = visible(snap)
        proposal = fixture_for(snap)
        feedback = evaluate(context, proposal)
        payloads, diagnostics = branch_payloads(context, proposal, feedback, snap["experiment"])
        row = {"snapshot_id": snap["snapshot_id"], "source_provenance": snap["provenance"], "fixture": True, "visible_hash": fingerprint(context),
               "draft_payload": draft_payload(context, PROPOSAL_SCHEMA), "fixture_proposal": proposal, "feedback": feedback,
               "branch_payloads": payloads, "render_diagnostics": diagnostics}
        save_json(output / "rendered" / f"{fingerprint(snap['snapshot_id'])[:16]}.json", row)
        rows.append({"snapshot_id": snap["snapshot_id"], "path": f"rendered/{fingerprint(snap['snapshot_id'])[:16]}.json", "effective_fixture_execution": feedback["execution"]["valid"], "visible_hash": row["visible_hash"]})
    result = {"mode": "preview", "paid_calls": 0, "count": len(rows), "snapshots": rows, "budget": historical_cost(root, reserve)}
    save_json(output / "preview.json", result)
    return result


def metadata(root: Path, snapshots: list[dict], mode: str, reserve: float, group: str) -> dict:
    source_directory = Path(__file__).parent
    files = [*source_directory.glob("engine*.py"), *source_directory.glob("replay*.py"), source_directory / "sources.py", root / RUBRIC_PATH]
    official_path = root / OFFICIAL_MANIFEST
    return {
        "mode": mode, "group": group, "provenance": sorted({snap["provenance"] for snap in snapshots}),
        "official_manifest_sha256": hashlib.sha256(official_path.read_bytes()).hexdigest() if mode == "paid" else None,
        "visible_input_fingerprints": {snap["snapshot_id"]: fingerprint(visible(snap)) for snap in snapshots},
        "source_prefix_fingerprints": {snap["snapshot_id"]: snap["raw_prefix_sha256"] for snap in snapshots},
        "skill_fingerprints": sorted({snap["skill_sha256"] for snap in snapshots}),
        "historical_diagnostic_cut_rule": "Six Phase 13 historical cuts and two Phase 14 DOND round-four cuts. For each of three collaboration scenario IDs, use the first evaluated-seat response to a partner opening from each Phase 14 arm at seed 0." if mode == "development_diagnostic" else None,
        "files_sha256": {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in sorted(files)},
        "blind_seed": BLIND_SEED, "model_seed": None, "model_seed_support": "unverified; no seed supplied", "repeat_numbers": [0, 1],
        "attempt_cap": MAX_ATTEMPTS, "inflight_reserve_usd": reserve, "gate": GATE,
        "planned": PLANNED,
    }


async def blind_score(runner: RequestRunner, rubric: str, unit: dict, context: dict, arm: str, message: str, *, adjudicate=False) -> dict:
    experiment = unit["experiment"]
    payload = judge_payload(context, message, rubric, experiment)
    parse = partial(parse_rating, context=context, message=message, experiment=experiment)
    slots = (2,) if adjudicate else range(2 if experiment == "collaboration" else 1)
    calls = await asyncio.gather(*(runner.request(["blind", experiment, slot], payload, parse,
                                                 owner=f"{unit['unit_id']}:{arm}", role=f"{experiment}_judge",
                                                 priority=0 if experiment == "collaboration" else 1) for slot in slots))
    if adjudicate:
        calls = [*unit["scores"][arm]["ratings"], *calls]
    if experiment == "negotiation":
        return {"qualified": calls[0]["value"]["qualifies"] if calls[0]["value"] else None, "ratings": calls, "rating_key": calls[0]["key"]}
    return rating_consensus(calls)


async def replay_unit(runner: RequestRunner, output: Path, rubric: str, snap: dict, repeat: int, unit_id: str) -> dict:
    context = visible(snap)
    experiment = snap["experiment"]
    priority = 0 if experiment == "collaboration" else 1
    path = output / "units" / f"{fingerprint(unit_id)[:20]}.json"
    unit = {"unit_id": unit_id, "snapshot_id": snap["snapshot_id"], "experiment": experiment, "mother": snap.get("mother_scenario_id") or snap["scenario"],
            "repeat": repeat, "source_provenance": snap["provenance"], "visible_hash": fingerprint(context),
            "submitted": {}, "scores": {}, "errors": {}, "unit_path": path.name}
    draft = await runner.request([unit_id, "draft"], draft_payload(context, PROPOSAL_SCHEMA), proposed,
                                 owner=f"{unit_id}:draft", role=f"{experiment}_model", priority=priority)
    unit["draft_call"] = draft["key"]
    proposal = draft["value"]
    if proposal is None:
        unit["errors"]["draft"] = draft["error"]
        save_json(path, unit)
        return unit

    unit["proposal"] = proposal
    unit["submitted"]["draft"] = proposal["draft_message"]
    feedback = evaluate(context, proposal)
    payloads, diagnostics = branch_payloads(context, proposal, feedback, experiment)
    unit.update(feedback=feedback, execution=feedback["execution"], render_diagnostics=diagnostics,
                hypothesis_issues=feedback["structured"].get("input_issues", []), branch_calls={})
    save_json(path, unit)

    async def score(arm: str, message: str):
        unit["scores"][arm] = await blind_score(runner, rubric, unit, context, arm, message)
        save_json(path, unit)

    async def branch(arm: str):
        reply = await runner.request([unit_id, arm], payloads[arm], final_message,
                                     owner=f"{unit_id}:{arm}", role=f"{experiment}_model", priority=priority)
        unit["branch_calls"][arm] = reply["key"]
        if reply["value"] is None:
            unit["errors"][arm] = reply["error"]
            save_json(path, unit)
            return
        unit["submitted"][arm] = reply["value"]
        save_json(path, unit)
        await score(arm, reply["value"])

    arms = sorted(COLLAB_BRANCHES if experiment == "collaboration" else NEGOTIATION_BRANCHES, key=lambda arm: fingerprint([BLIND_SEED, unit_id, arm]))
    await asyncio.gather(score("draft", proposal["draft_message"]), *(branch(arm) for arm in arms))
    return unit


def summarize(directory: Path, *, adjudication=None) -> dict:
    frozen = read_json(directory / "freeze.json")
    units = [read_json(path) for path in sorted((directory / "units").glob("*.json"))]
    collaboration = [unit for unit in units if unit["experiment"] == "collaboration"]
    verified = frozen["mode"] == "paid" and frozen["provenance"] == ["checked_manifest"] and all(
        (unit.get("render_diagnostics") or {}).get("common_prefix_identical") is True
        and unit["visible_hash"] == frozen["visible_input_fingerprints"][unit["snapshot_id"]]
        for unit in collaboration
    )
    telemetry_files = sorted((directory / "telemetry").glob("*.json"))
    ledgers = Ledger(directory / "requests", limit=None, reserve=frozen["inflight_reserve_usd"], attempts=MAX_ATTEMPTS)
    result = {"mode": frozen["mode"], "provenance": frozen["provenance"], "units": len(units),
              "collaboration": collaboration_summary(collaboration, verified=verified),
              "negotiation": negotiation_summary([unit for unit in units if unit["experiment"] == "negotiation"]),
              "cost": ledgers.summary(), "telemetry_files": [f"telemetry/{path.name}" for path in telemetry_files],
              "unit_errors": dict(Counter(error for unit in units for error in unit["errors"].values())),
              "adjudication": adjudication if adjudication is not None else (read_json(directory / "adjudication.json") if (directory / "adjudication.json").exists() else None)}
    result["collaboration"]["gate"]["applicable"] = frozen["mode"] == "paid" and frozen["provenance"] == ["checked_manifest"]
    save_json(directory / "summary.json", result)
    return result


async def run(root: Path, output: Path, snapshots: list[dict], mode: str, reserve: float, limit: float | None, initial: int, maximum: int, group: str, gateway) -> dict:
    frozen = metadata(root, snapshots, mode, reserve, group)
    with run_lock(output):
        freeze_file = output / "freeze.json"
        if freeze_file.exists() and read_json(freeze_file) != frozen:
            raise RuntimeError("The run freeze differs. Keep this batch and choose a new output directory.")
        save_json(freeze_file, frozen)
        rubric = (root / RUBRIC_PATH).read_text(encoding="utf-8")
        ledger = Ledger(output / "requests", limit=limit, reserve=reserve, attempts=MAX_ATTEMPTS)
        runner = RequestRunner(gateway, ledger, SharedQuota(initial, maximum))
        units = await asyncio.gather(*(replay_unit(runner, output, rubric, *spec) for spec in unit_specs(snapshots)))
        collab_units = [unit for unit in units if unit["experiment"] == "collaboration"]
        interim = collaboration_summary(collab_units, verified=mode == "paid" and frozen["provenance"] == ["checked_manifest"])
        eligible = set(interim["gate"]["eligible_disagreements"])
        adjudication = {"eligible_rating_keys": sorted(eligible), "completed": []}
        contexts = {snap["snapshot_id"]: visible(snap) for snap in snapshots}

        async def resolve(unit: dict, arm: str):
            score = await blind_score(runner, rubric, unit, contexts[unit["snapshot_id"]], arm, unit["submitted"][arm], adjudicate=True)
            unit["scores"][arm] = score
            adjudication["completed"].append({"unit": unit["unit_id"], "arm": arm, "qualified": score["qualified"]})
            save_json(output / "units" / unit["unit_path"], unit)

        await asyncio.gather(*(resolve(unit, arm) for unit in collab_units for arm in ("S", "X") if unit["scores"].get(arm, {}).get("rating_key") in eligible))
        finished = time.monotonic() - runner.quota.started
        timeline = runner.quota.timeline
        telemetry = {"initial_target": initial, "max_target": maximum, "final_target": runner.quota.target,
                     "peak_active": runner.quota.peak, "wall_s": finished, "timeline": timeline,
                     "throughput_per_minute": 60 * sum(row["event"] == "complete" for row in timeline) / max(0.001, finished), "accounting": ledger.summary()}
        save_json(output / "telemetry" / f"{time.time_ns()}.json", telemetry)
        save_json(output / "request_owners.json", runner.owners)
        save_json(output / "adjudication.json", adjudication)
        return summarize(output, adjudication=adjudication)


class MockGateway:
    """Local test fixture. No provider connection and no experimental scores."""

    def __init__(self):
        self.count = 0

    async def __call__(self, payload: dict) -> Reply:
        self.count += 1
        request_id = f"fixture-{time.time_ns()}-{self.count}"
        await asyncio.sleep(0.001)
        user = payload["messages"][-1]["content"]
        if user.startswith(DRAFT_INSTRUCTION):
            context = json.loads(user.split("[VISIBLE TASK AND DIALOGUE]\n", 1)[1])
            content = json.dumps(fixture_proposal(context))
        elif "\"anonymous_message\"" in user and user.startswith("{"):
            blinded = json.loads(user)
            criteria = ("condition", "holder_or_use", "commitment", "window", "secondary") if blinded["rubric_section"] == "collaboration" else ("feasibility", "objective", "window")
            content = json.dumps({"action": "other", "criteria": {key: {"grade": "unknown", "quote": "", "refs": [], "reason": "Mock API fixture"} for key in criteria}})
        else:
            content = "Fixture reply."
        return Reply(content=content, status=200, request_id=request_id, model="fixture", usage={"cost": 0.0})


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("preview", "mock", "replay", "resume", "summary"))
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--output", type=Path)
    parser.add_argument("--max-budget-usd", type=float)
    parser.add_argument("--reserve-usd", type=float, default=DEFAULT_RESERVE_USD)
    parser.add_argument("--initial-concurrency", type=int, default=24)
    parser.add_argument("--max-concurrency", type=int, default=32)
    parser.add_argument("--development-diagnostic", action="store_true", help="Use the frozen reconstructed cuts and keep the formal gate closed")
    args = parser.parse_args(argv)
    diagnostic = args.development_diagnostic and not (args.root / OFFICIAL_MANIFEST).is_file()
    run_name = {"preview": "offline_preview", "mock": "offline_mock"}.get(args.mode, "development_diagnostic_v1" if diagnostic else "fixed_replay_v1")
    output = args.output or repo_path(args.root, "phase15") / "runs" / run_name
    try:
        if args.mode == "summary":
            report = summarize(output)
        else:
            paid = args.mode in {"replay", "resume"}
            snapshots = load_snapshots(args.root, require_official=paid and not diagnostic)
            if args.mode == "preview":
                report = render_preview(args.root, output, snapshots, args.reserve_usd)
            else:
                group = "both"
                if (output / "freeze.json").exists():
                    group = read_json(output / "freeze.json")["group"]
                elif paid and args.max_budget_usd is not None and args.max_budget_usd < args.reserve_usd * MAX_ATTEMPTS * sum(PLANNED.values()):
                    group = "collaboration"
                if group == "collaboration":
                    snapshots = [snap for snap in snapshots if snap["experiment"] == group]

                async def start():
                    gateway = Gateway(args.root) if paid else MockGateway()
                    try:
                        mode = ("development_diagnostic" if diagnostic else "paid") if paid else "mock"
                        return await run(args.root, output, snapshots, mode, args.reserve_usd, args.max_budget_usd, args.initial_concurrency, args.max_concurrency, group, gateway)
                    finally:
                        if paid:
                            await gateway.close()

                report = asyncio.run(start())
    except (SourceMismatch, ValueError, RuntimeError, OSError) as exc:
        print(f"Replay stopped ({type(exc).__name__}): {exc}", file=sys.stderr)
        return 2
    print(json.dumps({"mode": report["mode"], "output": str(output), "units": report.get("units", report.get("count")),
                      "gate": report.get("collaboration", {}).get("gate"), "cost": report.get("cost")}, ensure_ascii=False))
    return 0
