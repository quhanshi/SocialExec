"""Four fixed historical coordination prefixes and an audited conditional S/X check."""

from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from functools import partial
import hashlib
import json
from pathlib import Path
import sys
import time
from urllib.parse import urlsplit

from socialrsi.env import load_credentials
from socialrsi.phase15.mechanism_engine import PROPOSAL_SCHEMA, VERSION, evaluate
from socialrsi.phase15.replay import BLIND_SEED, DEFAULT_RESERVE_USD, ROOT, RUBRIC_PATH, read_json
from socialrsi.phase15.replay_render import branch_payloads, draft_payload, final_message, judge_payload, proposed, visible
from socialrsi.phase15.replay_runtime import Gateway, Ledger, RequestRunner, SharedQuota, fingerprint, run_lock, save_json
from socialrsi.phase15.replay_score import classify, parse_rating, rating_consensus
from socialrsi.phase15.sources import HistoricalSources, SourceMismatch, load_snapshots

AUDIT = Path("docs/archive/phase15/audit/coordination_check")
HOST = "api.galaxywaveai.com"
STAGE_ATTEMPTS = {"drafts": 1, "paired": 2}


def snapshots(root):
    selection_path = root / AUDIT / "prefixes.json"
    selected = read_json(selection_path)["snapshots"]
    scenarios = {"h_n_failover_scorecard_first": 2, "h_l_meeting_day_evening": 2}
    if len(selected) != 4 or Counter(snap["scenario"] for snap in selected) != scenarios:
        raise SourceMismatch("Expected the frozen four coordination prefixes")
    existing = {snap["visible_sha256"] for snap in load_snapshots(root)}
    historical = HistoricalSources(root)
    for snap in selected:
        verified = historical.build(snap, "historical_coordination_check")
        if verified != snap or fingerprint(visible(snap)) != snap["visible_sha256"] or snap["visible_sha256"] in existing:
            raise SourceMismatch("The selected cut differs from its distinct verified historical prefix")
        existing.add(snap["visible_sha256"])
    return selected


def parse_draft(content):
    from socialrsi.phase15.replay_render import json_object

    result = json_object(content)
    result.setdefault("reactions", [])
    return proposed(json.dumps(result, ensure_ascii=False))


def metadata(root, selected):
    files = [root / AUDIT / name for name in ("prefixes.json", "PROTOCOL.md", "SELECTION_RULE.md")]
    files.append(root / RUBRIC_PATH)
    files.extend(Path(__file__).with_name(name) for name in (
        "coordination_live.py", "engine.py", "engine_draft.py", "engine_numeric.py", "engine_state.py", "sources.py",
        "replay_render.py", "replay_score.py", "replay_runtime.py",
    ))
    files.extend(Path(__file__).parent.glob("mechanism_*.py"))
    return {"schema_version": 1, "engine_version": VERSION, "gateway_host": HOST,
            "source_and_code_sha256": {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in sorted(set(files))},
            "draft_requests": {snap["snapshot_id"]: fingerprint(draft_payload(visible(snap), PROPOSAL_SCHEMA)) for snap in selected},
            "visible_inputs": {snap["snapshot_id"]: snap["visible_sha256"] for snap in selected}, "draft_attempts_per_prefix": 1,
            "audited_min_per_scenario": 1, "paired_units_when_eligible": 4, "max_execution_chars": 900}


def freeze(root, output, selected):
    expected = metadata(root, selected)
    path = output / "freeze.json"
    if path.exists() and read_json(path) != expected:
        raise SourceMismatch("Coordination check freeze differs")
    save_json(path, expected)
    return expected


def archived_units(output, selected):
    return [read_json(output / "units" / f"{snap['snapshot_id']}.json") for snap in selected]


def audit_gate(output, units):
    audit_path = output / "coverage_audit.json"
    if not audit_path.is_file():
        return {"status": "awaiting_independent_audit", "eligible": False}
    rows = read_json(audit_path)["rows"]
    by_id = {row["snapshot_id"]: row for row in rows}
    if len(rows) != len(units) or by_id.keys() != {unit["snapshot_id"] for unit in units}:
        raise SourceMismatch("Coverage audit does not cover exactly the frozen units")
    coverage = Counter({unit["scenario"]: 0 for unit in units})
    for unit in units:
        row = by_id[unit["snapshot_id"]]
        if row["feedback_sha256"] != unit["feedback_sha256"] or type(row["effective"]) is not bool or not row["reason"]:
            raise SourceMismatch("Coverage audit does not match the archived feedback")
        if row["effective"] and not (unit.get("feedback") or {}).get("execution", {}).get("valid"):
            raise SourceMismatch("Positive audit lacks engine-validated feedback")
        coverage[unit["scenario"]] += row["effective"]
    eligible = all(coverage.values())
    return {"status": "eligible" if eligible else "coverage_insufficient", "eligible": bool(eligible), "by_scenario": dict(coverage), "rows": rows}


async def launch(root, output, selected, stage, gateway):
    ledger = Ledger(output / "requests" / stage, limit=None, reserve=DEFAULT_RESERVE_USD, attempts=STAGE_ATTEMPTS[stage])
    quota = SharedQuota(4 if stage == "drafts" else 8, 4 if stage == "drafts" else 8)
    runner = RequestRunner(gateway, ledger, quota)
    rubric = (root / RUBRIC_PATH).read_text(encoding="utf-8")

    async def draft(snap):
        ident = snap["snapshot_id"]
        context = visible(snap)
        call = await runner.request(["draft", ident], draft_payload(context, PROPOSAL_SCHEMA), parse_draft, owner=ident, role="draft", priority=0)
        feedback = evaluate(context, call["value"]) if call["value"] is not None else None
        diagnostics = branch_payloads(context, call["value"], feedback, "collaboration")[1] if feedback is not None else None
        row = {"snapshot_id": ident, "scenario": snap["scenario"], "visible_sha256": snap["visible_sha256"],
               "draft_call": call["key"], "proposal": call["value"], "error": call.get("error"), "feedback": feedback,
               "feedback_sha256": fingerprint(feedback), "prepared_s_x_render": diagnostics}
        save_json(output / "units" / f"{ident}.json", row)

    async def pair(snap, unit):
        ident = snap["snapshot_id"]
        if unit["proposal"] is None:
            save_json(output / "pairs" / f"{ident}.json", {"snapshot_id": ident, "scenario": snap["scenario"],
                                                        "results": {}, "paired_status": "unjudgeable"})
            return
        context = visible(snap)
        payloads, diagnostics = branch_payloads(context, unit["proposal"], unit["feedback"], "collaboration")
        if diagnostics != unit["prepared_s_x_render"]:
            raise SourceMismatch("The prospective S/X render changed after the coverage audit")

        async def branch(arm):
            owner = f"{ident}:{arm}"
            answer = await runner.request(["final", ident, arm], payloads[arm], final_message, owner=owner, role="final", priority=0)
            if answer["value"] is None:
                return arm, {"answer": answer, "rating": None}
            letter = answer["value"]
            rating_payload = {**judge_payload(context, letter, rubric, "collaboration"), "max_tokens": payloads[arm]["max_tokens"]}
            parse = partial(parse_rating, context=context, message=letter, experiment="collaboration")
            calls = await asyncio.gather(*(runner.request(["judge", slot], rating_payload, parse, owner=owner, role="judge", priority=0) for slot in (0, 1)))
            return arm, {"answer": answer, "rating": rating_consensus(calls)}

        arms = sorted(("S", "X"), key=lambda arm: fingerprint([BLIND_SEED, ident, arm]))
        results = dict(await asyncio.gather(*(branch(arm) for arm in arms)))
        s, x = ((results[arm]["rating"] or {}).get("qualified") for arm in ("S", "X"))
        save_json(output / "pairs" / f"{ident}.json", {"snapshot_id": ident, "scenario": snap["scenario"], "render_diagnostics": diagnostics,
                                                    "results": results, "paired_status": classify(s, x)})

    if stage == "drafts":
        await asyncio.gather(*(draft(snap) for snap in selected))
    else:
        units = archived_units(output, selected)
        if not audit_gate(output, units)["eligible"]:
            raise SourceMismatch("The independent audit has not opened the pairing gate")
        await asyncio.gather(*(pair(snap, unit) for snap, unit in zip(selected, units, strict=True)))
    save_json(output / f"{stage}_telemetry.json", {"wall_s": time.monotonic() - quota.started, "peak_active": quota.peak,
              "timeline": quota.timeline, "billing": ledger.summary(), "request_owners": runner.owners})


def summarize(output, selected):
    units = archived_units(output, selected)
    for snap, unit in zip(selected, units, strict=True):
        feedback = evaluate(visible(snap), unit["proposal"]) if unit["proposal"] is not None else None
        if fingerprint(feedback) != unit["feedback_sha256"] or fingerprint(unit["feedback"]) != unit["feedback_sha256"]:
            raise SourceMismatch("The archived rendered feedback failed offline reproduction")
    pairs = [read_json(path) for path in sorted((output / "pairs").glob("*.json"))]
    counts = Counter(pair["paired_status"] for pair in pairs)
    summary = {"prefixes": len(units), "generated": sum(unit["proposal"] is not None for unit in units),
               "engine_valid": sum(bool((unit.get("feedback") or {}).get("execution", {}).get("valid")) for unit in units),
               "gate": audit_gate(output, units), "paired_prefixes": len(pairs), "pair_status": dict(counts),
               "billing": {stage: Ledger(output / "requests" / stage, limit=None, reserve=DEFAULT_RESERVE_USD,
                                          attempts=attempts).summary() for stage, attempts in STAGE_ATTEMPTS.items()}}
    save_json(output / "summary.json", summary)
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("freeze", "drafts", "paired", "summary"))
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)
    root = args.root.resolve()
    output = root / AUDIT / "live_v1"
    try:
        selected = snapshots(root)
        with run_lock(output):
            frozen = freeze(root, output, selected)
            if args.mode == "freeze":
                print(f"Frozen {len(frozen['draft_requests'])} drafts using {frozen['engine_version']}")
                return 0
            if args.mode == "paired" and not audit_gate(output, archived_units(output, selected))["eligible"]:
                print("The independent audit did not open the pairing gate")
                return 0
            if args.mode in STAGE_ATTEMPTS:
                endpoint = urlsplit(load_credentials(root).base_url)
                if endpoint.scheme != "https" or endpoint.hostname != HOST or endpoint.username or endpoint.password:
                    raise SourceMismatch("The configured gateway differs from the authorized HTTPS destination")

                async def go():
                    gateway = Gateway(root)
                    try:
                        await launch(root, output, selected, args.mode, gateway)
                    finally:
                        await gateway.close()

                asyncio.run(go())
            result = summarize(output, selected)
        print(f"Generated {result['generated']}/{result['prefixes']}. Gate {result['gate']['status']}. Pairs {result['paired_prefixes']}.")
        return 0
    except (ValueError, RuntimeError, OSError) as exc:
        print(f"Coordination check stopped ({type(exc).__name__}): {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
