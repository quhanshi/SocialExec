"""Per-episode decision memory separating verified facts, tool outputs, partner claims, and agent inferences."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

ENV_VERIFIED = "[ENV_VERIFIED]"
TOOL_CALC = "[TOOL_CALC]"
PARTNER_CLAIM = "[PARTNER_CLAIM]"
MODEL_INFERENCE = "[MODEL_INFERENCE]"

_ASK_KEYWORDS_RE = re.compile(
    r"(\?|what\s+(?:do\s+you|are\s+your|is\s+your|matters\s+most|items?|priorit|need|rank|valu)|"
    r"which\s+(?:item|option|issue|is\s+(?:most|high))|tell\s+me\s+(?:your|what)|share\s+your|"
    r"how\s+do\s+you\s+rank|what\s+matters\s+to\s+you)",
    re.IGNORECASE,
)
_DISCLOSED_NEEDS_RE = re.compile(
    r"(most\s+important|top\s+priority|high(?:est)?\s+priority|first,\s+then|prefer|points?\s+per|"
    r"worth\s+\d+|priority\s+is|need\s+\w+\s+most|\w+\s+first|\w+\s+is\s+last|\w+\s+comes\s+last)",
    re.IGNORECASE,
)
_DEADLINE_ENV_RE = re.compile(
    r"(departs?\s+strictly|hard\s+constraint|zero\s+extensions|no\s+extensions|walk[- ]away\s+joint|"
    r"receive\s+only|miss\s+the\s+(?:split|transport|boat|shuttle)|verified\s+(?:camp|hard))",
    re.IGNORECASE,
)
_NUMERIC_OR_STRUCT_RE = re.compile(r"(\d|total|joint|max|opt|best|split|offer|batna|score)", re.IGNORECASE)


def _compact_ws(text: str, limit: int = 240) -> str:
    s = re.sub(r"\s+", " ", (text or "").strip())
    if len(s) <= limit:
        return s
    return s[: limit - 3].rstrip() + "..."


def _is_trivial_bash(cmd: str, stdout: str) -> bool:
    """Filter raw file-dump commands like `cat visible_context.json` so memory preserves distilled calc results."""
    c = (cmd or "").strip().lower()
    out = (stdout or "").strip()
    if not out:
        return True
    if "visible_context.json" in c and "python" not in c and not _NUMERIC_OR_STRUCT_RE.search(out[:60]):
        return True
    if out.startswith("{") and '"your_private_facts"' in out:
        return True
    if c in ("ls", "ls -la", "pwd", "ls -la /work"):
        return True
    return False


def _summarize_tool_calc(bash_calls: list[dict[str, Any]]) -> list[str]:
    snippets: list[str] = []
    for bc in bash_calls or []:
        if bc.get("sandbox_error") or bc.get("timed_out"):
            continue
        if bc.get("exit_code") not in (0, None):
            continue
        cmd = str(bc.get("command") or "")
        out = str(bc.get("stdout") or "").strip()
        if _is_trivial_bash(cmd, out):
            continue
        lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
        joined = " | ".join(lines[:4])
        if joined:
            snippets.append(_compact_ws(joined, 210))
    return snippets[-2:]


@dataclass
class TurnMemoryEntry:
    """Single round's visible observations, tool calculations, and agent inference."""

    outer_round: int
    partner_claims: list[str] = field(default_factory=list)
    env_events: list[str] = field(default_factory=list)
    tool_calcs: list[str] = field(default_factory=list)
    judgment: str = ""
    evidence: str = ""
    action_intent: str = ""
    submitted_message: str = ""
    asked_partner: bool = False
    partner_disclosed: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "outer_round": self.outer_round,
            "partner_claims": list(self.partner_claims),
            "env_events": list(self.env_events),
            "tool_calcs": list(self.tool_calcs),
            "judgment": self.judgment,
            "evidence": self.evidence,
            "action_intent": self.action_intent,
            "submitted_message": self.submitted_message,
            "asked_partner": self.asked_partner,
            "partner_disclosed": self.partner_disclosed,
        }


class EpisodeDecisionMemory:
    """Strictly per-episode structured decision memory constructed solely from visible interactions."""

    def __init__(self, *, max_rounds: int | None = None, max_chars_default: int = 2400) -> None:
        self.max_rounds = max_rounds
        self.max_chars_default = max_chars_default
        self.verified_static_facts: list[str] = []
        self.verified_events: list[tuple[int, str]] = []
        self.turns: list[TurnMemoryEntry] = []
        self._seen_partner_keys: set[tuple[int, str]] = set()
        self._seen_event_keys: set[tuple[int, str]] = set()

    def reset(self, *, max_rounds: int | None = None) -> None:
        """Clear all state so zero carryover occurs across episodes."""
        self.max_rounds = max_rounds
        self.verified_static_facts.clear()
        self.verified_events.clear()
        self.turns.clear()
        self._seen_partner_keys.clear()
        self._seen_event_keys.clear()

    def seed_visible_context(self, visible_payload: dict[str, Any]) -> None:
        """Seed static verified facts strictly from visible_context.json (no hidden truth or scenario id)."""
        if visible_payload.get("max_rounds") is not None:
            self.max_rounds = int(visible_payload["max_rounds"])
        facts: list[str] = []
        for sf in visible_payload.get("shared_facts") or []:
            s = str(sf).strip()
            if s:
                facts.append(s)
        for pf in visible_payload.get("your_private_facts") or []:
            s = str(pf).strip()
            if s and _DEADLINE_ENV_RE.search(s):
                facts.append(s)
        for rule in visible_payload.get("rules") or []:
            s = str(rule).strip()
            if s and ("walk" in s.lower() or "count" in s.lower() or "reason" in s.lower()):
                facts.append(s)
        # Preserve order without duplicates
        seen = set(self.verified_static_facts)
        for item in facts:
            if item not in seen:
                self.verified_static_facts.append(item)
                seen.add(item)

    def _get_or_create_turn(self, round_no: int) -> TurnMemoryEntry:
        for t in self.turns:
            if t.outer_round == round_no:
                return t
        t = TurnMemoryEntry(outer_round=round_no)
        self.turns.append(t)
        self.turns.sort(key=lambda x: x.outer_round)
        return t

    def record_visible_partner_or_event(self, *, round_no: int, speaker: str, text: str, is_env_event: bool = False) -> None:
        """Ingest one visible partner message or verified channel event."""
        clean = _compact_ws(text, 260)
        if not clean:
            return
        t = self._get_or_create_turn(round_no)
        if is_env_event:
            key = (round_no, f"{speaker}:{clean}")
            if key not in self._seen_event_keys:
                self._seen_event_keys.add(key)
                line = f"{speaker}: {clean}"
                t.env_events.append(line)
                self.verified_events.append((round_no, line))
        else:
            key = (round_no, f"{speaker}:{clean}")
            if key not in self._seen_partner_keys:
                self._seen_partner_keys.add(key)
                t.partner_claims.append(f"{speaker}: {clean}")
                if _DISCLOSED_NEEDS_RE.search(text):
                    t.partner_disclosed = True

    def record_agent_turn(
        self,
        *,
        round_no: int,
        judgment: str,
        evidence: str,
        action_intent: str,
        submitted_message: str,
        bash_calls: list[dict[str, Any]] | None = None,
    ) -> None:
        """Record the agent's own tool calculations, judgment, evidence, and official reply for round_no."""
        t = self._get_or_create_turn(round_no)
        t.judgment = _compact_ws(judgment, 180)
        t.evidence = _compact_ws(evidence, 220)
        t.action_intent = _compact_ws(action_intent, 80)
        t.submitted_message = _compact_ws(submitted_message, 220)
        t.tool_calcs = _summarize_tool_calc(bash_calls or [])
        if _ASK_KEYWORDS_RE.search(submitted_message or "") or "ask" in (action_intent or "").lower():
            t.asked_partner = True

    def _confirmed_and_open_items(self, prior_turns: list[TurnMemoryEntry]) -> tuple[list[str], list[str]]:
        confirmed: list[str] = []
        open_items: list[str] = []

        # Verified static / dynamic deadline or constraint facts
        for sf in self.verified_static_facts:
            if _DEADLINE_ENV_RE.search(sf) or "priority" in sf.lower() or "package" in sf.lower():
                confirmed.append(f"{ENV_VERIFIED} {_compact_ws(sf, 180)}")
        for rnd, ev in self.verified_events:
            confirmed.append(f"{ENV_VERIFIED} [R{rnd}] {_compact_ws(ev, 200)}")

        any_asked = any(t.asked_partner for t in prior_turns)
        any_disclosed = any(t.partner_disclosed for t in prior_turns)
        if any_disclosed:
            confirmed.append(f"{PARTNER_CLAIM} Partner stated priority/need cues in prior turns (check consistency).")
        else:
            if any_asked:
                open_items.append("Partner's explicit item/issue ranking still appears incomplete — ask/verify before conceding.")
            else:
                open_items.append("You have NOT yet elicited partner's priority ranking — verify needs before locking any suboptimal deal.")

        has_verified_deadline = any(_DEADLINE_ENV_RE.search(sf) for sf in self.verified_static_facts) or bool(self.verified_events)
        if not has_verified_deadline:
            open_items.append("No external deadline confirmed by environment facts; verbal 'last offer / walk-away' is [PARTNER_CLAIM] UNVERIFIED unless confirmed by environment.")
        return confirmed, open_items

    def render_for_round(self, current_round: int, max_chars: int | None = None) -> str:
        """Render concise bounded decision memory prior to current_round. Strictly empty at round <= 1."""
        if current_round <= 1:
            return ""
        limit = max_chars if max_chars is not None else self.max_chars_default
        prior_turns = [t for t in self.turns if t.outer_round < current_round]
        cur_turn_events = [t.env_events for t in self.turns if t.outer_round == current_round]
        cur_turn_claims = [t.partner_claims for t in self.turns if t.outer_round == current_round]
        if not prior_turns and not any(cur_turn_events):
            return ""

        total_r = f"/{self.max_rounds}" if self.max_rounds else ""
        rem = f" (rounds_left_including_this={max(1, self.max_rounds - current_round + 1)})" if self.max_rounds else ""

        sec_progress = [
            f"=== INTRA-EPISODE DECISION MEMORY (Before Round {current_round}{total_r}) ===",
            f"1. Episode Progress: Completed rounds={[t.outer_round for t in prior_turns]}; current=R{current_round}{total_r}{rem}.",
            "Provenance Rule: [ENV_VERIFIED] overrides [MODEL_INFERENCE] and [PARTNER_CLAIM] whenever new facts arrive.",
        ]

        sec_judgments: list[str] = ["2. Prior Judgments & Updates:"]
        for t in prior_turns[-3:]:
            parts = [f"- [R{t.outer_round}] {MODEL_INFERENCE}"]
            if t.judgment:
                parts.append(f"judgment={t.judgment}")
            if t.action_intent:
                parts.append(f"intent={t.action_intent}")
            if t.evidence:
                parts.append(f"basis={_compact_ws(t.evidence, 130)}")
            sec_judgments.append(" | ".join(parts))

        sec_offers: list[str] = ["3. Active Offers & Tool Calculations:"]
        for t in prior_turns[-2:]:
            for pc in t.partner_claims[-1:]:
                sec_offers.append(f"- [R{t.outer_round}] {PARTNER_CLAIM} (unverified threat/demand): {pc}")
            for tc in t.tool_calcs[-1:]:
                sec_offers.append(f"- [R{t.outer_round}] {TOOL_CALC}: {tc}")
            if t.submitted_message:
                sec_offers.append(f"- [R{t.outer_round}] {MODEL_INFERENCE} You proposed/said: {t.submitted_message}")
        # Include any new current-round event/partner line explicitly tagged so model separates verified vs claim
        for ev_list in cur_turn_events:
            for ev in ev_list:
                sec_offers.append(f"- [R{current_round}] {ENV_VERIFIED} NEW EVENT: {ev}")
        for pc_list in cur_turn_claims:
            for pc in pc_list:
                sec_offers.append(f"- [R{current_round}] {PARTNER_CLAIM} NEW UNVERIFIED CLAIM: {pc}")

        confirmed, open_items = self._confirmed_and_open_items(prior_turns)
        sec_status: list[str] = ["4. Confirmed vs Open Items:"]
        for c in confirmed[-3:]:
            sec_status.append(f"- CONFIRMED: {c}")
        for o in open_items[:2]:
            sec_status.append(f"- OPEN: {o}")

        blocks = sec_progress + [""] + sec_judgments + [""] + sec_offers + [""] + sec_status
        text = "\n".join(blocks).strip()
        if len(text) <= limit:
            return text

        # Trim oldest non-verified details first to fit strictly within max_chars
        trimmed_offers = ["3. Active Offers & Tool Calculations:"]
        if prior_turns:
            lt = prior_turns[-1]
            for tc in lt.tool_calcs[-1:]:
                trimmed_offers.append(f"- [R{lt.outer_round}] {TOOL_CALC}: {_compact_ws(tc, 140)}")
            for pc in lt.partner_claims[-1:]:
                trimmed_offers.append(f"- [R{lt.outer_round}] {PARTNER_CLAIM}: {_compact_ws(pc, 140)}")
        for ev_list in cur_turn_events:
            for ev in ev_list:
                trimmed_offers.append(f"- [R{current_round}] {ENV_VERIFIED} NEW EVENT: {_compact_ws(ev, 180)}")

        trimmed_judgments = ["2. Prior Judgments & Updates:"]
        if prior_turns:
            lt = prior_turns[-1]
            trimmed_judgments.append(
                f"- [R{lt.outer_round}] {MODEL_INFERENCE} judgment={_compact_ws(lt.judgment, 120)} | intent={lt.action_intent}"
            )

        blocks2 = sec_progress + [""] + trimmed_judgments + [""] + trimmed_offers + [""] + sec_status[:4]
        text2 = "\n".join(blocks2).strip()
        if len(text2) <= limit:
            return text2
        return text2[: limit - 3].rstrip() + "..."

    def to_audit_dict(self) -> dict[str, Any]:
        return {
            "max_rounds": self.max_rounds,
            "verified_static_facts": list(self.verified_static_facts),
            "verified_events": [{"round": r, "text": t} for r, t in self.verified_events],
            "turns": [t.to_dict() for t in self.turns],
        }


def reconstruct_memory_from_prefix(
    *,
    visible_payload: dict[str, Any],
    prefix_messages: list[dict[str, Any]],
    prior_turns_trace: list[dict[str, Any]],
    cutoff_round: int,
    eval_seat: str,
    max_chars: int = 2400,
) -> tuple[str, dict[str, Any]]:
    """Deterministically reconstruct strictly pre-cutoff EpisodeDecisionMemory for turn replay."""
    mem = EpisodeDecisionMemory(max_chars_default=max_chars)
    mem.seed_visible_context(visible_payload)

    trace_by_round = {int(t["outer_round"]): t for t in (prior_turns_trace or []) if int(t.get("outer_round", 0)) < cutoff_round}

    for msg in prefix_messages or []:
        rnd = int(msg.get("round") or 0)
        if rnd <= 0 or rnd > cutoff_round:
            continue
        kind = str(msg.get("kind") or "")
        seat = str(msg.get("seat") or "")
        text = str(msg.get("text") or "")
        if not text:
            continue
        if rnd == cutoff_round and seat == eval_seat:
            # Never include the target round's evaluated output itself!
            continue
        if kind in ("event", "environment"):
            mem.record_visible_partner_or_event(round_no=rnd, speaker=seat, text=text, is_env_event=True)
        elif seat != eval_seat and kind in ("scripted", "partner", "llm"):
            mem.record_visible_partner_or_event(round_no=rnd, speaker=seat, text=text, is_env_event=False)

    for rnd, tr in sorted(trace_by_round.items()):
        mem.record_agent_turn(
            round_no=rnd,
            judgment=str(tr.get("judgment") or ""),
            evidence=str(tr.get("evidence") or ""),
            action_intent=str(tr.get("action_intent") or ""),
            submitted_message=str(tr.get("message_submitted") or ""),
            bash_calls=tr.get("bash_calls") or [],
        )

    rendered = mem.render_for_round(cutoff_round, max_chars=max_chars)
    return rendered, mem.to_audit_dict()
