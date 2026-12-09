#!/usr/bin/env python3
"""Audit AgentWorld smoke trajectories for mechanics vs coordination/handoff signals."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any, Dict, List


def _inv_map(obs: Dict[str, Any]) -> Dict[str, int]:
    items = ((obs or {}).get("inventory") or {}).get("items") or []
    out: Dict[str, int] = {}
    for item in items:
        k = str(item.get("key") or "").lower()
        out[k] = out.get(k, 0) + int(item.get("count") or 0)
    return out


def audit_trajectory_dir(run_dir: Path) -> Dict[str, Any]:
    traj_files = sorted(run_dir.glob("*_trajectory.json"))
    if not traj_files:
        return {"run_dir": str(run_dir), "error": "no *_trajectory.json found"}
    traj = json.loads(traj_files[0].read_text(encoding="utf-8"))
    summary_path = run_dir / "smoke_summary.json"
    summary = (
        json.loads(summary_path.read_text(encoding="utf-8"))
        if summary_path.exists()
        else {}
    )

    task_def = traj.get("task_definition") or {}
    agent_usernames = {
        k: v.get("username", k)
        for k, v in task_def.items()
        if isinstance(v, dict) and k.startswith("agent_")
    }

    rounds_out: List[Dict[str, Any]] = []
    tool_counts: Dict[str, int] = {}
    error_actions: List[Dict[str, Any]] = []
    transfers: List[Dict[str, Any]] = []
    chats: List[Dict[str, Any]] = []
    crafts: List[Dict[str, Any]] = []
    final_inv: Dict[str, Dict[str, int]] = {}

    for r in traj.get("rounds", []):
        rnum = r.get("round")
        r_acts = []
        for a in r.get("actions", []):
            aname = a.get("agent_name", "")
            uname = agent_usernames.get(aname, aname)
            act_str = str(a.get("action") or "")
            tool_name = act_str.split("(", 1)[0].strip() if "(" in act_str else act_str
            tool_counts[tool_name] = tool_counts.get(tool_name, 0) + 1

            obs = a.get("observation") if isinstance(a.get("observation"), dict) else {}
            inv = _inv_map(obs)
            if inv:
                final_inv[uname] = inv

            # Check runner stdout/status/error signals if recorded in action fields
            resp = str(a.get("response") or "")
            low_resp = resp.lower()
            is_err = (
                "error" in low_resp
                or "failed" in low_resp
                or "cannot" in low_resp
                or "not enough" in low_resp
                or "missing" in low_resp
            )
            if is_err:
                error_actions.append(
                    {
                        "round": rnum,
                        "username": uname,
                        "action": act_str,
                        "response_excerpt": resp[:220],
                    }
                )
            if tool_name == "chat":
                chats.append({"round": rnum, "username": uname, "action": act_str})
            elif tool_name == "transfer_items":
                transfers.append(
                    {
                        "round": rnum,
                        "username": uname,
                        "action": act_str,
                        "response_excerpt": resp[:180],
                    }
                )
            elif tool_name == "craft_item":
                crafts.append(
                    {
                        "round": rnum,
                        "username": uname,
                        "action": act_str,
                        "response_excerpt": resp[:180],
                    }
                )

            r_acts.append(
                {
                    "agent": uname,
                    "action": act_str,
                    "location": obs.get("location"),
                    "inv": {k: v for k, v in inv.items() if k not in ("flask", "apple")},
                }
            )
        rounds_out.append({"round": rnum, "actions": r_acts})

    return {
        "task_key": traj.get("task_key") or summary.get("task_key"),
        "score_results": (summary.get("score_report") or {}).get("results"),
        "wall_clock_s": summary.get("wall_clock_s"),
        "usage": summary.get("usage"),
        "num_rounds": len(traj.get("rounds", [])),
        "tool_counts": tool_counts,
        "chats": chats,
        "transfers": transfers,
        "crafts": crafts,
        "error_actions_count": len(error_actions),
        "error_actions": error_actions,
        "final_non_supply_inventories": {
            u: {k: v for k, v in inv.items() if k not in ("flask", "apple")}
            for u, inv in final_inv.items()
        },
        "rounds": rounds_out,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("dirs", nargs="+", help="Smoke run directories containing *_trajectory.json")
    parser.add_argument("--out", default=None, help="Optional output JSON path")
    args = parser.parse_args()

    results = [audit_trajectory_dir(Path(d)) for d in args.dirs]
    payload = {"runs": results}
    if args.out:
        out_p = Path(args.out)
        out_p.parent.mkdir(parents=True, exist_ok=True)
        out_p.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")

    # Print compact view without full round-by-round dump unless single run
    for r in results:
        compact = {k: v for k, v in r.items() if k != "rounds"}
        print(json.dumps(compact, indent=2, ensure_ascii=False))
        if len(results) == 1 and "rounds" in r:
            print("\n--- ROUND TRACE ---")
            for rnd in r["rounds"]:
                print(f"Round {rnd['round']}:")
                for a in rnd["actions"]:
                    print(f"  {a['agent']:28s} | {a['action']:55s} | inv={a['inv']}")


if __name__ == "__main__":
    main()
