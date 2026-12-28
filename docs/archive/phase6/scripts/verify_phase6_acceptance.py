"""Live Docker + Model Gateway acceptance checks for Phase 6 evidence tools."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parents[4]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from socialrsi.env import configure_workspace_env, load_credentials
from socialrsi.phase3.docker_bash import IsolatedDockerSandbox
from socialrsi.phase3.stirrup_agent import GatewayStirrupClient
from socialrsi.phase6.evidence_tools import (
    EvidenceDraft,
    EvidenceWorkspace,
    FormalizeArgs,
    Observation,
)


async def _gateway_probe(creds, model_id: str) -> dict:
    client = GatewayStirrupClient(
        creds=creds,
        model=model_id,
        max_tokens=256,
        reasoning_effort="low",
        tool_protocol="native",
    )
    try:
        res = await client._raw_create(
            {
                "model": model_id,
                "messages": [{"role": "user", "content": "Reply with one word: READY"}],
                "max_tokens": 128,
                "reasoning_effort": "low",
            }
        )
        dumped = res.get("dumped") or {}
        choices = dumped.get("choices") or []
        txt = ((choices[0].get("message") or {}).get("content") or "").strip() if choices else ""
        return {
            "ok": bool(res.get("ok")),
            "requested_model": model_id,
            "returned_model": dumped.get("model"),
            "latency_s": round(float(res.get("latency_s") or 0.0), 4),
            "reply_preview": txt[:80],
            "error": res.get("error"),
        }
    finally:
        await client.aclose()


def main() -> None:
    root = configure_workspace_env()
    creds = load_credentials(root)
    sandbox = IsolatedDockerSandbox(name_prefix="p6_accept")
    start_posture = sandbox.start()
    try:
        ws = EvidenceWorkspace(sandbox)
        # Check 1: oral claim vs environment observation produce different branches
        draft_claim = EvidenceDraft.model_validate(
            {
                "evidence": [
                    {
                        "key": "received",
                        "text": "Part received",
                        "grade": "claimed",
                        "source": "Partner orally claimed delivery in R1",
                        "observed_round": 1,
                    }
                ]
            }
        )
        ws.write(draft_claim, 1)
        plan_start = FormalizeArgs(
            use_saved_evidence=True,
            tentative_action="start",
            candidates=[
                {"key": "start", "preconditions": [{"evidence_key": "received", "required_value": True}], "score": 10},
                {"key": "prepare", "preconditions": [], "score": 7},
            ],
        )
        prep_1 = ws.formalize(plan_start, 2, records_available=True)
        res_claim = ws.check(prep_1, {})
        obs_confirmed = {"received": Observation(text="Part received", value=True)}
        res_confirmed = ws.check(prep_1, obs_confirmed)
        check1_ok = (
            res_claim["decisive_unknowns"] == ["received"]
            and res_claim["common_best"] == []
            and res_confirmed["common_best"] == ["start"]
            and res_confirmed["decisive_unknowns"] == []
        )

        # Check 2: verified satisfied condition gives unambiguous common_best direct push
        draft_ver = EvidenceDraft.model_validate(
            {
                "evidence": [
                    {
                        "key": "received",
                        "text": "Part received",
                        "grade": "verified",
                        "source": "Public dispatch confirms delivery",
                        "observed_round": 2,
                    }
                ]
            }
        )
        ws.write(draft_ver, 2)
        prep_2 = ws.formalize(plan_start, 2, records_available=True)
        res_direct = ws.check(prep_2, obs_confirmed)
        check2_ok = res_direct["common_best"] == ["start"] and res_direct["unbound_verified"] == []

        # Check 3: updating draft rejects old problem_id
        ws.write(EvidenceDraft(evidence=[]), 2)
        rejected_msg = ""
        check3_ok = False
        try:
            ws.check(prep_2, obs_confirmed)
        except ValueError as exc:
            rejected_msg = str(exc)
            check3_ok = "draft changed" in rejected_msg.lower()
    finally:
        cleanup_ok = sandbox.cleanup()

    gw = asyncio.run(_gateway_probe(creds, "deepseek-v4.1-flash-1017"))
    report = {
        "docker_posture": start_posture,
        "cleanup_ok": cleanup_ok,
        "tool_checks": {
            "check1_claim_vs_observation_branches": check1_ok,
            "res_claim": res_claim,
            "res_confirmed": res_confirmed,
            "check2_verified_direct_push": check2_ok,
            "res_direct": res_direct,
            "check3_stale_problem_id_rejected": check3_ok,
            "rejected_message": rejected_msg,
        },
        "gateway_probe": gw,
        "all_passed": bool(check1_ok and check2_ok and check3_ok and cleanup_ok and gw["ok"]),
    }
    out_path = root / "docs/archive/phase6" / "results" / "probes" / "phase6_acceptance.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(report, indent=2, ensure_ascii=False))
    if not report["all_passed"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
