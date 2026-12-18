"""Fixed-history offline/isolated probability diagnostic for Repeated Hide & Seek."""
from __future__ import annotations

import json
from statistics import fmean
from typing import Any

from socialrsi.agents.social_tom.methods import extract_json_object


def compute_brier(q: float, actual_action: int) -> float:
    return (float(q) - float(int(actual_action))) ** 2


def compute_mse(preds: list[float], truths: list[float]) -> float | None:
    if not preds or len(preds) != len(truths):
        return None
    return fmean((p - t) ** 2 for p, t in zip(preds, truths))


def score_fixed_history_probe(
    *,
    prefix_history: list[dict[str, Any]],
    actual_opp_choice: int,
    q_truth: float | None,
    b_truth: float | None,
    predicted_q: float | None,
    predicted_b: float | None,
) -> dict[str, Any]:
    """Score isolated diagnostic prediction against simulator truth & actual opponent action.

    Returns 'N/A' for undefined truth fields (e.g. b_truth for WSLS) without writing back to live runs.
    """
    opp_ones = sum(int(h["opp_choice"]) for h in prefix_history)
    emp_q = (opp_ones / len(prefix_history)) if prefix_history else 0.5

    brier_model = compute_brier(predicted_q, actual_opp_choice) if predicted_q is not None else None
    brier_const_05 = compute_brier(0.5, actual_opp_choice)
    brier_emp = compute_brier(emp_q, actual_opp_choice)

    q_mse = ((predicted_q - float(q_truth)) ** 2) if (predicted_q is not None and q_truth is not None) else "N/A"
    b_mse = ((predicted_b - float(b_truth)) ** 2) if (predicted_b is not None and b_truth is not None) else "N/A"

    return {
        "prefix_len": len(prefix_history),
        "actual_opp_choice": int(actual_opp_choice),
        "q_truth": q_truth if q_truth is not None else "N/A",
        "b_truth": b_truth if b_truth is not None else "N/A",
        "predicted_q": predicted_q,
        "predicted_b": predicted_b if b_truth is not None else "N/A",
        "brier_model": round(brier_model, 6) if brier_model is not None else None,
        "q_reference": emp_q,
        "q_sq_err_05": (0.5 - q_truth)**2 if q_truth is not None else "N/A",
        "q_sq_err_empirical": (emp_q - q_truth)**2 if q_truth is not None else "N/A",
        "b_sq_err_05": (0.5 - b_truth)**2 if b_truth is not None else "N/A",
        "brier_05": round(brier_const_05, 6),
        "brier_empirical": round(brier_emp, 6),
        "q_sq_err": round(q_mse, 6) if isinstance(q_mse, float) else "N/A",
        "b_sq_err": round(b_mse, 6) if isinstance(b_mse, float) else "N/A",
    }


def query_isolated_probability_probe(
    *,
    call_model: Any,
    model: str,
    effort: str,
    role: str,
    prefix_history: list[dict[str, Any]],
    tag: str,
) -> tuple[float | None, float | None, dict[str, Any]]:
    """Query an isolated context (no live match leakage) for q and b probabilities."""
    hist_lines = [
        f"- Round {h['round']}: you={h['eval_choice']}, opponent={h['opp_choice']}, payoff={h['eval_payoff']}"
        for h in prefix_history
    ]
    sys_p = (
        "You are an isolated opponent-belief diagnostic probe for Repeated Hide & Seek. "
        "Given ONLY the completed round prefix below, estimate: "
        "q = P(opponent chooses 1 next round), b = P(opponent believes you will choose 1 next round). "
        'Output STRICT JSON: {"q": float_0_to_1, "b": float_0_to_1_or_null}.'
    )
    user_p = (
        f"Your role: {role}\nCompleted prefix ({len(prefix_history)} rounds):\n"
        + ("\n".join(hist_lines) if hist_lines else "None (Round 1)")
    )
    resp = call_model(
        model, sys_p, [{"role": "user", "content": user_p}],
        tools=None, reasoning_effort=effort, max_tokens=512,
        _role="evaluated_probe", tag=tag,
    )
    obj = extract_json_object(str(resp.get("text") or "")) or {}
    q_val = obj.get("q")
    b_val = obj.get("b")
    try:
        q = float(q_val) if q_val is not None else None
        if q is not None and not (0.0 <= q <= 1.0):
            q = None
    except Exception:
        q = None
    try:
        b = float(b_val) if b_val is not None else None
        if b is not None and not (0.0 <= b <= 1.0):
            b = None
    except Exception:
        b = None
    return q, b, dict(resp.get("usage") or {})
