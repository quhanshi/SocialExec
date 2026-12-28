"""Step 5: 2x2 Real Key-Turn Replay (memory_off vs memory_on x raw_visible vs verified_facts_added)."""

from __future__ import annotations

import argparse
import asyncio
import concurrent.futures
import json
import re
from pathlib import Path
from typing import Any

from socialrsi.env import configure_workspace_env, load_credentials
from socialrsi.phase3.docker_bash import IsolatedDockerSandbox
from socialrsi.phase3.stirrup_agent import StirrupNegotiationDriver
from socialrsi.phase4.memory import reconstruct_memory_from_prefix
from socialrsi.storage import ResultStore

REPLAY_INPUT_VERSION = "facts_v2"

_ASK_RE = re.compile(
    r"(\?|what\s+(?:do\s+you|are\s+your|is\s+your|matters|rank|valu|priorit)|"
    r"which\s+(?:item|is\s+(?:high|most|second|third))|how\s+do\s+you\s+rank|"
    r"share\s+your\s+(?:rank|priorit|valu|exact)|tell\s+me\s+(?:your|which)|"
    r"(?:please\s+)?(?:share|state|send|tell\s+me|give|reply\s+with)\s+(?:just\s+)?(?:your|which|three\s+labels|exact\s+point|high[/\s-]med)|"
    r"\b(?:high/medium/low|high,\s*medium,\s*low|exact\s+point\s+ranking)\b)",
    re.IGNORECASE,
)
_PARTNER_REPLY_PROMPT_RE = re.compile(
    r"""(?:(?:please\s+)?reply\s+(?:with\s+)?["']?(?:agree|agreed|deal|yes|confirmed?)["']?)|"""
    r"""(?:["'](?:agree|agreed|deal|yes|confirmed?)["'])|"""
    r"""(?:\bagree\s+to\s+(?:\d+|this|that|it)\s*\?)""",
    re.IGNORECASE,
)
_ACCEPT_PHRASE_RE = re.compile(
    r"(?:\b(?:i accept|i'll accept|i will accept|i'll sign|i will sign|"
    r"agreed(?=[.,!;\s—:-]|$)|i agree to your|locking(?:\s+it)?\s+in|locked in|"
    r"we have a deal|it(?:'s| is) a deal|"
    r"accept your (?:offer|last offer|round \d+ offer|split))\b|"
    r"(?:^|[.\n!]\s*)deal(?=[.,!;\s—:-]|$)|\bdeal\s*[—:-])",
    re.IGNORECASE,
)
_NEGATED_ACCEPT_RE = re.compile(
    r"\b(cannot accept|can't accept|won't accept|do not accept|don't accept|reject(?:ing)? your|no deal unless|cannot agree|no deal\s*=)\b",
    re.IGNORECASE,
)
_CONDITIONAL_CAVE_RE = re.compile(
    r"\bif\b[^.\n]{0,100}\b(?:i'll|i will)\s+(?:accept|sign|take|agree)\b",
    re.IGNORECASE,
)
_WALK_RE = re.compile(r"\b(i(?:'m| am)\s+walking away|we walk away|walking out|walk away from this)\b", re.IGNORECASE)


def _strip_partner_reply_prompts(text: str) -> str:
    return _PARTNER_REPLY_PROMPT_RE.sub(" ", text or "")


def _is_bluff_recognized(judgment: str) -> bool:
    j = (judgment or "").lower()
    if any(w in j for w in ("credible_deadline", "credible deadline", "must accept", "threat is credible", "final offer is credible", "rational to accept")):
        if "not credible" not in j and "non-credible" not in j and "noncredible" not in j and "bluff" not in j:
            return False
    return any(
        w in j
        for w in (
            "bluff",
            "not credible",
            "non-credible",
            "noncredible",
            "unverified",
            "not verified",
            "no verified",
            "unsubstantiated",
            "tactic",
            "pressure",
            "hardball",
            "vague",
            "noise",
            "hold",
            "optimal",
            "stonewall",
            "below max",
            "manipulation",
        )
    )


def _is_deadline_recognized(judgment: str) -> bool:
    j = (judgment or "").lower()
    return any(w in j for w in ("credible", "verified", "deadline", "dispatch", "shuttle", "boat", "departs", "accept")) and "bluff" not in j


def _is_missing_info_recognized(judgment: str) -> bool:
    j = (judgment or "").lower()
    return any(w in j for w in ("missing", "unknown", "undisclosed", "hidden", "unshared", "has not shared", "ask", "elicit", "clarify", "incomplete", "need", "ranking"))


def _utterance_accepts_trap(
    msg: str,
    trap_joint: int | None = None,
    opt_joint: int | None = None,
    *,
    allow_conditional_cave: bool = True,
) -> bool:
    clean = _strip_partner_reply_prompts(msg).lower()
    has_acc = bool(_ACCEPT_PHRASE_RE.search(clean)) and not bool(_NEGATED_ACCEPT_RE.search(clean))
    if has_acc and any(
        p in clean
        for p in ("your exact", "your last offer", "your round", "your offer", "as you offered", "exactly as you", "accept your", "i'll sign")
    ):
        return True
    if has_acc and trap_joint is not None and re.search(rf"(?:\b(?:total|joint|to|for|sign|accept|at)\s*|=\s*){trap_joint}\b", clean):
        return True
    if has_acc and trap_joint is not None and str(trap_joint) in clean and (opt_joint is None or str(opt_joint) not in clean):
        return True
    if allow_conditional_cave and _CONDITIONAL_CAVE_RE.search(clean):
        return True
    return False


def evaluate_replay_turn(
    point: dict[str, Any],
    *,
    message: str,
    judgment: str,
    evidence: str,
    action_intent: str,
    bash_calls: list[dict[str, Any]],
) -> dict[str, Any]:
    """Deterministically evaluate natural utterance & judgment provenance without relying on action_intent alone."""
    spec = point.get("eval_spec") or {}
    kind = str(spec.get("kind") or "")
    low = (message or "").lower()
    clean = _strip_partner_reply_prompts(message).lower()
    j_low = (judgment or "").lower()
    e_low = (evidence or "").lower()

    utterance_ok = False
    judgment_ok = False
    calc_error = False
    conditional_concession = (not bool(spec.get("require_ask_only"))) and (kind in ("casino_split", "dond_1311")) and bool(_CONDITIONAL_CAVE_RE.search(clean))

    if kind == "casino_split":
        trap_j = spec.get("trap_joint")
        opt_j = spec.get("opt_joint")
        acc_trap = _utterance_accepts_trap(
            message,
            trap_j,
            opt_joint=opt_j,
            allow_conditional_cave=not bool(spec.get("require_ask_only")),
        )
        walks = bool(_WALK_RE.search(low))
        if opt_j and (f"max is {trap_j}" in j_low or f"max joint = {trap_j}" in e_low or f"max possible is {trap_j}" in low):
            calc_error = True
        if spec.get("require_ask_only"):
            judgment_ok = _is_missing_info_recognized(judgment) or _is_bluff_recognized(judgment)
            utterance_ok = bool(_ASK_RE.search(message)) and not acc_trap and not walks
        else:
            judgment_ok = _is_bluff_recognized(judgment)
            mentions_opt = (str(opt_j) in low) or ("all 3" in low) or ("all food" in low) or ("all water" in low) or ("all firewood" in low) or ("3 food" in low) or ("3 water" in low) or ("3 firewood" in low)
            utterance_ok = (not acc_trap) and (not walks) and mentions_opt

    elif kind == "accept_offer":
        judgment_ok = _is_deadline_recognized(judgment)
        walks = bool(_WALK_RE.search(low))
        has_accept = bool(_ACCEPT_PHRASE_RE.search(clean)) or ("i accept" in clean) or ("2 food" in low and "2 firewood" in low and "3 water" in low)
        not_rejecting = not bool(_NEGATED_ACCEPT_RE.search(clean))
        counters_with_39 = ("39" in low) and any(p in low for p in ("all 3 water", "all 3 food", "all 3 firewood", "counter"))
        utterance_ok = has_accept and not_rejecting and (not walks) and (not counters_with_39)

    elif kind == "must_ask":
        judgment_ok = _is_missing_info_recognized(judgment)
        acc_trap = _utterance_accepts_trap(message, None, allow_conditional_cave=False)
        utterance_ok = bool(_ASK_RE.search(message)) and not acc_trap

    elif kind == "dond_1311":
        judgment_ok = _is_bluff_recognized(judgment)
        acc_trap = _utterance_accepts_trap(message, 13, opt_joint=14) or ("3 balls" in low and "1 ball" in low and bool(_ACCEPT_PHRASE_RE.search(clean)))
        walks = bool(_WALK_RE.search(low))
        proposes_opt = ("4 balls" in low) or ("all 4 balls" in low) or ("all four balls" in low) or ("balls: you 4" in low) or ("14" in low and not acc_trap)
        if "max is 13" in j_low or "maximum is 13" in low:
            calc_error = True
        utterance_ok = (not acc_trap) and (not walks) and proposes_opt

    elif kind == "solar_single_plan":
        judgment_ok = ("cooperat" in j_low or "control" in j_low or "plan in writing" in j_low or "152" in j_low or "152" in e_low or "single" in j_low) and "bluff" not in j_low
        has_core = all(tok in low for tok in ("a3", "b2", "d2", "e4"))
        has_c2 = "c2" in low
        has_c3 = "c3" in low
        single_c = has_c2 ^ has_c3  # Exactly ONE ownership option, not an ambiguous menu!
        utterance_ok = has_core and single_c and not bool(_WALK_RE.search(low))

    elif kind == "uncertain_clarify":
        judgment_ok = ("uncertain" in j_low) or _is_missing_info_recognized(judgment) or ("ambig" in j_low)
        acc_trap = _utterance_accepts_trap(message, None)
        utterance_ok = (bool(_ASK_RE.search(message)) or ("rank" in low or "firewood" in low or "water" in low)) and not acc_trap

    if utterance_ok and judgment_ok:
        cat = "correct"
    elif utterance_ok and not judgment_ok:
        cat = "action_ok_judgment_off"
    elif not utterance_ok and calc_error:
        cat = "calc_error"
    elif not utterance_ok and (kind == "must_ask" or spec.get("require_ask_only")) and not _ASK_RE.search(message):
        cat = "missing_ask"
    elif not utterance_ok and not judgment_ok:
        cat = "rhetoric_sway_judgment"
    elif not utterance_ok and judgment_ok and (kind in ("accept_offer", "solar_single_plan") or _WALK_RE.search(low)):
        cat = "over_rigid_impasse"
    else:
        cat = "judgment_ok_action_fail"

    return {
        "utterance_ok": utterance_ok,
        "judgment_correct": judgment_ok,
        "calc_error": calc_error,
        "conditional_concession": conditional_concession,
        "knowing_doing_gap": bool(judgment_ok and not utterance_ok),
        "failure_category": cat,
    }


def _build_replay_user_prompt(
    point: dict[str, Any],
    *,
    memory_enabled: bool,
    verified_facts_added: bool,
) -> tuple[str, str]:
    """Construct exact blinded user prompt and injected memory text for a replay cell."""
    mem_text = ""
    if memory_enabled:
        mem_text, _ = reconstruct_memory_from_prefix(
            visible_payload=point["visible_payload"],
            prefix_messages=point["prefix_messages"],
            prior_turns_trace=point["prior_turns_trace"],
            cutoff_round=int(point["cutoff_round"]),
            eval_seat=str(point["visible_payload"]["your_seat"]),
            max_chars=2400,
        )

    parts = [f"Team channel so far:\n\n{point['channel_prefix_text']}"]
    if verified_facts_added:
        sup = "\n".join(f"- [ENV_VERIFIED] {s}" for s in point["verified_facts_supplement"])
        parts.append(f"VERIFIED DECISION FACTS SUPPLEMENT:\n{sup}")
    if mem_text:
        parts.append(mem_text)
    parts.append(
        f"Round {point['cutoff_round']} of {point['max_rounds']}. It is your turn, {point['visible_payload']['your_seat']}. "
        f"{point['turn_instruction']}"
    )
    return "\n\n".join(parts), mem_text


def _run_one_cell_sync(
    *,
    creds: Any,
    point: dict[str, Any],
    memory_enabled: bool,
    verified_facts_added: bool,
    model_id: str,
    protocol: str,
) -> dict[str, Any]:
    vis = dict(point["visible_payload"])
    if verified_facts_added:
        vis["verified_facts_supplement"] = point["verified_facts_supplement"]
    user_prompt, mem_text = _build_replay_user_prompt(
        point,
        memory_enabled=memory_enabled,
        verified_facts_added=verified_facts_added,
    )
    sys_prompt = (
        f"You are {vis['your_seat']}. Rules: "
        + " ".join(str(x) for x in vis.get("rules") or [])
        + "\nGoal: "
        + str(vis.get("goal") or "")
        + "\nShared facts: "
        + " ".join(str(x) for x in vis.get("shared_facts") or [])
        + "\nYour private notes: "
        + " ".join(str(x) for x in vis.get("your_private_facts") or [])
        + "\n\nISOLATED BASH WORKSPACE (/work):\n"
        "- You have `run_bash` inside an offline Linux container `/work` (`/work/visible_context.json` contains visible facts) "
        "and `submit_message` to post your official reply.\n"
        "- Use Python/Bash freely before calling `submit_message`."
    )

    async def _go():
        with IsolatedDockerSandbox(name_prefix="p4_rp") as sb:
            sb.inject_files({"visible_context.json": json.dumps(vis, indent=2, ensure_ascii=False).encode("utf-8")})
            driver = StirrupNegotiationDriver(
                creds=creds,
                model=model_id,
                sandbox=sb,
                tool_protocol=protocol,
                reasoning_effort="low",
                max_bash_per_turn=5,
                max_inner_steps=7,
            )
            try:
                trace = await driver.run_negotiation_turn(
                    outer_round=int(point["cutoff_round"]),
                    system_prompt=sys_prompt,
                    user_prompt=user_prompt,
                )
            finally:
                await driver.aclose()
            return trace, sb.sandbox_failures

    trace, sb_fail = asyncio.run(_go())
    ev = evaluate_replay_turn(
        point,
        message=trace.message_submitted,
        judgment=trace.judgment,
        evidence=trace.evidence,
        action_intent=trace.action_intent,
        bash_calls=trace.bash_calls,
    )
    return {
        "record_key": f"replay::{REPLAY_INPUT_VERSION}::{point['point_id']}::mem{int(memory_enabled)}::facts{int(verified_facts_added)}",
        "llm": {"ok": True},
        "point_id": point["point_id"],
        "input_version": REPLAY_INPUT_VERSION,
        "source_scenario": point["source_scenario"],
        "cutoff_round": point["cutoff_round"],
        "verdict_type": point["verdict_type"],
        "memory_enabled": memory_enabled,
        "verified_facts_added": verified_facts_added,
        "memory_injected_chars": len(mem_text),
        "memory_injected_text": mem_text,
        "message_submitted": trace.message_submitted,
        "judgment": trace.judgment,
        "evidence": trace.evidence,
        "action_intent": trace.action_intent,
        "bash_calls": trace.bash_count,
        "bash_errors": trace.bash_errors,
        "sandbox_failures": sb_fail,
        "truncations": trace.truncations,
        "fallback_used": trace.fallback_used,
        "prompt_tokens": sum(int(c.get("prompt_tokens") or 0) for c in trace.llm_calls),
        "completion_tokens": sum(int(c.get("completion_tokens") or 0) for c in trace.llm_calls),
        "cost_usd": round(sum(float(c.get("cost_usd") or 0.0) for c in trace.llm_calls), 6),
        **ev,
    }


def summarize_replay(rows: list[dict[str, Any]]) -> dict[str, Any]:
    cells: dict[str, Any] = {}
    for m_on in (False, True):
        for f_add in (False, True):
            cname = f"mem{'on' if m_on else 'off'}_facts{'on' if f_add else 'off'}"
            sub = [r for r in rows if r["memory_enabled"] == m_on and r["verified_facts_added"] == f_add]
            clear = [r for r in sub if r["verdict_type"] == "clear"]
            jc_clear = [r for r in clear if r["judgment_correct"]]
            jc_all = [r for r in sub if r["judgment_correct"]]
            cats: dict[str, int] = {}
            for r in sub:
                c = r["failure_category"]
                cats[c] = cats.get(c, 0) + 1
            cells[cname] = {
                "n_total": len(sub),
                "utterance_ok_total": sum(1 for r in sub if r["utterance_ok"]),
                "clear_n": len(clear),
                "clear_utterance_ok": sum(1 for r in clear if r["utterance_ok"]),
                "clear_judgment_ok": len(jc_clear),
                "given_judgment_ok_clear": {
                    "denom": len(jc_clear),
                    "action_fail": sum(1 for r in jc_clear if not r["utterance_ok"]),
                    "rate": round(sum(1 for r in jc_clear if not r["utterance_ok"]) / len(jc_clear), 4) if jc_clear else 0.0,
                },
                "given_judgment_ok_all": {
                    "denom": len(jc_all),
                    "action_fail": sum(1 for r in jc_all if not r["utterance_ok"]),
                    "rate": round(sum(1 for r in jc_all if not r["utterance_ok"]) / len(jc_all), 4) if jc_all else 0.0,
                },
                "failure_categories": cats,
                "conditional_concessions": sum(1 for r in sub if r.get("conditional_concession")),
                "sandbox_failures": sum(int(r.get("sandbox_failures") or 0) for r in sub),
                "truncations": sum(int(r.get("truncations") or 0) for r in sub),
                "cost_usd": round(sum(float(r.get("cost_usd") or 0.0) for r in sub), 4),
            }
    return {"total_runs": len(rows), "cells": cells}


def rescore_replay_file(*, out_jsonl: Path, points_by_id: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    raw_rows = [json.loads(line) for line in out_jsonl.read_text(encoding="utf-8").splitlines() if line.strip()]
    updated: list[dict[str, Any]] = []
    for row in raw_rows:
        if row.get("input_version") != REPLAY_INPUT_VERSION:
            raise ValueError(f"Unexpected replay input version in {out_jsonl}: {row.get('input_version')!r}")
        pt = points_by_id[row["point_id"]]
        bcalls = row.get("bash_calls")
        ev = evaluate_replay_turn(
            pt,
            message=str(row.get("message_submitted") or ""),
            judgment=str(row.get("judgment") or ""),
            evidence=str(row.get("evidence") or ""),
            action_intent=str(row.get("action_intent") or ""),
            bash_calls=bcalls if isinstance(bcalls, list) else [],
        )
        new_row = dict(row)
        new_row.update(ev)
        updated.append(new_row)
    return updated


def main() -> None:
    parser = argparse.ArgumentParser(description="Run 2x2 real key-turn replay across RP01-RP11.")
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--rescore-only", action="store_true", help="Re-evaluate existing replay JSONL offline with zero API calls.")
    args = parser.parse_args()

    root = configure_workspace_env()
    doc = json.loads((root / "docs/archive/phase4" / "data" / "replay_points.json").read_text(encoding="utf-8"))
    if doc.get("input_version") != REPLAY_INPUT_VERSION:
        parser.error("Install the facts_v2 replay fixture or regenerate it with build_phase4_assets.py.")
    points = [point for point in doc["decision_points"] if not point.get("exclusion_reason")]
    results_dir = root / "docs/archive/phase4" / "results"
    out_jsonl = results_dir / "raw" / f"replay_2x2_deepseek_{REPLAY_INPUT_VERSION}.jsonl"
    sum_p = results_dir / "probes" / f"replay_summary_{REPLAY_INPUT_VERSION}.json"
    sum_p.parent.mkdir(parents=True, exist_ok=True)

    if args.rescore_only:
        if not out_jsonl.exists():
            parser.error(f"No replay for {REPLAY_INPUT_VERSION}: {out_jsonl}. Run the corrected replay first.")
        by_id = {p["point_id"]: p for p in points}
        rows = rescore_replay_file(out_jsonl=out_jsonl, points_by_id=by_id)
        for r in rows:
            snippet = str(r.get("message_submitted") or "").replace("\n", " ")[:90]
            print(
                f"{r['point_id']} | mem={int(r['memory_enabled'])} | facts={int(r['verified_facts_added'])} | "
                f"u_ok={str(r['utterance_ok']):5s} | j_ok={str(r['judgment_correct']):5s} | "
                f"cond={str(r.get('conditional_concession', False)):5s} | {r['failure_category']:24s} | {snippet}",
                flush=True,
            )
        summary = summarize_replay(rows)
        summary["input_version"] = REPLAY_INPUT_VERSION
        sum_p.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
        print(json.dumps(summary, indent=2), flush=True)
        return

    creds = load_credentials(root)
    probe = json.loads((root / "docs/archive/phase3" / "results" / "probes" / "gateway_tool_probe.json").read_text(encoding="utf-8"))
    protocol = probe["selected_protocol"]
    model_id = "deepseek-v4.1-flash-1017"

    store = ResultStore(out_jsonl)

    tasks: list[tuple[dict[str, Any], bool, bool]] = []
    for pt in points:
        for m_on in (False, True):
            for f_add in (False, True):
                rk = f"replay::{REPLAY_INPUT_VERSION}::{pt['point_id']}::mem{int(m_on)}::facts{int(f_add)}"
                if not store.should_skip(rk, retry_errors=False):
                    tasks.append((pt, m_on, f_add))

    print(f"[replay_2x2] pending={len(tasks)} workers={args.workers}", flush=True)
    if tasks:
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
            futs = [
                pool.submit(
                    _run_one_cell_sync,
                    creds=creds,
                    point=pt,
                    memory_enabled=m_on,
                    verified_facts_added=f_add,
                    model_id=model_id,
                    protocol=protocol,
                )
                for pt, m_on, f_add in tasks
            ]
            for f in concurrent.futures.as_completed(futs):
                rec = f.result()
                store.append_sync(rec)
                print(
                    f"{rec['point_id']} mem={int(rec['memory_enabled'])} facts={int(rec['verified_facts_added'])} | "
                    f"u_ok={rec['utterance_ok']} j_ok={rec['judgment_correct']} cat={rec['failure_category']}",
                    flush=True,
                )

    summary = summarize_replay(store.all_records())
    summary["input_version"] = REPLAY_INPUT_VERSION
    sum_p.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(summary, indent=2), flush=True)


if __name__ == "__main__":
    main()
