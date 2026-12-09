"""Statistical metrics, conditional gap diagnostics, and paired tests."""

from __future__ import annotations

import math
import random
from typing import Any

from scipy.stats import binomtest


def wilson_ci(k: int, n: int, z: float = 1.959963984540054) -> tuple[float, float]:
    """Return Wilson score 95% confidence interval (lower, upper) in [0, 1]."""
    if n <= 0:
        return (0.0, 0.0)
    p = k / n
    denom = 1.0 + (z * z) / n
    center = (p + (z * z) / (2.0 * n)) / denom
    half = (z * math.sqrt((p * (1.0 - p) + (z * z) / (4.0 * n)) / n)) / denom
    return (max(0.0, center - half), min(1.0, center + half))


def summarize_records(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute accuracy, parse-failure rate, and Wilson CI for a set of records."""
    n = len(records)
    if n == 0:
        return {
            "n": 0,
            "n_api_ok": 0,
            "n_parsed": 0,
            "parse_fail_rate": 0.0,
            "correct": 0,
            "strict_acc": 0.0,
            "strict_ci95": [0.0, 0.0],
            "parsed_acc": 0.0,
        }
    n_api_ok = sum(1 for r in records if (r.get("llm") or {}).get("ok"))
    parsed_recs = [r for r in records if (r.get("parsed") or {}).get("parse_status") == "ok"]
    n_parsed = len(parsed_recs)
    correct = sum(1 for r in records if (r.get("parsed") or {}).get("is_correct"))
    ci_lo, ci_hi = wilson_ci(correct, n)

    prompt_toks = [r["llm"]["prompt_tokens"] for r in records if (r.get("llm") or {}).get("prompt_tokens") is not None]
    compl_toks = [r["llm"]["completion_tokens"] for r in records if (r.get("llm") or {}).get("completion_tokens") is not None]
    reason_toks = [r["llm"]["reasoning_tokens"] for r in records if (r.get("llm") or {}).get("reasoning_tokens") is not None]
    latencies = [r["llm"]["latency_s"] for r in records if (r.get("llm") or {}).get("latency_s") is not None]

    return {
        "n": n,
        "n_api_ok": n_api_ok,
        "n_parsed": n_parsed,
        "parse_fail_count": n - n_parsed,
        "parse_fail_rate": (n - n_parsed) / n,
        "correct": correct,
        "strict_acc": correct / n,
        "strict_ci95": [ci_lo, ci_hi],
        "parsed_acc": (correct / n_parsed) if n_parsed else 0.0,
        "mean_prompt_tokens": (sum(prompt_toks) / len(prompt_toks)) if prompt_toks else None,
        "mean_completion_tokens": (sum(compl_toks) / len(compl_toks)) if compl_toks else None,
        "mean_reasoning_tokens": (sum(reason_toks) / len(reason_toks)) if reason_toks else None,
        "mean_latency_s": (sum(latencies) / len(latencies)) if latencies else None,
    }


def avalon_binary_metrics(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute Avalon-ToM-Bench macro-F1, TPR, TNR, and Yes/True bias on parsed items."""
    base = summarize_records(records)
    tp = fp = tn = fn = 0
    for r in records:
        parsed = r.get("parsed") or {}
        if parsed.get("parse_status") != "ok":
            continue
        pred = parsed.get("predicted")
        gold = r.get("gold_answer")
        if pred == "Yes" and gold == "Yes":
            tp += 1
        elif pred == "Yes" and gold == "No":
            fp += 1
        elif pred == "No" and gold == "No":
            tn += 1
        elif pred == "No" and gold == "Yes":
            fn += 1

    n_valid = tp + fp + tn + fn
    if n_valid == 0:
        base.update({"macro_f1": 0.0, "tpr": 0.0, "tnr": 0.0, "pred_true_rate": 0.0, "bias_pp": 0.0})
        return base

    def _f1(t_pos: int, f_pos: int, f_neg: int) -> float:
        prec = t_pos / (t_pos + f_pos) if (t_pos + f_pos) else 0.0
        rec = t_pos / (t_pos + f_neg) if (t_pos + f_neg) else 0.0
        return (2.0 * prec * rec / (prec + rec)) if (prec + rec) else 0.0

    f1_t = _f1(tp, fp, fn)
    f1_f = _f1(tn, fn, fp)
    pred_t = (tp + fp) / n_valid
    gold_t = (tp + fn) / n_valid
    tpr = tp / (tp + fn) if (tp + fn) else 0.0
    tnr = tn / (tn + fp) if (tn + fp) else 0.0
    base.update(
        {
            "n_scored_confusion": n_valid,
            "tp": tp,
            "fp": fp,
            "tn": tn,
            "fn": fn,
            "f1_true": f1_t,
            "f1_false": f1_f,
            "macro_f1": 0.5 * (f1_t + f1_f),
            "tpr": tpr,
            "tnr": tnr,
            "pred_true_rate": pred_t,
            "gold_true_rate": gold_t,
            "bias_pp": (pred_t - gold_t) * 100.0,
        }
    )
    return base


def mcnemar_test(correct_a: list[bool], correct_b: list[bool]) -> dict[str, Any]:
    """Run exact two-sided McNemar test on paired boolean correctness vectors."""
    if len(correct_a) != len(correct_b):
        raise ValueError("Paired correctness lists must have equal length")
    n10 = sum(1 for a, b in zip(correct_a, correct_b) if a and not b)
    n01 = sum(1 for a, b in zip(correct_a, correct_b) if not a and b)
    n11 = sum(1 for a, b in zip(correct_a, correct_b) if a and b)
    n00 = sum(1 for a, b in zip(correct_a, correct_b) if not a and not b)
    discordant = n10 + n01
    p_val = float(binomtest(min(n10, n01), discordant, 0.5, alternative="two-sided").pvalue) if discordant > 0 else 1.0
    n = len(correct_a)
    return {
        "n": n,
        "n11": n11,
        "n10_a_only": n10,
        "n01_b_only": n01,
        "n00": n00,
        "delta_acc": ((n01 - n10) / n) if n else 0.0,
        "p_value": p_val,
    }


def paired_conditional_gap(
    ms_records: list[dict[str, Any]],
    app_records: list[dict[str, Any]],
    *,
    n_boot: int = 2000,
    seed: int = 42,
) -> dict[str, Any]:
    """Compute 2x2 contingency table, conditional gap G = N10/(N11+N10), and bootstrap CIs."""
    ms_by_sc = {r["scenario_id"]: bool((r.get("parsed") or {}).get("is_correct")) for r in ms_records}
    app_by_sc = {r["scenario_id"]: bool((r.get("parsed") or {}).get("is_correct")) for r in app_records}
    common_ids = sorted(set(ms_by_sc) & set(app_by_sc))
    if not common_ids:
        return {"n_paired": 0}

    pairs = [(ms_by_sc[sid], app_by_sc[sid]) for sid in common_ids]
    n = len(pairs)
    n11 = sum(1 for m, a in pairs if m and a)
    n10 = sum(1 for m, a in pairs if m and not a)
    n01 = sum(1 for m, a in pairs if not m and a)
    n00 = sum(1 for m, a in pairs if not m and not a)

    ms_acc = (n11 + n10) / n
    app_acc = (n11 + n01) / n
    raw_gap = ms_acc - app_acc

    denom = n11 + n10
    cond_gap = (n10 / denom) if denom > 0 else 0.0
    g_lo, g_hi = wilson_ci(n10, denom) if denom > 0 else (0.0, 0.0)

    rng = random.Random(seed)
    boot_raw: list[float] = []
    boot_cond: list[float] = []
    for _ in range(n_boot):
        sample = [pairs[rng.randrange(n)] for _ in range(n)]
        bm11 = sum(1 for m, a in sample if m and a)
        bm10 = sum(1 for m, a in sample if m and not a)
        bm01 = sum(1 for m, a in sample if not m and a)
        b_ms = (bm11 + bm10) / n
        b_app = (bm11 + bm01) / n
        boot_raw.append(b_ms - b_app)
        b_den = bm11 + bm10
        if b_den > 0:
            boot_cond.append(bm10 / b_den)

    boot_raw.sort()
    boot_cond.sort()

    def _pct(arr: list[float], q: float) -> float:
        if not arr:
            return 0.0
        idx = min(len(arr) - 1, max(0, int(round(q * (len(arr) - 1)))))
        return arr[idx]

    return {
        "n_paired": n,
        "ms_acc": ms_acc,
        "app_acc": app_acc,
        "explicit_to_applied_gap": raw_gap,
        "explicit_to_applied_boot_ci95": [_pct(boot_raw, 0.025), _pct(boot_raw, 0.975)],
        "N11": n11,
        "N10": n10,
        "N01": n01,
        "N00": n00,
        "cond_denom": denom,
        "conditional_gap_G": cond_gap,
        "conditional_gap_wilson_ci95": [g_lo, g_hi],
        "conditional_gap_boot_ci95": [_pct(boot_cond, 0.025), _pct(boot_cond, 0.975)],
        "mcnemar_ms_vs_app": mcnemar_test([m for m, _ in pairs], [a for _, a in pairs]),
    }


def common_correct_conditional_comparison(
    ms_a: list[dict[str, Any]],
    app_a: list[dict[str, Any]],
    ms_b: list[dict[str, Any]],
    app_b: list[dict[str, Any]],
) -> dict[str, Any]:
    """Compare conditional gap G across conditions A and B on the common MS-correct subset."""
    ma = {r["scenario_id"]: bool((r.get("parsed") or {}).get("is_correct")) for r in ms_a}
    aa = {r["scenario_id"]: bool((r.get("parsed") or {}).get("is_correct")) for r in app_a}
    mb = {r["scenario_id"]: bool((r.get("parsed") or {}).get("is_correct")) for r in ms_b}
    ab = {r["scenario_id"]: bool((r.get("parsed") or {}).get("is_correct")) for r in app_b}

    common_all = sorted(set(ma) & set(aa) & set(mb) & set(ab))
    common_ms_correct = [sid for sid in common_all if ma[sid] and mb[sid]]
    n_c = len(common_ms_correct)
    if n_c == 0:
        return {"n_common_all": len(common_all), "n_common_ms_correct": 0}

    vec_a = [aa[sid] for sid in common_ms_correct]
    vec_b = [ab[sid] for sid in common_ms_correct]
    g_a = sum(1 for x in vec_a if not x) / n_c
    g_b = sum(1 for x in vec_b if not x) / n_c
    return {
        "n_common_all": len(common_all),
        "n_common_ms_correct": n_c,
        "G_A": g_a,
        "G_A_ci95": list(wilson_ci(sum(1 for x in vec_a if not x), n_c)),
        "G_B": g_b,
        "G_B_ci95": list(wilson_ci(sum(1 for x in vec_b if not x), n_c)),
        "delta_G_B_minus_A": g_b - g_a,
        "mcnemar_app_A_vs_B": mcnemar_test(vec_a, vec_b),
    }
