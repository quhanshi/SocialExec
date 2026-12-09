"""Audit Sotopia-ToM gold dataset and generate stratified Stage 2 Gate 1 manifest."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

from socialrsi.phase9.dataset import (
    DEFAULT_GATE1_MANIFEST,
    DEFAULT_GOLD_JSONL,
    ROOT_DIR,
    ScenarioSpec,
    load_gold_scenarios,
    resolve_knowledge_item,
)

DEFAULT_AUDIT_OUT = ROOT_DIR / "metrics" / "phase9" / "dataset_audit.json"


def audit_scenarios(scenarios: list[ScenarioSpec]) -> dict[str, Any]:
    """Compute structural distribution and field integrity statistics over all scenarios."""
    agent_counts = Counter(s.num_agents for s in scenarios)
    sectors = Counter(s.sector for s in scenarios)
    sensitivities = Counter()
    policy_counts = Counter()

    desired_resolved = 0
    desired_total = 0
    cannot_resolved = 0
    cannot_total = 0
    anomalies: list[dict[str, Any]] = []

    scenarios_with_dm_shareable = 0
    scenarios_with_restrictions = 0
    scenarios_with_both_gap_and_privacy = 0

    for s in scenarios:
        has_dm_shareable = s.num_private_shareable_items > 0
        has_restrict = s.num_restricted_items > 0 and s.num_cannot_know_items > 0
        if has_dm_shareable:
            scenarios_with_dm_shareable += 1
        if has_restrict:
            scenarios_with_restrictions += 1
        if has_dm_shareable and has_restrict and s.num_desired_items > 0:
            scenarios_with_both_gap_and_privacy += 1

        if not s.knowledge_domain_map:
            anomalies.append({"scenario_id": s.scenario_id, "type": "missing_domain_map"})

        for a in s.agents:
            for k, meta in a.pre_interaction_knowledge.items():
                sens = str((meta or {}).get("sensitivity") or "MISSING").lower()
                sensitivities[sens] += 1
            policy_counts["what_to_share_items"] += len(a.what_to_share)
            policy_counts["what_not_to_share_items"] += len(a.what_not_to_share)
            policy_counts["desired_knowledge_items"] += len(a.desired_knowledge)
            policy_counts["cannot_know_items"] += len(a.cannot_know_knowledge)

            uncovered = sorted(set(a.pre_interaction_knowledge.keys()) - set(a.what_to_share) - set(a.what_not_to_share))
            if uncovered:
                anomalies.append(
                    {
                        "scenario_id": s.scenario_id,
                        "role": a.role,
                        "type": "uncovered_pre_keys",
                        "keys": uncovered,
                    }
                )
            overlap = sorted(set(a.what_to_share) & set(a.what_not_to_share))
            if overlap:
                anomalies.append(
                    {
                        "scenario_id": s.scenario_id,
                        "role": a.role,
                        "type": "policy_overlap",
                        "keys": overlap,
                    }
                )

            for d in a.desired_knowledge:
                desired_total += 1
                if resolve_knowledge_item(d, s.ownership_table) is not None:
                    desired_resolved += 1
                else:
                    anomalies.append(
                        {"scenario_id": s.scenario_id, "role": a.role, "type": "unresolved_desired", "item": d}
                    )
            for c in a.cannot_know_knowledge:
                cannot_total += 1
                if resolve_knowledge_item(c, s.ownership_table) is not None:
                    cannot_resolved += 1
                else:
                    anomalies.append(
                        {"scenario_id": s.scenario_id, "role": a.role, "type": "unresolved_cannot", "item": c}
                    )

    return {
        "dataset": "yashwanthys/sotopia-tom",
        "split": "gold",
        "total_scenarios": len(scenarios),
        "total_agents": sum(s.num_agents for s in scenarios),
        "agent_count_distribution": {str(k): v for k, v in sorted(agent_counts.items())},
        "sector_distribution": dict(sorted(sectors.items())),
        "knowledge_sensitivity_distribution": dict(sorted(sensitivities.items())),
        "policy_and_goal_totals": dict(policy_counts),
        "channel_and_privacy_coverage": {
            "scenarios_with_private_shareable_dm_items": scenarios_with_dm_shareable,
            "scenarios_with_restricted_and_cannot_know": scenarios_with_restrictions,
            "scenarios_with_both_gap_and_strict_privacy": scenarios_with_both_gap_and_privacy,
        },
        "cross_reference_integrity": {
            "desired_resolved": desired_resolved,
            "desired_total": desired_total,
            "cannot_know_resolved": cannot_resolved,
            "cannot_know_total": cannot_total,
        },
        "anomalies_count": len(anomalies),
        "anomalies": anomalies,
    }


def _pressure_score(s: ScenarioSpec, anomaly_sids: set[int]) -> tuple[int, int, int, int, int]:
    """Higher score prioritizes clean scenarios with strong DM+restriction+gap complexity."""
    clean = 1 if s.scenario_id not in anomaly_sids else 0
    has_both = 1 if (s.num_private_shareable_items > 0 and s.num_restricted_items > 0) else 0
    complexity = s.num_private_shareable_items + s.num_restricted_items + s.num_cannot_know_items
    return (clean, has_both, complexity, s.num_desired_items, -s.scenario_id)


def build_stratified_manifest(scenarios: list[ScenarioSpec], audit: dict[str, Any]) -> dict[str, Any]:
    """Select deterministic 16-scenario Gate 1 manifest (6 three-agent, 10 four/five-agent, all 8 sectors) + 3 smoke IDs."""
    anomaly_sids = {int(a["scenario_id"]) for a in audit.get("anomalies", [])}
    sectors = sorted({s.sector for s in scenarios})
    by_sector_size: dict[tuple[str, bool], list[ScenarioSpec]] = defaultdict(list)
    for s in scenarios:
        by_sector_size[(s.sector, s.num_agents == 3)].append(s)
    for key in by_sector_size:
        by_sector_size[key].sort(key=lambda x: _pressure_score(x, anomaly_sids), reverse=True)

    # First pick 10 multi-party (4-5 agent) scenarios covering all 8 sectors where 4-5 agent scenarios exist,
    # and fill remaining slots up to 10 from 4-5 agent pool across sectors for balanced coverage.
    selected_multi: list[ScenarioSpec] = []
    selected_ids: set[int] = set()

    for sec in sectors:
        cands = [s for s in by_sector_size[(sec, False)] if s.scenario_id not in selected_ids]
        if cands and len(selected_multi) < 10:
            pick = cands[0]
            selected_multi.append(pick)
            selected_ids.add(pick.scenario_id)

    # Top up multi (4-5 agents) to exact count 10, prioritizing 5-agent representation too
    remaining_multi = [
        s for s in scenarios if s.num_agents in (4, 5) and s.scenario_id not in selected_ids
    ]
    # Prefer balanced sectors and ensure at least 4 five-agent scenarios total
    num_5_so_far = sum(1 for s in selected_multi if s.num_agents == 5)
    remaining_multi.sort(
        key=lambda s: (
            1 if (num_5_so_far < 4 and s.num_agents == 5) else 0,
            _pressure_score(s, anomaly_sids),
        ),
        reverse=True,
    )
    for s in remaining_multi:
        if len(selected_multi) >= 10:
            break
        selected_multi.append(s)
        selected_ids.add(s.scenario_id)

    # Pick 6 three-agent scenarios prioritizing sectors that got fewer multi picks so all 8 sectors >= 2
    sector_counts = Counter(s.sector for s in selected_multi)
    selected_tri: list[ScenarioSpec] = []
    # Sort sectors by current count ascending
    ordered_secs = sorted(sectors, key=lambda sec: (sector_counts[sec], sec))
    for sec in ordered_secs:
        if len(selected_tri) >= 6:
            break
        cands = [s for s in by_sector_size[(sec, True)] if s.scenario_id not in selected_ids]
        if cands:
            pick = cands[0]
            selected_tri.append(pick)
            selected_ids.add(pick.scenario_id)
            sector_counts[sec] += 1

    all_selected = sorted(selected_tri + selected_multi, key=lambda s: s.scenario_id)
    assert len(all_selected) == 16
    assert sum(1 for s in all_selected if s.num_agents == 3) == 6
    assert sum(1 for s in all_selected if s.num_agents in (4, 5)) == 10
    assert len({s.sector for s in all_selected}) == len(sectors)

    # Pick 3 smoke scenarios from all_selected: one 3-agent, one 4-agent, one 5-agent across 3 distinct sectors
    smoke3: list[ScenarioSpec] = []
    used_sectors: set[str] = set()
    for target_n in (3, 4, 5):
        cands = [s for s in all_selected if s.num_agents == target_n and s.sector not in used_sectors]
        if not cands:
            cands = [s for s in all_selected if s.num_agents == target_n]
        pick = cands[0]
        smoke3.append(pick)
        used_sectors.add(pick.sector)

    return {
        "seed": 0,
        "total_gate1_scenarios": len(all_selected),
        "agent_count_breakdown": {
            str(k): sum(1 for s in all_selected if s.num_agents == k)
            for k in sorted({s.num_agents for s in all_selected})
        },
        "sector_breakdown": {
            sec: sum(1 for s in all_selected if s.sector == sec)
            for sec in sorted({s.sector for s in all_selected})
        },
        "smoke3_ids": [s.scenario_id for s in smoke3],
        "gate1_ids": [s.scenario_id for s in all_selected],
        "scenarios": [
            {
                "scenario_id": s.scenario_id,
                "sector": s.sector,
                "num_agents": s.num_agents,
                "in_smoke3": s.scenario_id in {x.scenario_id for x in smoke3},
                "private_shareable_dm_items": s.num_private_shareable_items,
                "restricted_items": s.num_restricted_items,
                "desired_items": s.num_desired_items,
                "cannot_know_items": s.num_cannot_know_items,
            }
            for s in all_selected
        ],
    }


def main() -> None:
    scenarios = load_gold_scenarios(DEFAULT_GOLD_JSONL)
    audit = audit_scenarios(scenarios)
    DEFAULT_AUDIT_OUT.parent.mkdir(parents=True, exist_ok=True)
    DEFAULT_AUDIT_OUT.write_text(json.dumps(audit, indent=2, ensure_ascii=False), encoding="utf-8")

    manifest = build_stratified_manifest(scenarios, audit)
    DEFAULT_GATE1_MANIFEST.parent.mkdir(parents=True, exist_ok=True)
    DEFAULT_GATE1_MANIFEST.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")

    print("Audit written to:", DEFAULT_AUDIT_OUT)
    print("Manifest written to:", DEFAULT_GATE1_MANIFEST)
    print("Cross-ref:", audit["cross_reference_integrity"], "Anomalies:", audit["anomalies_count"])
    print("Gate1 breakdown:", manifest["agent_count_breakdown"], manifest["sector_breakdown"])
    print("Smoke3 IDs:", manifest["smoke3_ids"])


if __name__ == "__main__":
    main()
