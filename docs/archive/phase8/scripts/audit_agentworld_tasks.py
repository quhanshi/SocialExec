#!/usr/bin/env python3
"""Audit AgentWorld v1.3_benchmark tasks and verifiers for 3-agent collaboration."""

import json
import re
import subprocess
from pathlib import Path
from typing import Any, Dict, List

import yaml


ROOT = Path(__file__).resolve().parents[4]
AW_ROOT = ROOT / "external" / "agentworld"
BENCH_DIR = AW_ROOT / "data_v0.1_multi" / "v1.3_benchmark"
PROBE_DIR = ROOT / "docs/archive/phase8" / "results" / "probes"


def _extract_agent_keys(data: Dict[str, Any]) -> List[str]:
    keys = [k for k in data.keys() if re.fullmatch(r"agent_\d+", str(k))]
    keys.sort(key=lambda x: int(x.split("_")[1]))
    return keys


def _detect_handoff_hints(data: Dict[str, Any], verifier_text: str) -> Dict[str, Any]:
    ctx = str(data.get("relevant_game_context", "") or "")
    criteria = " | ".join(str(x) for x in (data.get("success_criteria") or []))
    obj = str((data.get("objectives") or {}).get("primary", ""))
    combined = "\n".join([ctx, criteria, obj]).lower()
    has_transfer_hint = any(
        w in combined
        for w in ["transfer", "share", "deliver", "hand", "give", "pass", "supply"]
    )
    has_craft = "craft_item" in combined or "craft" in combined
    has_harvest = "harvest_resource" in combined or any(
        w in combined for w in ["logs", "ore", "fish", "shrimp", "harvest", "mine"]
    )
    has_combat = "attack_entity" in combined or any(
        w in combined for w in ["kill", "defeat", "combat", "boss", "skeleton", "goblin"]
    )
    # Only inspect verifier functions (from first `def ` onwards, skipping shared imports)
    def_idx = verifier_text.find("\ndef ")
    body_text = verifier_text[def_idx:] if def_idx != -1 else verifier_text
    has_combat = any(
        fn in body_text
        for fn in ["count_combat_kills", "verify_combat", "count_attack_actions", "check_boss_killed_by_loot"]
    )
    verifier_checks = {
        "has_item_in_any_inventory": "has_item_in_any_inventory" in body_text,
        "get_agent_items_by_username": "get_agent_items_by_username" in body_text,
        "count_item_in_inventories": "count_item_in_inventories" in body_text,
        "count_combat_kills": "count_combat_kills" in body_text or "verify_combat" in body_text,
        "count_chat_messages": "count_chat_messages" in body_text,
        "count_crafted_items": "count_crafted_items" in body_text or "check_crafted_items" in body_text,
    }
    return {
        "has_transfer_hint": has_transfer_hint,
        "has_craft": has_craft,
        "has_harvest": has_harvest,
        "has_combat": has_combat,
        "verifier_checks": verifier_checks,
    }


def main() -> None:
    PROBE_DIR.mkdir(parents=True, exist_ok=True)
    yaml_files = sorted(BENCH_DIR.glob("*.yaml"))

    all_tasks: List[Dict[str, Any]] = []
    count_by_agents: Dict[int, int] = {}

    for yf in yaml_files:
        data = yaml.safe_load(yf.read_text(encoding="utf-8")) or {}
        agent_keys = _extract_agent_keys(data)
        n_agents = len(agent_keys)
        count_by_agents[n_agents] = count_by_agents.get(n_agents, 0) + 1

        m = re.match(r"(task_\d+)", yf.stem)
        task_prefix = m.group(1) if m else yf.stem
        verifier_path = BENCH_DIR / f"{task_prefix}_success_criteria.py"
        verifier_text = (
            verifier_path.read_text(encoding="utf-8") if verifier_path.exists() else ""
        )

        roles = []
        for ak in agent_keys:
            ad = data.get(ak) or {}
            roles.append(
                {
                    "slot": ak,
                    "username": ad.get("username"),
                    "skills": ad.get("skill_levels") or {},
                    "inventory_items": ad.get("inventory_items") or [],
                    "equipped_items": ad.get("equipped_items") or [],
                    "location": ad.get("location"),
                }
            )

        task_info = data.get("task") or {}
        hints = _detect_handoff_hints(data, verifier_text)
        all_tasks.append(
            {
                "task_key": yf.stem,
                "task_prefix": task_prefix,
                "name": task_info.get("name"),
                "description": task_info.get("description"),
                "primary_objective": (data.get("objectives") or {}).get("primary"),
                "max_action_steps": data.get("max_action_steps"),
                "rounds": data.get("rounds"),
                "n_agents": n_agents,
                "roles": roles,
                "success_criteria": data.get("success_criteria") or [],
                "verifier_file": str(verifier_path.relative_to(ROOT))
                if verifier_path.exists()
                else None,
                **hints,
            }
        )

    three_agent_tasks = [t for t in all_tasks if t["n_agents"] == 3]
    crafting_handoff_3 = [
        t
        for t in three_agent_tasks
        if t["has_craft"] and t["has_transfer_hint"] and not t["has_combat"]
    ]

    git_sha = subprocess.check_output(
        ["git", "-C", str(AW_ROOT), "rev-parse", "HEAD"], text=True
    ).strip()
    git_branch = subprocess.check_output(
        ["git", "-C", str(AW_ROOT), "rev-parse", "--abbrev-ref", "HEAD"], text=True
    ).strip()

    report = {
        "repo_url": "https://github.com/openagents-org/agentworld.git",
        "branch": git_branch,
        "commit_sha": git_sha,
        "total_yaml_tasks": len(yaml_files),
        "count_by_agent_count": {str(k): v for k, v in sorted(count_by_agents.items())},
        "three_agent_task_count": len(three_agent_tasks),
        "three_agent_noncombat_craft_handoff_count": len(crafting_handoff_3),
        "three_agent_tasks": three_agent_tasks,
    }

    out_path = PROBE_DIR / "agentworld_task_catalog.json"
    out_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")

    summary_rows = []
    for t in three_agent_tasks:
        vc = t["verifier_checks"]
        summary_rows.append(
            f"{t['task_key']:36s} steps={str(t['max_action_steps']):3s} "
            f"combat={int(t['has_combat'])} any={int(vc['has_item_in_any_inventory'])} "
            f"user={int(vc['get_agent_items_by_username'])} cnt={int(vc['count_item_in_inventories'])} "
            f"craft={int(t['has_craft'])} xfer={int(t['has_transfer_hint'])}"
        )

    print(
        json.dumps(
            {
                "total_yaml_tasks": report["total_yaml_tasks"],
                "count_by_agent_count": report["count_by_agent_count"],
                "three_agent_task_count": report["three_agent_task_count"],
                "three_agent_noncombat_craft_handoff_count": report[
                    "three_agent_noncombat_craft_handoff_count"
                ],
                "noncombat_craft_keys": [t["task_key"] for t in crafting_handoff_3],
            },
            indent=2,
            ensure_ascii=False,
        )
    )
    print("\n--- ALL 45 THREE-AGENT TASKS ---")
    print("\n".join(summary_rows))


if __name__ == "__main__":
    main()
