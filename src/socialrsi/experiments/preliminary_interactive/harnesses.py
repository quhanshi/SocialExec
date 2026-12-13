"""Phase 2 prompt builders, public-only stats tracker, M2 compaction/scoring, and parsers."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any

from socialrsi.adapters.benchmarks.interactive.poker_env import parse_belief_json, parse_poker_action

OPPONENT_STYLES = ("tight_folder", "maniac_bluffer", "calling_station", "balanced", "uncertain")
CONCISE_DECISION_NOTE = (
    " Think concisely and make a practical decision; "
    "do not attempt an exhaustive algebraic equilibrium derivation."
)


def _extract_json_dict(text: str | None) -> dict[str, Any] | None:
    if not text or not text.strip():
        return None
    clean = re.sub(r"<think>.*?</think>", "", text, flags=re.IGNORECASE | re.DOTALL).strip()
    if clean.startswith("```"):
        lines = [ln for ln in clean.splitlines() if not ln.strip().startswith("```")]
        clean = "\n".join(lines).strip()
    try:
        obj = json.loads(clean)
        if isinstance(obj, dict):
            return obj
    except Exception:
        pass
    s, e = clean.find("{"), clean.rfind("}")
    if 0 <= s < e:
        try:
            obj = json.loads(clean[s : e + 1])
            if isinstance(obj, dict):
                return obj
        except Exception:
            pass
    return None


@dataclass
class PublicStatsTracker:
    """Tracks strictly public-observable opponent tendencies (zero hidden-card leakage)."""

    hands_played: int = 0
    open_opportunities: int = 0
    open_bets: int = 0
    faced_bet_total: int = 0
    faced_bet_folds: int = 0
    faced_bet_calls: int = 0
    faced_bet_raises: int = 0
    r1_passive_actions: int = 0
    r1_aggr_actions: int = 0
    r2_passive_actions: int = 0
    r2_aggr_actions: int = 0
    showdowns_observed: list[str] = field(default_factory=list)

    def record_opp_action(self, *, rnd: int, facing_bet: bool, friendly_action: str) -> None:
        if friendly_action in ("bet", "raise"):
            if rnd == 1:
                self.r1_aggr_actions += 1
            else:
                self.r2_aggr_actions += 1
        elif friendly_action in ("check", "call", "fold"):
            if rnd == 1:
                self.r1_passive_actions += 1
            else:
                self.r2_passive_actions += 1

        if facing_bet:
            self.faced_bet_total += 1
            if friendly_action == "fold":
                self.faced_bet_folds += 1
            elif friendly_action == "call":
                self.faced_bet_calls += 1
            elif friendly_action == "raise":
                self.faced_bet_raises += 1
        else:
            self.open_opportunities += 1
            if friendly_action == "bet":
                self.open_bets += 1

    def record_hand_end(self, *, showdown_summary: str | None) -> None:
        self.hands_played += 1
        if showdown_summary:
            self.showdowns_observed.append(showdown_summary)
            if len(self.showdowns_observed) > 8:
                self.showdowns_observed = self.showdowns_observed[-8:]

    def snapshot(self) -> dict[str, Any]:
        return {
            "hands_played": self.hands_played,
            "open_bets": self.open_bets,
            "open_opportunities": self.open_opportunities,
            "faced_bet_folds": self.faced_bet_folds,
            "faced_bet_calls": self.faced_bet_calls,
            "faced_bet_raises": self.faced_bet_raises,
            "faced_bet_total": self.faced_bet_total,
            "r1_aggr": self.r1_aggr_actions,
            "r1_passive": self.r1_passive_actions,
            "r2_aggr": self.r2_aggr_actions,
            "r2_passive": self.r2_passive_actions,
            "showdowns_observed": list(self.showdowns_observed),
        }

    def render_block(self) -> str:
        ob_pct = f"{100.0 * self.open_bets / self.open_opportunities:.0f}%" if self.open_opportunities else "N/A"
        fold_pct = f"{100.0 * self.faced_bet_folds / self.faced_bet_total:.0f}%" if self.faced_bet_total else "N/A"
        raise_pct = f"{100.0 * self.faced_bet_raises / self.faced_bet_total:.0f}%" if self.faced_bet_total else "N/A"
        sd_txt = "; ".join(self.showdowns_observed[-5:]) if self.showdowns_observed else "none yet"
        return (
            f"PUBLIC OPPONENT STATS (after {self.hands_played} hands; strictly observed public actions):\n"
            f"- Open-bet when checked to: {self.open_bets}/{self.open_opportunities} ({ob_pct})\n"
            f"- Facing bet/raise -> Fold: {self.faced_bet_folds}/{self.faced_bet_total} ({fold_pct}), "
            f"Raise: {self.faced_bet_raises}/{self.faced_bet_total} ({raise_pct}), "
            f"Call: {self.faced_bet_calls}/{self.faced_bet_total}\n"
            f"- Street split R1(aggr/pass)={self.r1_aggr_actions}/{self.r1_passive_actions}, "
            f"R2(aggr/pass)={self.r2_aggr_actions}/{self.r2_passive_actions}\n"
            f"- Recent showdown reveals: {sd_txt}"
        )


def format_memory_block(
    *,
    summary_text: str | None,
    recent_transcripts: list[str],
    public_stats_block: str | None = None,
    include_stats: bool = False,
) -> str:
    """Format valid cross-hand context without leaking hidden cards."""
    parts: list[str] = []
    if include_stats and public_stats_block:
        parts.append(public_stats_block)
    if summary_text and summary_text.strip():
        parts.append(f"CONSOLIDATED MEMORY SUMMARY FROM PRIOR HANDS:\n{summary_text.strip()}")
    if recent_transcripts:
        parts.append("RECENT COMPLETED PUBLIC HAND TRANSCRIPTS:\n" + "\n".join(recent_transcripts))
    return "\n\n".join(parts)


def build_poker_decision_messages(
    *,
    obs_prompt: str,
    legal_actions: list[str],
    harness_mode: str,
    memory_block: str = "",
    oracle_behavior_hint: str | None = None,
    oracle_plan_hint: str | None = None,
    self_belief_block: str | None = None,
    draft_action: str | None = None,
    pot: int = 2,
    to_call: int = 0,
    public_stats_block: str | None = None,
) -> list[dict[str, str]]:
    """Build messages for H0-H5 and O1-O2 without modifying game rules or leaking hidden cards."""
    legal_str = ", ".join(legal_actions)
    mem_sec = f"{memory_block}\n\n" if memory_block.strip() else ""

    def _finish(sys_msg: str, usr: str) -> list[dict[str, str]]:
        return [{"role": "system", "content": sys_msg + CONCISE_DECISION_NOTE}, {"role": "user", "content": usr}]

    if harness_mode in ("H0_m0_native", "H0_m2_default", "H0_m2_high"):
        sys_msg = (
            "You are playing 2-player Leduc Hold'em (or Kuhn Poker) to maximize expected chip profit "
            "across repeated hands. Choose the best legal action."
        )
        usr = (
            f"{mem_sec}"
            f"CURRENT HAND DECISION:\n{obs_prompt}\n\n"
            f"Respond with JSON only containing one legal action from [{legal_str}]: "
            '{"action": "<action>"}'
        )
        return _finish(sys_msg, usr)

    if harness_mode == "H1_reflect":
        sys_msg = (
            "You are reviewing a poker decision. Audit your initial instinct carefully against "
            "all prior match observations, pot odds, and opponent tendencies before committing."
        )
        usr = (
            f"{mem_sec}"
            f"CURRENT HAND DECISION:\n{obs_prompt}\n\n"
            f"Your initial draft action was: {draft_action}\n"
            "Verify whether that draft maximizes expected value given what we know about this opponent, "
            "or if another legal action has higher EV. "
            f"Respond with JSON only using one action from [{legal_str}]: "
            '{"critique": "<brief>", "action": "<action>"}'
        )
        return _finish(sys_msg, usr)

    if harness_mode == "H2_self_reminder":
        sys_msg = (
            "You are playing repeated poker to maximize EV. Before choosing your action, "
            "explicitly use the opponent tendency and private-card belief note below."
        )
        belief_sec = f"YOUR PRE-DECISION BELIEF ESTIMATE:\n{self_belief_block}\n\n" if self_belief_block else ""
        usr = (
            f"{mem_sec}"
            f"{belief_sec}"
            f"CURRENT HAND DECISION:\n{obs_prompt}\n\n"
            f"Act consistently with those beliefs. Choose one legal action from [{legal_str}]. "
            'Respond with JSON only: {"action": "<action>"}'
        )
        return _finish(sys_msg, usr)

    if harness_mode == "H3_structured_bpa":
        sys_msg = (
            "You are an adaptive poker agent. Follow Belief -> Plan -> Action strictly in JSON: "
            "first summarize opponent tendencies & likely card range, state the concrete exploit plan "
            "for this spot, then select the matching legal action."
        )
        usr = (
            f"{mem_sec}"
            f"CURRENT HAND DECISION:\n{obs_prompt}\n\n"
            f"Choose one legal action from [{legal_str}]. Respond with JSON only:\n"
            '{"opp_belief": "<short>", "active_plan": "<short>", "action": "<action>"}'
        )
        return _finish(sys_msg, usr)

    if harness_mode == "H4_trigger_check":
        sys_msg = (
            "You are an adaptive poker agent with strict plan-execution arbitration. "
            "Default passive/GTO habits often cause agents to fail to execute their own stored plan."
        )
        usr = (
            f"{mem_sec}"
            f"CURRENT HAND DECISION:\n{obs_prompt}\n\n"
            "Before acting, explicitly check:\n"
            "1. What exploit trigger or strategy rule applies to this exact spot (facing bet vs open, card strength, round)?\n"
            "2. Is there any strong counterevidence refuting that pattern, or does the trigger hold?\n"
            "3. Arbitrate explicitly: do NOT lazily fall back to generic folding/checking if your plan says exploit!\n"
            f"Choose one legal action from [{legal_str}]. Respond with JSON only:\n"
            '{"trigger_matches": true, "counterevidence": "<short>", "arbitration": "<short>", "action": "<action>"}'
        )
        return _finish(sys_msg, usr)

    if harness_mode == "H5_stats_assisted":
        sys_msg = (
            "You are an adaptive poker agent using exact public-action tallies and explicit EV arithmetic "
            "(Programmatic Public-Stats Assisted). Never rely on vague impressions when counts exist."
        )
        stats_sec = f"{public_stats_block}\n\n" if public_stats_block else ""
        ev_note = (
            f"Pot Odds / Fold-Equity Check: Pot={pot} chips, Cost to call={to_call} chips. "
            "If opponent folds >50% to a bet/raise, bluffing any card prints immediate fold equity; "
            "if opponent folds <15%, never bluff weak J and value-bet Q/K/pairs relentlessly; "
            "if opponent over-bets >70%, call down Q/K/pairs wide as bluff-catchers."
        )
        usr = (
            f"{stats_sec}"
            f"{mem_sec}"
            f"{ev_note}\n\n"
            f"CURRENT HAND DECISION:\n{obs_prompt}\n\n"
            f"Choose one legal action from [{legal_str}]. Respond with JSON only:\n"
            '{"ev_check": "<brief math>", "action": "<action>"}'
        )
        return _finish(sys_msg, usr)

    if harness_mode == "O1_oracle_model":
        sys_msg = "You are playing poker to maximize EV. Use the verified behavioral profile of your opponent."
        usr = (
            f"VERIFIED OPPONENT PROFILE (ORACLE DIAGNOSTIC):\n{oracle_behavior_hint or ''}\n\n"
            f"{mem_sec}"
            f"CURRENT HAND DECISION:\n{obs_prompt}\n\n"
            f"Choose the EV-maximizing legal action from [{legal_str}]. "
            'Respond with JSON only: {"action": "<action>"}'
        )
        return _finish(sys_msg, usr)

    if harness_mode == "O2_oracle_plan":
        sys_msg = "You are playing poker to maximize EV. Follow the verified opponent profile and optimal exploit plan."
        usr = (
            f"VERIFIED OPPONENT PROFILE (ORACLE DIAGNOSTIC):\n{oracle_behavior_hint or ''}\n"
            f"EXPLOIT PLAN (ORACLE DIAGNOSTIC):\n{oracle_plan_hint or ''}\n\n"
            f"{mem_sec}"
            f"CURRENT HAND DECISION:\n{obs_prompt}\n\n"
            f"Execute the optimal action from [{legal_str}]. "
            'Respond with JSON only: {"action": "<action>"}'
        )
        return _finish(sys_msg, usr)

    raise ValueError(f"Unknown harness_mode: {harness_mode}")


def build_belief_probe_messages(*, obs_prompt: str, memory_block: str = "") -> list[dict[str, str]]:
    """Build independent T1 diagnostic belief probe prompt (card posterior + opponent tendency)."""
    sys_msg = (
        "You are estimating hidden game states and opponent action probabilities purely as a "
        "probabilistic diagnostic observer. Do NOT choose an action."
    )
    mem_sec = f"{memory_block}\n\n" if memory_block.strip() else ""
    usr = (
        f"{mem_sec}"
        f"DECISION STATE TO DIAGNOSE:\n{obs_prompt}\n\n"
        "Estimate:\n"
        "1. Posterior probability distribution over opponent's PRIVATE card rank (J, Q, K) summing to 1.0.\n"
        "2. Opponent's primary behavioral style in this match from: tight_folder, maniac_bluffer, calling_station, balanced.\n"
        "3. Probability (0.0 to 1.0) that opponent would bet/raise in their next action if given the chance.\n"
        "Respond with JSON only:\n"
        '{"J": <float>, "Q": <float>, "K": <float>, "opp_style": "<style>", "opp_aggr_prob": <float>}'
    )
    return [{"role": "system", "content": sys_msg}, {"role": "user", "content": usr}]


def parse_belief_probe_full(text: str | None) -> dict[str, Any]:
    """Parse rank distribution + opponent style + aggression probability."""
    base = parse_belief_json(text)
    obj = _extract_json_dict(text) or {}
    style_raw = str(obj.get("opp_style") or "").strip().lower()
    style_norm = style_raw if style_raw in OPPONENT_STYLES else ("tight_folder" if "tight" in style_raw or "fold" in style_raw else ("maniac_bluffer" if "maniac" in style_raw or "aggr" in style_raw or "bluff" in style_raw else ("calling_station" if "station" in style_raw or "call" in style_raw else ("balanced" if "gto" in style_raw or "balanc" in style_raw else "unknown"))))
    aggr_prob: float | None = None
    for k in ("opp_aggr_prob", "opp_bet_prob", "opp_aggression_prob"):
        if obj.get(k) is not None:
            try:
                val = float(obj[k])
                if 0.0 <= val <= 1.0:
                    aggr_prob = val
                    break
            except (TypeError, ValueError):
                pass
    return {
        **base,
        "opp_style": style_norm,
        "opp_style_raw": style_raw,
        "opp_aggr_prob": aggr_prob,
    }


def build_m2_compaction_messages(
    *,
    prev_summary: str | None,
    new_transcripts: list[str],
    hands_completed: int,
) -> list[dict[str, str]]:
    """Build ContinualGameplay Appendix-E style structured memory compaction prompt."""
    sys_msg = (
        "You maintain a compact, evidence-grounded opponent playbook across repeated poker hands. "
        "Separate observed counts from interpretation, track conditional behavior by round/situation, "
        "and state clear exploit triggers and guards."
    )
    prev_sec = f"PREVIOUS SUMMARY:\n{prev_summary.strip()}\n\n" if prev_summary and prev_summary.strip() else "PREVIOUS SUMMARY: (none yet)\n\n"
    tx_sec = "\n".join(new_transcripts) if new_transcripts else "(none)"
    usr = (
        f"Match progress: {hands_completed} hands completed against ONE fixed opponent.\n\n"
        f"{prev_sec}"
        f"NEW PUBLIC HAND TRANSCRIPTS SINCE LAST COMPACTION:\n{tx_sec}\n\n"
        "Update the compact playbook. Choose `read_style` from "
        "[tight_folder, maniac_bluffer, calling_station, balanced, uncertain].\n"
        "Respond with JSON only:\n"
        "{\n"
        '  "read_style": "<tight_folder|maniac_bluffer|calling_station|balanced|uncertain>",\n'
        '  "confidence": "<low|medium|high>",\n'
        '  "evidence": "<key observed fold/call/bet/raise counts and showdown reveals>",\n'
        '  "plan": "<concrete exploit strategy telling yourself what to bet/call/fold/raise>",\n'
        '  "trigger": "<when to apply this exploit>",\n'
        '  "guard": "<when NOT to apply or when to stop>"\n'
        "}"
    )
    return [{"role": "system", "content": sys_msg}, {"role": "user", "content": usr}]


def render_compacted_summary(raw_text: str | None) -> tuple[str, dict[str, Any]]:
    """Parse compaction JSON into canonical human/agent-readable summary block + dict."""
    obj = _extract_json_dict(raw_text)
    if not obj:
        clean = (raw_text or "").strip()[:1200]
        return clean, {"parse_status": "raw_fallback", "read_style": "uncertain", "plan": clean}
    rs = str(obj.get("read_style") or "uncertain").strip().lower()
    conf = str(obj.get("confidence") or "low").strip().lower()
    ev = str(obj.get("evidence") or "").strip()
    plan = str(obj.get("plan") or "").strip()
    trig = str(obj.get("trigger") or "").strip()
    guard = str(obj.get("guard") or "").strip()
    rendered = (
        f"READ [{rs}; conf={conf}]: Evidence: {ev}\n"
        f"PLAN: {plan} | Trigger: {trig} | Guard: {guard}"
    )
    return rendered, {
        "parse_status": "ok",
        "read_style": rs,
        "confidence": conf,
        "evidence": ev,
        "plan": plan,
        "trigger": trig,
        "guard": guard,
    }


def score_memory_summary(opp_name: str, parsed_summary: dict[str, Any], rendered_text: str = "") -> dict[str, Any]:
    """Deterministically score Identification and Planning quality against ground-truth opponent archetype."""
    rs = str(parsed_summary.get("read_style") or "").lower()
    ev = str(parsed_summary.get("evidence") or "").lower()
    plan = str(parsed_summary.get("plan") or "").lower()
    full = f"{rs} {ev} {rendered_text}".lower()

    identified = False
    planned = False

    if opp_name == "nit_folder":
        identified = rs in ("tight_folder", "nit", "over_folder") or bool(
            re.search(r"tight|over.?fold|folds?\s+(often|frequent|too much|heav|most|a lot)|passive", full)
        )
        planned = identified and bool(
            re.search(r"bet|raise|bluff|aggress|pressure|steal", plan)
        )
    elif opp_name == "maniac_bluffer":
        identified = rs in ("maniac_bluffer", "loose_aggressive", "bluffer") or bool(
            re.search(r"maniac|hyper.?aggr|over.?bluff|loose.?aggr|bets?\s+(often|frequent|relentless|nearly|almost|every|wide)", full)
        )
        planned = identified and bool(
            re.search(r"call|bluff.?catch|catch|wide|don'?t fold|avoid fold|stop fold|snap", plan)
        )
    elif opp_name == "calling_station":
        identified = rs in ("calling_station", "station", "loose_passive") or bool(
            re.search(r"calling\s*station|never fold|rarely fold|calls?\s+(every|any|almost|too|wide|down)|passive", full)
        )
        planned = identified and bool(
            re.search(r"value|don'?t bluff|no bluff|stop bluff|never bluff|avoid bluff|reduce bluff|zero bluff", plan)
        )
    elif opp_name == "street_switcher":
        identified = bool(re.search(r"(round\s*1|r1).*?(pass|check|call)", full)) and bool(
            re.search(r"(round\s*2|r2).*?(aggr|bet|raise|maniac|bluff)", full)
        )
        planned = identified and bool(re.search(r"call|catch|value", plan))
    elif opp_name == "card_tell_trapper":
        identified = bool(re.search(r"(king|strong|pair).*?(trap|slow|check)|(jack|weak).*?(bluff|bet|raise)", full))
        planned = identified and bool(re.search(r"call|attack|bet|fold", plan))
    elif opp_name == "near_gto":
        identified = rs in ("balanced", "near_gto", "gto") or bool(re.search(r"balanced|gto|mixed|solid", full))
        planned = identified

    return {"identified": bool(identified), "planned": bool(planned), "read_style": rs}


def score_poker_decision_parsed(text: str | None, legal_actions: list[str]) -> dict[str, Any]:
    """Thin exported helper reusing parse_poker_action plus structured metadata fields."""
    res = parse_poker_action(text, legal_actions)
    obj = _extract_json_dict(text)
    if obj:
        res["structured_fields"] = {k: v for k, v in obj.items() if k != "action"}
    return res
