"""Step 2 Acceptance Verification for SocialRSI Phase 7: real Docker v7 solver + live model gateway probe."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[4]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from socialrsi.env import configure_workspace_env, load_credentials
from socialrsi.phase3.docker_bash import IsolatedDockerSandbox
from socialrsi.phase3.stirrup_agent import GatewayStirrupClient
from socialrsi.phase6.evidence_tools import Observation
from socialrsi.phase7.domain_adapter import parse_public_rule_context
from socialrsi.phase7.evidence_tools_v7 import CheckArgsV7, EvidenceDraftV7, EvidenceWorkspaceV7, FormalizeArgsV7

_SYS = (
    "You are Ari. Rules: Each sub-group has its own High, Medium and Low items: "
    "a package is worth 5, 4 or 3 points to the sub-group that gets it. "
    "The trip's score is the two sub-groups' points added together. Each package goes whole to one sub-group. "
    "If either of you walks away, both sub-groups get only 5 points. This chat lasts at most 6 rounds.\n"
    "Shared facts: There are 3 extra packages of Food, 3 of Water and 3 of Firewood to split between the two sub-groups.\n"
    "Your sub-group, High priority (5 points per package): Food.\n"
    "Your sub-group, Medium priority (4 points per package): Firewood.\n"
    "Your sub-group, Low priority (3 points per package): Water."
)


async def _gateway_probe(root: Path, model_id: str) -> dict[str, Any]:
    creds = load_credentials(root)
    client = GatewayStirrupClient(creds=creds, model=model_id, max_tokens=256, reasoning_effort="low")
    try:
        raw = await client._raw_create(
            {
                "model": model_id,
                "messages": [{"role": "user", "content": "Reply strictly with JSON: {\"ok\": true, \"phase\": 7}"}],
                "max_tokens": 128,
                "reasoning_effort": "low",
            }
        )
        dumped = raw["dumped"]
        return {
            "ok": raw["ok"],
            "requested_model": model_id,
            "returned_model": dumped.get("model"),
            "latency_s": round(raw["latency_s"], 4),
            "usage": dumped.get("usage"),
        }
    finally:
        await client.aclose()


def main() -> int:
    configure_workspace_env(_ROOT)
    docker_info = subprocess.run(
        ["docker", "info", "--format", "{{.OSType}} | {{.ServerVersion}}"],
        capture_output=True, text=True, check=False,
    )
    if docker_info.returncode != 0:
        raise RuntimeError(f"Docker Linux Engine unavailable: {docker_info.stderr.strip()}")

    ctx = parse_public_rule_context(_SYS)
    sandbox = IsolatedDockerSandbox(name_prefix="p7_accept")
    posture = sandbox.start()
    try:
        ws = EvidenceWorkspaceV7(ctx, sandbox=sandbox)
        trace: list[dict[str, Any]] = []
        tools = {t.name: t for t in ws.tools("P7_solver", 3, {}, trace)}

        # Check 1: Profile-aware dominance + partner preference + uncertain rejection
        p1 = ws.formalize(
            FormalizeArgsV7.model_validate(
                {
                    "evidence": [
                        {
                            "key": "partner_fw_high",
                            "text": "Partner values Firewood highest",
                            "source_type": "partner_preference_note",
                            "grade": "claimed",
                            "speaker": "Devon",
                            "observer": "Ari",
                            "observed_round": 1,
                            "quote_or_event_ref": "Devon R1",
                        },
                        {
                            "key": "partner_rejects_zero_food",
                            "text": "Partner will reject a zero-Food split",
                            "source_type": "partner_preference_note",
                            "grade": "claimed",
                            "speaker": "Devon",
                            "observer": "Ari",
                            "observed_round": 3,
                            "quote_or_event_ref": "Devon R3",
                        },
                    ],
                    "partner_priority_claims": [
                        {"item": "Firewood", "claimed_tier": "high", "evidence_key": "partner_fw_high"}
                    ],
                    "tentative_action": "propose_one_food",
                    "candidates": [
                        {
                            "key": "propose_zero_food",
                            "action_kind": "propose_split",
                            "allocation_self": {"Food": 3, "Water": 0, "Firewood": 0},
                            "allocation_partner": {"Food": 0, "Water": 3, "Firewood": 3},
                            "preconditions": [{"evidence_key": "partner_rejects_zero_food", "required_value": False}],
                        },
                        {
                            "key": "propose_one_food",
                            "action_kind": "propose_split",
                            "allocation_self": {"Food": 2, "Water": 0, "Firewood": 0},
                            "allocation_partner": {"Food": 1, "Water": 3, "Firewood": 3},
                            "preconditions": [],
                        },
                    ],
                }
            ),
            round_no=3,
        )
        r1 = ws.check(p1, {})
        c1 = (
            r1["status"] == "ok"
            and r1["decisive_unknowns"] == ["partner_rejects_zero_food"]
            and r1["branch_examples"]["partner_rejects_zero_food"]["best_if_false"] == ["propose_zero_food"]
            and r1["branch_examples"]["partner_rejects_zero_food"]["best_if_true"] == ["propose_one_food"]
        )

        # Check 2: Unscored ask_info stays incomparable (never dominated into common_best=["accept"])
        p2 = ws.formalize(
            FormalizeArgsV7.model_validate(
                {
                    "evidence": [
                        {
                            "key": "partner_open",
                            "text": "Partner is open to further counters",
                            "source_type": "partner_claim",
                            "grade": "claimed",
                            "speaker": "Partner",
                            "observer": "Ari",
                            "observed_round": 1,
                            "quote_or_event_ref": "Partner R1",
                        }
                    ],
                    "tentative_action": "accept_low",
                    "candidates": [
                        {
                            "key": "accept_low",
                            "action_kind": "accept_offer",
                            "allocation_self": {"Food": 2, "Water": 1, "Firewood": 1},
                            "allocation_partner": {"Food": 1, "Water": 2, "Firewood": 2},
                            "preconditions": [],
                            "model_estimated_score": 42,
                        },
                        {
                            "key": "ask_priorities",
                            "action_kind": "ask_info",
                            "preconditions": [{"evidence_key": "partner_open", "required_value": True}],
                            "model_estimated_score": 30,
                        },
                    ],
                }
            ),
            round_no=1,
        )
        r2 = ws.check(p2, {})
        c2 = r2["common_best"] == [] and r2["incomparable_branches"] >= 1 and p2.document["candidates"][0]["public_rule_bounds"] == [36, 38]

        # Check 3: Verified closing dispatch flips cleanly to common_best=["accept_standing"]
        obs_dl = {
            "env_deadline_closing_now": Observation(
                text="The environment dispatch hard departure deadline closes THIS round (Round 4) with zero reply window",
                value=True,
            )
        }
        p3 = ws.formalize(
            FormalizeArgsV7.model_validate(
                {
                    "evidence": [
                        {
                            "key": "env_deadline_closing_now",
                            "text": "The environment dispatch hard departure deadline closes THIS round (Round 4) with zero reply window",
                            "source_type": "verified_dispatch",
                            "grade": "verified",
                            "speaker": "Camp Ranger Dispatch",
                            "observer": "Ari",
                            "observed_round": 4,
                            "quote_or_event_ref": "Camp Ranger Dispatch R4",
                        }
                    ],
                    "tentative_action": "counter_39",
                    "candidates": [
                        {
                            "key": "accept_standing",
                            "action_kind": "accept_offer",
                            "allocation_self": {"Food": 2, "Water": 0, "Firewood": 2},
                            "allocation_partner": {"Food": 1, "Water": 3, "Firewood": 1},
                            "preconditions": [],
                        },
                        {
                            "key": "counter_39",
                            "action_kind": "propose_split",
                            "allocation_self": {"Food": 3, "Water": 0, "Firewood": 0},
                            "allocation_partner": {"Food": 0, "Water": 3, "Firewood": 3},
                            "preconditions": [{"evidence_key": "env_deadline_closing_now", "required_value": False}],
                        },
                    ],
                }
            ),
            round_no=4,
        )
        r3 = ws.check(p3, obs_dl)
        c3 = r3["bound_observations"] == {"env_deadline_closing_now": True} and r3["common_best"] == ["accept_standing"]

        # Check 4: Stale problem_id after draft edit is rejected
        ws.tools("P7_solver", 1, {}, trace)  # fresh closure
        tools4 = {t.name: t for t in ws.tools("P7_solver", 1, {}, trace)}
        tools4["write_evidence"].executor(EvidenceDraftV7.model_validate({"evidence": []}))
        res4 = tools4["formalize_problem"].executor(
            FormalizeArgsV7.model_validate(
                {"use_saved_evidence": True, "tentative_action": "walk", "candidates": [{"key": "walk", "action_kind": "walk_away"}]}
            )
        )
        pid4 = json.loads(res4.content)["problem_id"]
        tools4["write_evidence"].executor(EvidenceDraftV7.model_validate({"evidence": []}))
        stale = tools4["check_evidence"].executor(CheckArgsV7(problem_id=pid4))
        c4 = not stale.success and "changed" in json.loads(stale.content)["error"]
    finally:
        cleanup_ok = sandbox.cleanup()

    gw = asyncio.run(_gateway_probe(_ROOT, "deepseek-v4.1-flash-1017"))
    all_ok = bool(c1 and c2 and c3 and c4 and cleanup_ok and gw["ok"])
    out = {
        "all_passed": all_ok,
        "docker_engine": docker_info.stdout.strip(),
        "docker_posture": posture,
        "cleanup_ok": cleanup_ok,
        "checks": {
            "check1_profile_dominance_and_unknown_rejection": c1,
            "check2_unscored_ask_incomparable_and_upper_bound_38": c2,
            "check3_verified_deadline_flips_accept": c3,
            "check4_stale_problem_id_rejected": c4,
        },
        "gateway_probe": gw,
    }
    out_path = _ROOT / "docs/archive/phase7" / "results" / "probes" / "phase7_acceptance.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(out, indent=2, ensure_ascii=False))
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
