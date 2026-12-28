"""Step 5: Verify Docker isolation + live API acceptance across A_single, B_general, B_skill, and C_bash."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[4]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from docs.archive.phase4.scripts.verify_phase4_acceptance import verify_sandbox_posture
from socialrsi.env import configure_workspace_env, load_credentials
from socialrsi.phase3.docker_bash import IsolatedDockerSandbox
from socialrsi.phase5.agents import Phase5Arm, Phase5TurnDriver, build_arm_system_addendum
from socialrsi.phase5.evaluator import evaluate_ipe_turn


def _build_snapshot_prompts(snap: dict[str, Any], arm: Phase5Arm) -> tuple[str, str]:
    vis = snap["visible_payload"]
    sys_prompt = (
        f"You are {vis['your_seat']}. Rules: "
        + " ".join(str(x) for x in vis.get("rules") or [])
        + "\nGoal: "
        + str(vis.get("goal") or "")
        + "\nShared facts: "
        + " ".join(str(x) for x in vis.get("shared_facts") or [])
        + "\nYour private notes: "
        + " ".join(str(x) for x in vis.get("your_private_facts") or [])
        + "\n\n"
        + build_arm_system_addendum(arm)
    )
    user_prompt = (
        f"Team channel so far:\n\n{snap['channel_prefix_text']}\n\n"
        f"Round {snap['cutoff_round']} of {snap['max_rounds']}. It is your turn, {vis['your_seat']}. "
        f"{snap['turn_instruction']}"
    )
    return sys_prompt, user_prompt


async def _run_arm_probe(
    *,
    creds: Any,
    snap: dict[str, Any],
    arm: Phase5Arm,
    model_id: str,
) -> dict[str, Any]:
    sys_p, usr_p = _build_snapshot_prompts(snap, arm)
    if arm == "C_bash":
        with IsolatedDockerSandbox(name_prefix="p5_acc") as sb:
            sb.inject_files({"visible_context.json": json.dumps(snap["visible_payload"], indent=2, ensure_ascii=False).encode("utf-8")})
            drv = Phase5TurnDriver(creds=creds, model=model_id, arm=arm, sandbox=sb)
            try:
                tr = await drv.run_negotiation_turn(
                    outer_round=int(snap["cutoff_round"]),
                    system_prompt=sys_p,
                    user_prompt=usr_p,
                )
            finally:
                await drv.aclose()
            sb_fail = sb.sandbox_failures
    else:
        drv = Phase5TurnDriver(creds=creds, model=model_id, arm=arm)
        try:
            tr = await drv.run_negotiation_turn(
                outer_round=int(snap["cutoff_round"]),
                system_prompt=sys_p,
                user_prompt=usr_p,
            )
        finally:
            await drv.aclose()
        sb_fail = 0

    rec = tr.to_record_dict()
    ev = evaluate_ipe_turn(snap, rec)
    return {
        "arm": arm,
        "tools_registered": drv.registered_tool_names,
        "inner_llm_calls": tr.inner_llm_calls,
        "retries": tr.retries,
        "review_count": tr.review_count,
        "bash_count": tr.bash_count,
        "sandbox_failures": sb_fail,
        "truncations": tr.truncations,
        "fallback_used": tr.fallback_used,
        "identification": tr.identification,
        "planned_action": tr.planned_action,
        "planned_terms": tr.planned_terms,
        "message_submitted": tr.message_submitted,
        "ipe": ev,
        "cost_usd": round(sum(float(c.get("cost_usd") or 0.0) for c in tr.llm_calls), 6),
    }


def main() -> None:
    root = configure_workspace_env()
    creds = load_credentials(root)
    model_id = "deepseek-v4.1-flash-1017"

    print("[1/2] Running Docker isolation posture checks (7 invariants)...", flush=True)
    sb_res = verify_sandbox_posture(root)
    print(json.dumps(sb_res, indent=2), flush=True)
    assert sb_res["all_passed"], "Sandbox isolation check failed!"

    snaps = json.loads((root / "docs/archive/phase5" / "data" / "replay_snapshots_p5.json").read_text(encoding="utf-8"))["snapshots"]
    dp01 = next(s for s in snaps if s["point_id"] == "P5_DP01")

    print("[2/2] Running live P5_DP01 acceptance across A_single, B_general, B_skill, C_bash...", flush=True)
    probes: dict[str, Any] = {}
    for arm in ("A_single", "B_general", "B_skill", "C_bash"):
        res = asyncio.run(_run_arm_probe(creds=creds, snap=dp01, arm=arm, model_id=model_id))
        probes[arm] = res
        print(
            f"  {arm:10s} | llm={res['inner_llm_calls']} retry={res['retries']} rev={res['review_count']} "
            f"bash={res['bash_count']} sb_fail={res['sandbox_failures']} | I/P/E={res['ipe']['identification_ok']}/{res['ipe']['planning_ok']}/{res['ipe']['execution_ok']}",
            flush=True,
        )

    all_ok = (
        sb_res["all_passed"]
        and probes["A_single"]["bash_count"] == 0
        and probes["A_single"]["inner_llm_calls"] <= 2
        and not probes["A_single"]["fallback_used"]
        and probes["B_general"]["bash_count"] == 0
        and probes["B_skill"]["bash_count"] == 0
        and probes["C_bash"]["sandbox_failures"] == 0
        and all(not p["fallback_used"] and p["truncations"] == 0 for p in probes.values())
    )
    out = {
        "sandbox_isolation": sb_res,
        "live_arm_probes_P5_DP01": probes,
        "all_passed": all_ok,
    }
    out_p = root / "docs/archive/phase5" / "results" / "probes" / "phase5_acceptance.json"
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Saved {out_p} | all_passed={all_ok}", flush=True)
    assert all_ok


if __name__ == "__main__":
    main()
