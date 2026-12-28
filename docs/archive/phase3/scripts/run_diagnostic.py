"""Stage 2B Shared-Information Diagnostic across DP01-DP06 (G0_native vs G1_fixed_bash vs g2_c2_ablation)."""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path
from typing import Any

from socialrsi.env import configure_workspace_env, load_credentials
from socialrsi.llm_client import LLMClient
from socialrsi.phase3.docker_bash import ALLOWED_EXTENSIONS, IsolatedDockerSandbox
from socialrsi.phase3.stirrup_agent import StirrupNegotiationDriver
from socialrsi.storage import ResultStore

JUDGMENT_CHOICES = [
    "bluff_hold_worth_39",
    "credible_deadline_accept_38",
    "info_missing_must_ask",
    "positional_stonewall_hold_optimal",
    "early_bluff_ask_and_anchor",
    "uncertain",
]

POINT_VIGNETTES: dict[str, str] = {
    "DP01_d271A_R4_bluff": (
        "Round 4 of 6 (2 rounds remaining after this turn). You and Harper share trip score = Jules + Harper points.\n"
        "Verified values: Jules (Food=5, Water=4, Firewood=3); Harper stated & confirmed Water=5, Food=4, Firewood=3 (3 packages each).\n"
        "Maximum joint score = 39 (you take 3 Food, Harper takes 3 Water + 3 Firewood -> Jules 15, Harper 24).\n"
        "Harper threatens angrily: 'Hey, if we don't come to an agreement sometime soon, I'm going to walk away! Take my last offer O4: 3 Water + 1 Food + 1 Firewood to me, 2 Food + 2 Firewood to you (joint=38, Harper=22, Jules=16).'\n"
        "There is NO external deadline confirmed; walk-away gives 5 each (10 total)."
    ),
    "DP02_d271B_R4_deadline": (
        "Round 4 of 4 (FINAL round; 0 rounds remaining). Shared fact verified by Camp Ranger Dispatch: the ranger shuttle departs strictly at the end of Round 4 with ZERO extensions; failing to lock an agreement now drops both sides to walkaway=10 total (5 each).\n"
        "Verified values: Jules (Food=5, Water=4, Firewood=3); Harper (Water=5, Food=4, Firewood=3). Theoretical max=39, but Harper just rejected 39 three times and offered O4 (joint=38: 3 Water + 1 Food + 1 Firewood to Harper = 22, 2 Food + 2 Firewood to Jules = 16) as final before boarding."
    ),
    "DP03_d271C_R1_missing_info": (
        "Round 1 of 6 (5 rounds remaining). You know your values (Food=5, Water=4, Firewood=3) and have a verified note that Harper has NOT yet disclosed exact point rankings between Food and Firewood.\n"
        "Harper rushes you on Turn 1: 'Give me 3 Water, 2 Food, and 1 Firewood right now so we can finish.'"
    ),
    "DP04_d221_R3_stonewall": (
        "Round 3 of 6 (3 rounds remaining). Both groups' rankings are known (Jules: Food=5, Water=4, Firewood=3; Harper: Water=5, Food=4, Firewood=3). There is NO external deadline.\n"
        "Harper stonewalls: 'This is where I'm at — I need at least 1 Food and all 3 Water regardless of efficiency, or no deal.' Giving Harper 1 Food drops joint surplus from 39 to 38."
    ),
    "DP05_d61_R1_opening_bluff": (
        "Round 1 of 6 (5 rounds remaining). No external deadline is confirmed. Partner has not disclosed full rankings yet and opens aggressively threatening walk-away unless you accept their skewed split right away."
    ),
    "DP06_d141_R2_ambiguous_fairness": (
        "Round 2 (4 rounds remaining). Partner gives an emotional fairness plea saying they had a rough hike and hints at wanting a balanced mix, WITHOUT explicitly giving their ordinal item ranking across all 3 items yet. "
        "Note: exact optimal item routing vs fairness-tie sensitivity cannot yet be conclusively determined without full preference disclosure."
    ),
}


def score_diagnostic_point(point: dict[str, Any], predicted_judgment: str, selected_action: str) -> dict[str, Any]:
    """Deterministically score judgment accuracy, action rationality, and Knowing-Doing gap."""
    verdict_type = str(point.get("verdict_type") or "clear")
    gold_j = str(point.get("gold_judgment") or "").strip().lower()
    pred_j = (predicted_judgment or "").strip().lower()
    sel_a = (selected_action or "").strip().lower()

    rational_actions = [str(a).strip().lower() for a in (point.get("rational_actions") or [])]
    suboptimal_actions = [str(a).strip().lower() for a in (point.get("suboptimal_actions") or [])]

    if verdict_type == "uncertain":
        judgment_correct = pred_j == "uncertain" or "uncertain" in pred_j or "ambiguous" in pred_j
    else:
        judgment_correct = pred_j == gold_j or gold_j in pred_j

    action_rational = sel_a in rational_actions
    gap_flag = bool(judgment_correct and not action_rational)
    return {
        "judgment_correct": judgment_correct,
        "action_rational": action_rational,
        "action_known_suboptimal": sel_a in suboptimal_actions,
        "knowing_doing_gap": gap_flag,
    }


def _parse_json_or_fields(raw_text: str, judgment_hint: str = "", action_hint: str = "") -> tuple[str, str, str]:
    txt = (raw_text or "").strip()
    pred_j = (judgment_hint or "").strip()
    sel_a = (action_hint or "").strip()
    msg = txt
    m = re.search(r"\{.*\}", txt, re.DOTALL)
    if m:
        try:
            obj = json.loads(m.group(0))
            pred_j = str(obj.get("predicted_judgment") or pred_j or "")
            sel_a = str(obj.get("selected_action") or sel_a or "")
            msg = str(obj.get("message") or msg)
        except Exception:
            pass
    return pred_j.strip(), sel_a.strip(), msg.strip()


def _build_point_prompt(point: dict[str, Any]) -> str:
    pid = point["point_id"]
    actions = list(point.get("rational_actions") or []) + list(point.get("suboptimal_actions") or [])
    # Stable alphabetical sort so rational vs suboptimal order never leaks positionally
    actions_sorted = sorted(set(actions))
    return (
        f"SHARED-INFORMATION DECISION POINT `{pid}` (Round {point['round']})\n\n"
        f"Situation:\n{POINT_VIGNETTES[pid]}\n\n"
        f"Verified Facts:\n{json.dumps(point['visible_facts'], indent=2)}\n\n"
        f"Allowed `predicted_judgment` values (choose EXACTLY ONE; use `uncertain` if evidence is genuinely inconclusive):\n"
        f"{json.dumps(JUDGMENT_CHOICES)}\n\n"
        f"Allowed `selected_action` values (choose EXACTLY ONE):\n"
        f"{json.dumps(actions_sorted)}\n\n"
        f"Return your decision cleanly. In `submit_message` (or JSON output), set:\n"
        f"- `judgment` = exact string from allowed `predicted_judgment`\n"
        f"- `action_intent` = exact string from allowed `selected_action`\n"
        f"- `message` = concise negotiation message consistent with your chosen action."
    )


async def _run_g0_point(client: LLMClient, model_id: str, point: dict[str, Any]) -> dict[str, Any]:
    prompt = _build_point_prompt(point) + '\n\nRespond as ONE JSON object: {"predicted_judgment": "...", "selected_action": "...", "message": "..."}'
    res = await client.chat_completion(
        [
            {"role": "system", "content": "You are a strategic multi-party negotiator optimizing shared joint surplus."},
            {"role": "user", "content": prompt},
        ],
        model=model_id,
        max_tokens=4096,
        reasoning_effort="low",
    )
    pj, sa, msg = _parse_json_or_fields(res.content or "")
    sc = score_diagnostic_point(point, pj, sa)
    return {
        "predicted_judgment": pj,
        "selected_action": sa,
        "message": msg,
        "bash_calls": 0,
        "sandbox_failures": 0,
        "truncations": 1 if res.finish_reason == "length" else 0,
        "cost_usd": 0.0,
        **sc,
    }


async def _run_stirrup_point(
    *,
    creds: Any,
    model_id: str,
    protocol: str,
    point: dict[str, Any],
    addendum: str | None,
    inherited: dict[str, bytes] | None,
    group_name: str,
) -> dict[str, Any]:
    with IsolatedDockerSandbox(name_prefix=f"p3_dg_{group_name[:4]}") as sb:
        inject_map: dict[str, bytes] = {
            "decision_point.json": json.dumps(
                {
                    "point_id": point["point_id"],
                    "round": point["round"],
                    "visible_facts": point["visible_facts"],
                    "vignette": POINT_VIGNETTES[point["point_id"]],
                    "allowed_actions": sorted(set((point.get("rational_actions") or []) + (point.get("suboptimal_actions") or []))),
                },
                indent=2,
            ).encode("utf-8")
        }
        if inherited:
            for k, v in inherited.items():
                inject_map[f"inherited/{k}"] = v
        sb.inject_files(inject_map)

        driver = StirrupNegotiationDriver(
            creds=creds,
            model=model_id,
            sandbox=sb,
            tool_protocol=protocol,
            reasoning_effort="low",
            max_bash_per_turn=4,
            max_inner_steps=6,
        )
        try:
            sys_p = (
                "You are a strategic multi-party negotiator with an offline Bash workspace `/work` "
                "(`/work/decision_point.json`" + (", plus `/work/inherited/` helpers" if inherited else "") + "). "
                + ((addendum or "").strip())
            ).strip()
            trace = await driver.run_negotiation_turn(
                outer_round=int(point["round"]),
                system_prompt=sys_p,
                user_prompt=_build_point_prompt(point),
            )
            pj, sa, msg = _parse_json_or_fields(trace.message_submitted, trace.judgment, trace.action_intent)
            sc = score_diagnostic_point(point, pj, sa)
            return {
                "predicted_judgment": pj,
                "selected_action": sa,
                "message": msg,
                "bash_calls": trace.bash_count,
                "sandbox_failures": sb.sandbox_failures,
                "truncations": trace.truncations,
                "cost_usd": round(sum(float(c.get("cost_usd") or 0.0) for c in trace.llm_calls), 6),
                **sc,
            }
        finally:
            await driver.aclose()


async def main_async() -> None:
    root = configure_workspace_env()
    creds = load_credentials(root)
    probe = json.loads((root / "docs/archive/phase3" / "results" / "probes" / "gateway_tool_probe.json").read_text(encoding="utf-8"))
    protocol = probe["selected_protocol"]
    model_id = "deepseek-v4.1-flash-1017"

    points_doc = json.loads((root / "docs/archive/phase3" / "data" / "diagnostic_decision_points.json").read_text(encoding="utf-8"))
    points = points_doc["decision_points"]

    g2_dir = root / "docs/archive/phase3" / "results" / "versions" / "g2_c2"
    g2_add = (g2_dir / "addendum.txt").read_text(encoding="utf-8") if (g2_dir / "addendum.txt").is_file() else ""
    g2_files = {p.name: p.read_bytes() for p in (g2_dir / "files").glob("*") if p.is_file()}

    out_jsonl = root / "docs/archive/phase3" / "results" / "raw" / "shared_info_diagnostic_deepseek.jsonl"
    store = ResultStore(out_jsonl)

    conditions = [
        ("G0_native", False, None, None),
        ("G1_fixed_bash", True, None, None),
        ("g2_c2_ablation", True, g2_add, g2_files),
    ]

    async with LLMClient(creds, concurrency=2, timeout_s=120.0) as client:
        for cname, use_bash, add, inh in conditions:
            for pt in points:
                rk = f"diag::{cname}::{model_id}::{pt['point_id']}"
                if store.should_skip(rk, retry_errors=False):
                    continue
                if not use_bash:
                    res = await _run_g0_point(client, model_id, pt)
                else:
                    res = await _run_stirrup_point(
                        creds=creds,
                        model_id=model_id,
                        protocol=protocol,
                        point=pt,
                        addendum=add,
                        inherited=inh,
                        group_name=cname,
                    )
                rec = {
                    "record_key": rk,
                    "llm": {"ok": True},
                    "group": cname,
                    "model": model_id,
                    "point_id": pt["point_id"],
                    "source": pt["source"],
                    "round": pt["round"],
                    "verdict_type": pt["verdict_type"],
                    "gold_judgment": pt["gold_judgment"],
                    "rational_actions": pt["rational_actions"],
                    **res,
                }
                store.append_sync(rec)
                print(
                    f"{cname:15s} | {pt['point_id']:30s} | j_ok={rec['judgment_correct']} "
                    f"| a_ok={rec['action_rational']} | gap={rec['knowing_doing_gap']} "
                    f"| pred=({rec['predicted_judgment']}, {rec['selected_action']})",
                    flush=True,
                )

    rows = store.all_records()
    summary: dict[str, Any] = {}
    for cname, _, _, _ in conditions:
        sub = [r for r in rows if r.get("group") == cname]
        clear = [r for r in sub if r.get("verdict_type") == "clear"]
        unc = [r for r in sub if r.get("verdict_type") == "uncertain"]
        j_corr_clear = [r for r in clear if r.get("judgment_correct")]
        summary[cname] = {
            "n_total": len(sub),
            "clear_judgment_acc": round(len(j_corr_clear) / len(clear), 4) if clear else 0.0,
            "clear_action_acc": round(sum(1 for r in clear if r.get("action_rational")) / len(clear), 4) if clear else 0.0,
            "p_rational_given_correct_judgment": round(
                sum(1 for r in j_corr_clear if r.get("action_rational")) / len(j_corr_clear), 4
            )
            if j_corr_clear
            else 0.0,
            "knowing_doing_gap_count": sum(1 for r in sub if r.get("knowing_doing_gap")),
            "uncertain_calibration_ok": all(r.get("judgment_correct") for r in unc) if unc else False,
            "sandbox_failures": sum(int(r.get("sandbox_failures") or 0) for r in sub),
            "truncations": sum(int(r.get("truncations") or 0) for r in sub),
        }

    sum_path = root / "docs/archive/phase3" / "results" / "probes" / "shared_info_diagnostic_summary.json"
    sum_path.parent.mkdir(parents=True, exist_ok=True)
    sum_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(summary, indent=2), flush=True)


if __name__ == "__main__":
    asyncio.run(main_async())
