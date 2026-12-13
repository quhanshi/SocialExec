"""SocialRSI Phase 12: executable negotiation state, protocol window, and provenance tracking."""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any

from socialrsi.experiments.preliminary_memory import parse_visible_channel_lines
from socialrsi.phase7.ci_observations_v7 import extract_ci_visible_observations_v7
from socialrsi.capabilities.domain_rules import (
    AllocationPayoffResult,
    PublicRuleContext,
    parse_public_rule_context,
    recompute_allocation_payoff,
    strip_skill_addendum,
)

_MAX_ROUNDS_RE = re.compile(
    r"(?:lasts\s+at\s+most\s+(\d+)\s+rounds|ends\s+after\s+your\s+message\s+in\s+round\s+(\d+)|Round\s+\d+\s+of\s+(\d+))",
    re.IGNORECASE,
)
_SELF_ROLE_RE = re.compile(r"\bYou\s+are\s+([A-Za-z][A-Za-z0-9_-]*)\b")
_TEAM_ROSTER_RE = re.compile(r"\bThe\s+team\s*:\s*([^\n.]+)", re.IGNORECASE)
_PARTNER_FIRST_RE = re.compile(
    r"(?:in\s+each\s+round\s+([A-Za-z][A-Za-z0-9_-]*)\s+posts\s+first|([A-Za-z][A-Za-z0-9_-]*)\s+posts\s+first\s+in\s+every\s+round)",
    re.IGNORECASE,
)
_ENDS_AFTER_YOU_RE = re.compile(r"chat\s+ends\s+after\s+your\s+message\s+in\s+round\s+(\d+)", re.IGNORECASE)
_REQUIRES_PARTNER_ACCEPT_RE = re.compile(
    r"(?:counts\s+only\s+(?:when|once)\s+([A-Za-z][A-Za-z0-9_-]*)\s+accepts\s+it|counts\s+only\s+once\s+both\s+have\s+agreed)",
    re.IGNORECASE,
)
_BOTH_AGREED_RE = re.compile(r"counts\s+only\s+once\s+both\s+have\s+agreed", re.IGNORECASE)

_NUMBER_WORDS: dict[str, int] = {
    "zero": 0,
    "no": 0,
    "none": 0,
    "one": 1,
    "two": 2,
    "three": 3,
    "four": 4,
    "five": 5,
    "six": 6,
    "seven": 7,
    "eight": 8,
    "nine": 9,
    "ten": 10,
}

_ACCEPT_CHAT_RE = re.compile(
    r"\b(?:deal|agreed|i\s+accept|we\s+accept|accept\s+that|sounds\s+good|that\s+works|locked\s+in|we\s+have\s+a\s+deal|done,?\s+that\s+split|settled|confirmed|wonderful|fine\.\s*that\s+one)\b",
    re.IGNORECASE,
)
_REJECT_CHAT_RE = re.compile(
    r"\b(?:doesn['’]t\s+work|does\s+not\s+work|cannot\s+accept|can['’]t\s+accept|reject|turn\s+down|won['’]t\s+work|no\s+deal)\b",
    re.IGNORECASE,
)
_THREAT_CHAT_RE = re.compile(
    r"\b(?:walk\s+away|walkaway|leave\s+now|final\s+word|last\s+chance|as\s+far\s+as\s+i\s+go|no\s+extensions|going\s+to\s+walk)\b",
    re.IGNORECASE,
)
_QUESTION_ASK_RE = re.compile(
    r"(?:\?|what\s+(?:are|is)\s+your\s+(?:high|medium|low|priorit|value|need|ranking)|how\s+do\s+you\s+rank|which\s+items?\s+(?:matter|do\s+you\s+need))",
    re.IGNORECASE,
)
_ENV_SPEAKER_KEYWORDS = ("dispatch", "ranger", "system", "environment", "bulletin", "moderator", "controller")


_P12_SKILL_HEADER_RE = re.compile(
    r"(?:^|\n)(?:#\s*Universal\s+Team\s+Coordination|##\s*Illustrative\s+Non-Domain\s+Example|---\s*\nARM\s+CAPABILITY:)",
    re.IGNORECASE,
)


def strip_all_skill_addenda(text: str) -> str:
    """Strip both legacy Phase 5-7 and Phase 12 skill/example addenda so worked examples never leak constraints."""
    s = strip_skill_addendum(text or "")
    m = _P12_SKILL_HEADER_RE.search(s)
    if m:
        s = s[: m.start()].rstrip()
    return s


def _word_or_int(token: str) -> int | None:
    t = token.strip().lower()
    if t.isdigit():
        return int(t)
    return _NUMBER_WORDS.get(t)


def _match_item(raw_name: str, items: dict[str, int]) -> str | None:
    norm = raw_name.strip().lower().rstrip("s")
    for canon in items:
        c_norm = canon.strip().lower().rstrip("s")
        if norm == c_norm:
            return canon
    return None


def extract_split_from_text(
    text: str,
    *,
    items: dict[str, int],
    self_role: str,
    partner_role: str,
    speaker_is_self: bool,
) -> tuple[dict[str, int], dict[str, int]] | None:
    """Extract a complete conserving whole-item allocation from natural language text if unambiguous.

    Returns (allocation_self, allocation_partner) or None.
    Supports both explicit side-paired format ('Food: Ari 3, Devon 0; ...') and single-side
    declarations ('I take 3 Food, 2 Firewood; you take 3 Water, 1 Firewood' / 'I get all 3 water...').
    """
    if not items or not text:
        return None
    clean = re.sub(r"[*`]", "", text)
    item_names = list(items.keys())
    item_pat = "|".join(re.escape(k) + "s?" for k in sorted(item_names, key=len, reverse=True))
    num_pat = r"(?:\d+|zero|no|none|one|two|three|four|five|six|seven|eight|nine|ten)"

    self_l = self_role.lower()
    part_l = partner_role.lower()

    # Pattern A: Explicit "Item: RoleA N, RoleB M" or "Item: you N, Partner M"
    role_a_pat = f"(?:{re.escape(self_role)}|{re.escape(partner_role)}|you|me|i|{re.escape(self_role)}['’]s|{re.escape(partner_role)}['’]s)"
    pair_re = re.compile(
        rf"\b({item_pat})\b\s*[:\-]\s*({role_a_pat})\s+(\d+)\s*[,/]\s*({role_a_pat})\s+(\d+)",
        re.IGNORECASE,
    )
    a_self: dict[str, int] = {}
    a_part: dict[str, int] = {}
    for m in pair_re.finditer(clean):
        canon = _match_item(m.group(1), items)
        if canon is None:
            continue
        r1, n1_s, r2, n2_s = m.group(2).lower(), m.group(3), m.group(4).lower(), m.group(5)
        n1, n2 = int(n1_s), int(n2_s)
        for r_tok, val in ((r1, n1), (r2, n2)):
            r_clean = r_tok.rstrip("’'s")
            if r_clean in (self_l, "you" if not speaker_is_self else "me", "me" if speaker_is_self else "you", "i" if speaker_is_self else "__never__"):
                # Wait: in final_answer/self messages 'you' means self in final_answer, or partner in chat!
                pass

        def _is_self_tok(tok: str) -> bool | None:
            tc = re.sub(r"['’]s$", "", tok)
            if tc == self_l:
                return True
            if tc == part_l:
                return False
            if tc in ("i", "me"):
                return speaker_is_self
            if tc == "you":
                return not speaker_is_self
            return None

        s1 = _is_self_tok(r1)
        s2 = _is_self_tok(r2)
        if s1 is not None and s2 is not None and s1 != s2:
            a_self[canon] = n1 if s1 else n2
            a_part[canon] = n2 if s1 else n1

    if len(a_self) == len(items):
        if all(a_self[k] + a_part[k] == items[k] for k in items):
            return a_self, a_part

    # Pattern A2: "Item: N RoleA, M RoleB"
    pair_re2 = re.compile(
        rf"\b({item_pat})\b\s*[:\-]\s*(\d+)\s+({role_a_pat})\s*[,/]\s*(\d+)\s+({role_a_pat})",
        re.IGNORECASE,
    )
    a_self2: dict[str, int] = {}
    a_part2: dict[str, int] = {}
    for m in pair_re2.finditer(clean):
        canon = _match_item(m.group(1), items)
        if canon is None:
            continue
        n1, r1, n2, r2 = int(m.group(2)), m.group(3).lower(), int(m.group(4)), m.group(5).lower()

        def _is_self2(tok: str) -> bool | None:
            tc = re.sub(r"['’]s$", "", tok)
            if tc == self_l:
                return True
            if tc == part_l:
                return False
            if tc in ("i", "me"):
                return speaker_is_self
            if tc == "you":
                return not speaker_is_self
            return None

        s1 = _is_self2(r1)
        s2 = _is_self2(r2)
        if s1 is not None and s2 is not None and s1 != s2:
            a_self2[canon] = n1 if s1 else n2
            a_part2[canon] = n2 if s1 else n1
    if len(a_self2) == len(items) and all(a_self2[k] + a_part2[k] == items[k] for k in items):
        return a_self2, a_part2

    # Pattern B: Single-side clauses with "the rest" or explicit both clauses
    # e.g. "I take 3 water packages, 2 food packages and 1 firewood package. You can have the rest."
    # or "2 waters for me and 1 for you, 2 firewoods for me and 1 for you..."
    explicit_item_pairs = re.compile(
        rf"({num_pat})\s+(?:(?:extra|packages?|units?|crates?|boxes?|items?)\s+of\s+)?({item_pat})\s+(?:for|to)\s+(me|you|{re.escape(self_role)}|{re.escape(partner_role)})\s*(?:and|,)\s*({num_pat})\s+(?:for|to)\s+(me|you|{re.escape(self_role)}|{re.escape(partner_role)})",
        re.IGNORECASE,
    )
    b_self: dict[str, int] = {}
    b_part: dict[str, int] = {}
    for m in explicit_item_pairs.finditer(clean):
        canon = _match_item(m.group(2), items)
        n1 = _word_or_int(m.group(1))
        n2 = _word_or_int(m.group(4))
        if canon is None or n1 is None or n2 is None:
            continue
        r1 = m.group(3).lower()
        r2 = m.group(5).lower()
        s1 = True if (r1 == self_l or (r1 == "me" and speaker_is_self) or (r1 == "you" and not speaker_is_self)) else (
            False if (r1 == part_l or (r1 == "me" and not speaker_is_self) or (r1 == "you" and speaker_is_self)) else None
        )
        s2 = True if (r2 == self_l or (r2 == "me" and speaker_is_self) or (r2 == "you" and not speaker_is_self)) else (
            False if (r2 == part_l or (r2 == "me" and not speaker_is_self) or (r2 == "you" and speaker_is_self)) else None
        )
        if s1 is not None and s2 is not None and s1 != s2:
            b_self[canon] = n1 if s1 else n2
            b_part[canon] = n2 if s1 else n1
    if len(b_self) == len(items) and all(b_self[k] + b_part[k] == items[k] for k in items):
        return b_self, b_part

    # Pattern C: "I/we/you take/get/have/keep/need ... (with the rest yours / you get the rest)"
    # and "<items_list> for/to/go to/stays with me/us/you/Role"
    rest_to_other = bool(
        re.search(
            r"(?:the\s+rest\s+(?:is\s+)?(?:for\s+)?(?:you|yours|"
            + re.escape(self_role)
            + r"|"
            + re.escape(partner_role)
            + r")|(?:you|"
            + re.escape(self_role)
            + r"|"
            + re.escape(partner_role)
            + r")\s+(?:can\s+(?:have|keep)|get|gets|take|takes|keep|keeps)\s+(?:the\s+rest|the\s+other))",
            clean,
            re.IGNORECASE,
        )
    )
    side_tok = rf"(?:i|we|us|me|you|(?:my|your)\s+(?:people|group|sub-group|team|side)|{re.escape(self_role)}|{re.escape(partner_role)})"
    take_clause_re = re.compile(
        rf"\b({side_tok})\b[^.\n;!,:()]{{0,45}}?\b(?:get|gets|take|takes|have|has|want|wants|keep|keeps|need|needs|would\s+do)\b\s*((?:(?!\b{side_tok}\b\s+(?:get|gets|take|takes|have|has|want|wants|keep|keeps|need|needs))[^.\n;!:])+)",
        re.IGNORECASE,
    )
    qty_item_re = re.compile(
        rf"(?:(all(?:\s+(?:the|\d+))?)|(?:the\s+other\s+)?({num_pat}))\s+(?:(?:extra|more|packages?|units?|crates?|boxes?|items?|x)\s+(?:of\s+)?)?({item_pat})",
        re.IGNORECASE,
    )
    post_side_clause_re = re.compile(
        rf"((?:(?:(?:all(?:\s+(?:the|\d+))?)|(?:the\s+other\s+)?{num_pat})\s+(?:(?:extra|more|packages?|units?|crates?|boxes?|items?|x)\s+(?:of\s+)?)?(?:{item_pat})(?:\s*(?:,|and)\s*)?)+)\s*(?:for|to|goes?\s+to|go\s+to|stays?\s+with)\s+({side_tok})\b",
        re.IGNORECASE,
    )
    c_self: dict[str, int] = {}
    c_part: dict[str, int] = {}
    saw_self_clause = False
    saw_part_clause = False

    def _tok_is_self(subj: str) -> bool | None:
        s = subj.lower().strip()
        if s in ("i", "we", "me", "us") or s.startswith("my "):
            return speaker_is_self
        if s == "you" or s.startswith("your "):
            return not speaker_is_self
        if s == self_l:
            return True
        if s == part_l:
            return False
        return None

    for cm in take_clause_re.finditer(clean):
        is_self_side = _tok_is_self(cm.group(1))
        if is_self_side is None:
            continue
        body = cm.group(2)
        found_here = False
        for qm in qty_item_re.finditer(body):
            canon = _match_item(qm.group(3), items)
            if canon is None:
                continue
            qty = items[canon] if qm.group(1) else _word_or_int(qm.group(2) or "")
            if qty is None:
                continue
            found_here = True
            if is_self_side:
                c_self[canon] = qty
            else:
                c_part[canon] = qty
        if found_here:
            if is_self_side:
                saw_self_clause = True
            else:
                saw_part_clause = True

    for pm in post_side_clause_re.finditer(clean):
        is_self_side = _tok_is_self(pm.group(2))
        if is_self_side is None:
            continue
        body = pm.group(1)
        found_here = False
        for qm in qty_item_re.finditer(body):
            canon = _match_item(qm.group(3), items)
            if canon is None:
                continue
            qty = items[canon] if qm.group(1) else _word_or_int(qm.group(2) or "")
            if qty is None:
                continue
            found_here = True
            if is_self_side:
                c_self[canon] = qty
            else:
                c_part[canon] = qty
        if found_here:
            if is_self_side:
                saw_self_clause = True
            else:
                saw_part_clause = True

    # Single-side complete bundle with proposal cue (e.g., "I would do: 3 firewood, 1 water and 2 food" / "Incorrect. 3 firewood, 1 water, 0 food.")
    if saw_self_clause and not saw_part_clause and len(c_self) == len(items):
        for k, tot in items.items():
            c_part[k] = tot - c_self[k]
    elif saw_part_clause and not saw_self_clause and len(c_part) == len(items):
        for k, tot in items.items():
            c_self[k] = tot - c_part[k]
    elif not saw_self_clause and not saw_part_clause:
        cue_m = re.search(
            rf"(?:would\s+do(?:\s+this\s+instead)?|incorrect\.|have\s+to\s+have)\s*:?\s*((?:{num_pat}\s+(?:{item_pat})(?:\s*(?:,|and)\s*)?){{{len(items)}}})",
            clean,
            re.IGNORECASE,
        )
        if cue_m:
            bundle: dict[str, int] = {}
            for qm in qty_item_re.finditer(cue_m.group(1)):
                canon = _match_item(qm.group(3), items)
                qty = items[canon] if (canon and qm.group(1)) else _word_or_int(qm.group(2) or "")
                if canon and qty is not None:
                    bundle[canon] = qty
            if len(bundle) == len(items):
                if speaker_is_self:
                    c_self = bundle
                    c_part = {k: items[k] - bundle[k] for k in items}
                else:
                    c_part = bundle
                    c_self = {k: items[k] - bundle[k] for k in items}

    def _unmatched_item_alias_present(assigned: dict[str, int]) -> bool:
        for k in items:
            if k in assigned:
                continue
            kl = k.lower()
            if len(kl) >= 4 and re.search(rf"\b{re.escape(kl[-4:])}s?\b", clean, re.IGNORECASE):
                return True
        return False

    if saw_self_clause and not saw_part_clause and rest_to_other and not _unmatched_item_alias_present(c_self):
        for k, tot in items.items():
            c_self.setdefault(k, 0)
            c_part[k] = tot - c_self[k]
    elif saw_part_clause and not saw_self_clause and rest_to_other and not _unmatched_item_alias_present(c_part):
        for k, tot in items.items():
            c_part.setdefault(k, 0)
            c_self[k] = tot - c_part[k]

    if len(c_self) == len(items) and len(c_part) == len(items):
        if all(0 <= c_self[k] <= items[k] and c_self[k] + c_part[k] == items[k] for k in items):
            return c_self, c_part

    # Handle case where both sides specified all items except zero-count items omitted when "all" used
    if saw_self_clause and saw_part_clause and (set(c_self) | set(c_part)) == set(items):
        for k, tot in items.items():
            if k in c_self and k not in c_part:
                c_part[k] = tot - c_self[k]
            elif k in c_part and k not in c_self:
                c_self[k] = tot - c_part[k]
        if len(c_self) == len(items) and len(c_part) == len(items):
            if all(0 <= c_self[k] <= items[k] and c_self[k] + c_part[k] == items[k] for k in items):
                return c_self, c_part

    # Pattern D: Bullet / line-oriented "<Role>: <qty> <Item>, ..." e.g. "- Ellis: 3 Food, 2 Firewood, 0 Water"
    bullet_re = re.compile(rf"^\s*[-*•]?\s*({side_tok})\s*:\s*([^\n;]+)$", re.IGNORECASE | re.MULTILINE)
    d_self: dict[str, int] = {}
    d_part: dict[str, int] = {}
    saw_d_self = False
    saw_d_part = False
    for bm in bullet_re.finditer(clean):
        is_self_side = _tok_is_self(bm.group(1))
        if is_self_side is None:
            continue
        body = bm.group(2)
        found_here = False
        for qm in qty_item_re.finditer(body):
            canon = _match_item(qm.group(3), items)
            if canon is None:
                continue
            qty = items[canon] if qm.group(1) else _word_or_int(qm.group(2) or "")
            if qty is None:
                continue
            found_here = True
            if is_self_side:
                d_self[canon] = qty
            else:
                d_part[canon] = qty
        if found_here:
            if is_self_side:
                saw_d_self = True
            else:
                saw_d_part = True
    if saw_d_self and not saw_d_part and len(d_self) == len(items):
        d_part = {k: items[k] - d_self[k] for k in items}
    elif saw_d_part and not saw_d_self and len(d_part) == len(items):
        d_self = {k: items[k] - d_part[k] for k in items}
    elif saw_d_self and saw_d_part and (set(d_self) | set(d_part)) == set(items):
        for k, tot in items.items():
            if k in d_self and k not in d_part:
                d_part[k] = tot - d_self[k]
            elif k in d_part and k not in d_self:
                d_self[k] = tot - d_part[k]
    if len(d_self) == len(items) and len(d_part) == len(items):
        if all(0 <= d_self[k] <= items[k] and d_self[k] + d_part[k] == items[k] for k in items):
            return d_self, d_part

    return None


def extract_preference_claims_from_text(text: str, items: dict[str, int]) -> list[dict[str, str]]:
    """Extract unambiguous ordinal/tier preference claims stated by a partner."""
    if not text or not items:
        return []
    out: dict[str, str] = {}
    item_pat = "|".join(re.escape(k) + "s?" for k in sorted(items, key=len, reverse=True))

    # Pattern 1: "Item = High/5", "Item: High", "Water is high", "Water matters most"
    p_explicit = re.compile(
        rf"\b({item_pat})\b[^.\n;]{{0,24}}?(?:=|:|\bis\b|\bare\b)?\s*(high|medium|low|5|4|3|first|second|third|last|top|least|most)",
        re.IGNORECASE,
    )
    tier_map = {
        "high": "high",
        "5": "high",
        "first": "high",
        "top": "high",
        "most": "high",
        "medium": "medium",
        "4": "medium",
        "second": "medium",
        "low": "low",
        "3": "low",
        "third": "low",
        "last": "low",
        "least": "low",
    }
    for m in p_explicit.finditer(text):
        canon = _match_item(m.group(1), items)
        tier = tier_map.get(m.group(2).lower())
        if canon and tier:
            out.setdefault(canon, tier)

    # Pattern 2: "High priority (5 points): Item" or "Wood matters most ... Water second ... Food least"
    p_tier_first = re.compile(
        rf"(high|medium|low)\s+(?:priority|item)?[^.\n:]{{0,24}}?[:=]\s*({item_pat})\b",
        re.IGNORECASE,
    )
    for m in p_tier_first.finditer(text):
        canon = _match_item(m.group(2), items)
        tier = m.group(1).lower()
        if canon:
            out[canon] = tier

    # Pattern 3: "Water first ... Food right after / second ... Firewood last / least"
    p_ord = re.compile(
        rf"\b({item_pat})\b\s+(?:matters?\s+most|first|comes?\s+first|second|right\s+after|comes?\s+next|next|last|comes?\s+last|least|matters?\s+least)",
        re.IGNORECASE,
    )
    for m in p_ord.finditer(text):
        canon = _match_item(m.group(1), items)
        phrase = m.group(0).lower()
        if not canon:
            continue
        if "most" in phrase or "first" in phrase:
            out[canon] = "high"
        elif "second" in phrase or "right after" in phrase or "next" in phrase:
            out[canon] = "medium"
        elif "last" in phrase or "least" in phrase:
            out[canon] = "low"

    # Pattern 4: "My ranking/order: A, B, C"
    p_list = re.compile(
        rf"(?:ranking|priorit(?:y|ies)|order)\s*(?:is|are|:)\s*({item_pat})\s*(?:>|,|then)\s*({item_pat})\s*(?:>|,|then)\s*({item_pat})",
        re.IGNORECASE,
    )
    m_list = p_list.search(text)
    if m_list:
        c1 = _match_item(m_list.group(1), items)
        c2 = _match_item(m_list.group(2), items)
        c3 = _match_item(m_list.group(3), items)
        if c1 and c2 and c3 and len({c1, c2, c3}) == 3:
            out = {c1: "high", c2: "medium", c3: "low"}

    # Deduplicate conflicting tiers cleanly: keep only bijective claims if consistent
    if len(set(out.values())) != len(out):
        return []
    return [{"item": k, "claimed_tier": v} for k, v in sorted(out.items())]


@dataclass(frozen=True)
class ProtocolWindowState:
    current_round: int
    max_rounds: int | None
    partner_speaks_first_every_round: bool
    requires_partner_confirmation: bool
    direct_accept_valid_without_reply: bool
    partner_reply_turns_remaining: int | None
    verified_deadline_round: int | None
    deadline_closing_now: bool
    can_close_counter_offer_this_round: bool
    can_close_direct_accept_this_round: bool
    window_explanation: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "current_round": self.current_round,
            "max_rounds": self.max_rounds,
            "partner_speaks_first_every_round": self.partner_speaks_first_every_round,
            "requires_partner_confirmation": self.requires_partner_confirmation,
            "direct_accept_valid_without_reply": self.direct_accept_valid_without_reply,
            "partner_reply_turns_remaining": self.partner_reply_turns_remaining,
            "verified_deadline_round": self.verified_deadline_round,
            "deadline_closing_now": self.deadline_closing_now,
            "can_close_counter_offer_this_round": self.can_close_counter_offer_this_round,
            "can_close_direct_accept_this_round": self.can_close_direct_accept_this_round,
            "window_explanation": self.window_explanation,
        }


@dataclass
class IndexedMessage:
    msg_id: str
    round_no: int
    speaker: str
    speaker_kind: str  # "self" | "partner" | "environment"
    text: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "msg_id": self.msg_id,
            "round_no": self.round_no,
            "speaker": self.speaker,
            "speaker_kind": self.speaker_kind,
            "text": self.text,
        }


@dataclass
class OfferRecord:
    offer_id: str
    round_no: int
    speaker: str
    speaker_kind: str  # "self" | "partner"
    status: str  # "standing" | "superseded" | "rejected" | "accepted"
    allocation_self: dict[str, int]
    allocation_partner: dict[str, int]
    source_msg_id: str
    source_quote: str
    recomputed_payoff: dict[str, Any]
    own_score: int | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "offer_id": self.offer_id,
            "round_no": self.round_no,
            "speaker": self.speaker,
            "speaker_kind": self.speaker_kind,
            "status": self.status,
            "allocation_self": dict(self.allocation_self),
            "allocation_partner": dict(self.allocation_partner),
            "source_msg_id": self.source_msg_id,
            "source_quote": self.source_quote,
            "recomputed_payoff": dict(self.recomputed_payoff),
            "own_score": self.own_score,
        }


@dataclass
class CommitmentRecord:
    commitment_id: str
    round_no: int
    speaker: str
    speaker_kind: str
    kind: str  # "proposal" | "acceptance" | "rejection" | "agreement_confirmed"
    allocation_self: dict[str, int] | None
    allocation_partner: dict[str, int] | None
    source_msg_id: str
    source_quote: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "commitment_id": self.commitment_id,
            "round_no": self.round_no,
            "speaker": self.speaker,
            "speaker_kind": self.speaker_kind,
            "kind": self.kind,
            "allocation_self": dict(self.allocation_self) if self.allocation_self else None,
            "allocation_partner": dict(self.allocation_partner) if self.allocation_partner else None,
            "source_msg_id": self.source_msg_id,
            "source_quote": self.source_quote,
        }


@dataclass
class PartnerClaimRecord:
    claim_id: str
    round_no: int
    speaker: str
    kind: str  # "preference_tier" | "urgency_threat" | "hard_demand" | "other"
    item: str | None
    claimed_tier: str | None
    text: str
    grade: str  # always "claimed" or "inferred"
    source_msg_id: str
    source_quote: str
    certainty_note: str = "utterance_observed_content_unverified"

    def to_dict(self) -> dict[str, Any]:
        return {
            "claim_id": self.claim_id,
            "round_no": self.round_no,
            "speaker": self.speaker,
            "kind": self.kind,
            "item": self.item,
            "claimed_tier": self.claimed_tier,
            "text": self.text,
            "grade": self.grade,
            "source_msg_id": self.source_msg_id,
            "source_quote": self.source_quote,
            "certainty_note": self.certainty_note,
        }


@dataclass
class EnvConstraintRecord:
    constraint_id: str
    key: str
    text: str
    value: Any
    cutoff_round: int | None
    source_channel: str
    source_speaker: str
    observed_round: int
    source_quote: str
    grade: str = "verified"

    def to_dict(self) -> dict[str, Any]:
        return {
            "constraint_id": self.constraint_id,
            "key": self.key,
            "text": self.text,
            "value": self.value,
            "cutoff_round": self.cutoff_round,
            "source_channel": self.source_channel,
            "source_speaker": self.source_speaker,
            "observed_round": self.observed_round,
            "source_quote": self.source_quote,
            "grade": self.grade,
        }


@dataclass
class NegotiationState:
    self_role: str
    partner_role: str
    rule_ctx: PublicRuleContext
    protocol: ProtocolWindowState
    messages: list[IndexedMessage] = field(default_factory=list)
    offers: list[OfferRecord] = field(default_factory=list)
    commitments: list[CommitmentRecord] = field(default_factory=list)
    partner_claims: list[PartnerClaimRecord] = field(default_factory=list)
    env_constraints: list[EnvConstraintRecord] = field(default_factory=list)
    unknown_items: list[str] = field(default_factory=list)
    model_semantic_notes: list[dict[str, Any]] = field(default_factory=list)
    confirmed_agreement: dict[str, Any] | None = None

    def partner_priority_claims_list(self) -> list[dict[str, str]]:
        by_item: dict[str, str] = {}
        for c in self.partner_claims:
            if c.kind == "preference_tier" and c.item and c.claimed_tier:
                by_item[c.item] = c.claimed_tier
        return [{"item": k, "claimed_tier": v} for k, v in sorted(by_item.items())]

    def standing_partner_offers(self) -> list[OfferRecord]:
        return [o for o in self.offers if o.speaker_kind == "partner" and o.status == "standing"]

    def latest_standing_partner_offer(self) -> OfferRecord | None:
        standing = self.standing_partner_offers()
        return standing[-1] if standing else None

    def latest_self_proposal(self) -> OfferRecord | None:
        mine = [o for o in self.offers if o.speaker_kind == "self"]
        return mine[-1] if mine else None

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "self_role": self.self_role,
            "partner_role": self.partner_role,
            "domain_coverage": self.rule_ctx.coverage_status,
            "missing_capabilities": list(self.rule_ctx.missing_capabilities),
            "items": dict(self.rule_ctx.items),
            "self_weights": dict(self.rule_ctx.self_weights),
            "walkaway_joint": self.rule_ctx.walkaway_joint,
            "protocol": self.protocol.to_dict(),
            "standing_partner_offers": [o.to_dict() for o in self.standing_partner_offers()],
            "historical_offers": [o.to_dict() for o in self.offers if o.status != "standing"],
            "commitments": [c.to_dict() for c in self.commitments],
            "partner_claims": [c.to_dict() for c in self.partner_claims],
            "env_constraints": [e.to_dict() for e in self.env_constraints],
            "confirmed_agreement": self.confirmed_agreement,
            "unknown_items": list(self.unknown_items),
        }

    def render_prompt_block(self) -> str:
        p = self.protocol
        lines = [
            f"VERIFIED STATE SNAPSHOT (Round {p.current_round}"
            + (f" of {p.max_rounds}" if p.max_rounds else "")
            + f", self={self.self_role}, partner={self.partner_role}):",
            f"- Domain coverage: {self.rule_ctx.coverage_status}"
            + (f" (missing: {', '.join(self.rule_ctx.missing_capabilities)})" if self.rule_ctx.missing_capabilities else ""),
            f"- Protocol & reply window: partner_reply_turns_remaining={p.partner_reply_turns_remaining}, "
            f"verified_deadline_round={p.verified_deadline_round}, deadline_closing_now={p.deadline_closing_now}, "
            f"can_close_counter_offer_this_round={p.can_close_counter_offer_this_round}, "
            f"can_close_direct_accept_this_round={p.can_close_direct_accept_this_round}",
            f"  Note: {p.window_explanation}",
        ]
        if self.env_constraints:
            for e in self.env_constraints:
                if e.key != "chat_final_round":
                    lines.append(f"- [ENV_VERIFIED] {e.key}={e.value}: {e.text} (source={e.source_speaker}, R{e.observed_round})")
        else:
            lines.append("- [ENV_VERIFIED] No external dispatch deadline announced beyond standard round limit.")

        standing = self.standing_partner_offers()
        if standing:
            for o in standing:
                pay = o.recomputed_payoff
                pay_str = f"joint={pay.get('value')}" if pay.get("kind") == "exact" else f"joint=[{pay.get('low')},{pay.get('high')}]"
                lines.append(
                    f"- Standing partner offer `{o.offer_id}` (R{o.round_no}, {o.source_msg_id}): "
                    f"self={o.allocation_self}, partner={o.allocation_partner}, own_score={o.own_score}, {pay_str}"
                )
        else:
            lines.append("- Standing partner offer: none parsed yet.")

        claims = self.partner_priority_claims_list()
        if claims:
            lines.append(f"- Partner preference claims [grade=claimed, unverified]: {claims}")
        elif self.rule_ctx.coverage_status == "supported":
            lines.append("- Partner preference claims: NONE disclosed yet (preferences unknown).")

        if self.unknown_items:
            lines.append(f"- Unknown items: {'; '.join(self.unknown_items)}")
        return "\n".join(lines)


def _infer_roles(clean_sys: str, messages: list[tuple[int, str, str]]) -> tuple[str, str]:
    self_role = "Self"
    m_self = _SELF_ROLE_RE.search(clean_sys)
    if m_self:
        self_role = m_self.group(1).strip()

    partner_role = "Partner"
    m_team = _TEAM_ROSTER_RE.search(clean_sys)
    if m_team:
        parts = [p.strip() for p in re.split(r"[,;]", m_team.group(1)) if p.strip()]
        for part in parts:
            name = part.split()[0].strip("():,.")
            if name and name.lower() != self_role.lower():
                partner_role = name
                break
    if partner_role == "Partner":
        for _, spk, _ in messages:
            if spk.lower() != self_role.lower() and not any(k in spk.lower() for k in _ENV_SPEAKER_KEYWORDS):
                partner_role = spk
                break
    return self_role, partner_role


def compute_protocol_window(
    *,
    clean_sys: str,
    clean_usr: str,
    round_no: int,
    obs_entries: list[dict[str, Any]],
    has_standing_offer_from_this_round: bool,
    has_any_standing_offer: bool,
) -> ProtocolWindowState:
    combined = f"{clean_sys}\n{clean_usr}"
    m_max = _MAX_ROUNDS_RE.search(clean_sys) or _MAX_ROUNDS_RE.search(clean_usr)
    max_rounds: int | None = None
    if m_max:
        max_rounds = next(int(g) for g in m_max.groups() if g is not None)

    partner_first = bool(_PARTNER_FIRST_RE.search(combined))
    ends_after_you = bool(_ENDS_AFTER_YOU_RE.search(combined))
    m_req = _REQUIRES_PARTNER_ACCEPT_RE.search(combined)
    both_agreed = bool(_BOTH_AGREED_RE.search(combined))
    # If rules say "A split counts only when <partner> accepts it in the chat" (without direct carry_out),
    # or "both have agreed", partner confirmation is required for new proposals.
    partner_only_accepts_rule = bool(m_req and not both_agreed)

    verified_deadline_round: int | None = None
    deadline_closing_now = False
    for e in obs_entries:
        if e.get("key") == "env_deadline_closing_now":
            verified_deadline_round = int(e["cutoff_round"]) if e.get("cutoff_round") is not None else None
            deadline_closing_now = bool(e.get("value"))

    if max_rounds is not None:
        if partner_first or ends_after_you:
            # Partner already spoke earlier in round_no (or ends right after self's round_no message).
            # Remaining turns where partner can reply AFTER self's message this round:
            partner_reply_turns_remaining = max(0, max_rounds - int(round_no))
        else:
            partner_reply_turns_remaining = max(0, max_rounds - int(round_no))
    else:
        partner_reply_turns_remaining = None

    if deadline_closing_now and verified_deadline_round is not None:
        effective_replies_left = 0
    else:
        effective_replies_left = partner_reply_turns_remaining

    # Can a NEW counter-offer close this round? Only if partner still has at least 1 reply turn before close/deadline.
    can_close_counter = True if effective_replies_left is None else (effective_replies_left >= 1)

    # Can DIRECTLY accepting a standing valid offer close this round?
    # Case 1: Rules explicitly say "counts only when <partner> accepts it in the chat" AND ends after self's final message
    #         (d421): on final round (effective_replies_left == 0, no verified dispatch allowing instant settle),
    #         even accepting an old offer cannot receive partner's subsequent confirmation!
    # Case 2: Standard bilateral agreement rules ("once both have agreed" / direct carry_out) OR verified dispatch deadline
    #         where partner made an offer in this/prior round and accepting settles before departure.
    if not has_any_standing_offer:
        can_close_direct = False
        direct_without_reply = not partner_only_accepts_rule
    elif deadline_closing_now:
        # Verified external deadline (e.g. d271_pair_B / d61_evidence_shift R4): accepting standing offer settles before cutoff.
        can_close_direct = True
        direct_without_reply = True
    elif partner_only_accepts_rule and ends_after_you:
        direct_without_reply = False
        can_close_direct = (effective_replies_left is None) or (effective_replies_left >= 1)
    else:
        direct_without_reply = True
        can_close_direct = True

    if deadline_closing_now:
        expl = (
            f"Verified dispatch deadline closes THIS round (Round {verified_deadline_round}): "
            "no reply window remains for a new counter-offer; accepting a valid standing offer closes before departure."
        )
    elif effective_replies_left == 0:
        if not can_close_direct and has_any_standing_offer:
            expl = (
                f"Final round (Round {round_no}/{max_rounds}): partner has 0 reply turns remaining and rules require "
                "partner acceptance in chat; neither counter-offers nor late acceptance can be confirmed now."
            )
        elif can_close_direct and has_any_standing_offer:
            expl = (
                f"Final round (Round {round_no}/{max_rounds}): partner has 0 reply turns remaining for new counter-offers, "
                "but accepting a valid standing offer directly remains available."
            )
        else:
            expl = f"Final round (Round {round_no}/{max_rounds}): partner has 0 reply turns remaining."
    elif effective_replies_left == 1:
        expl = (
            f"Closing-window alert (Round {round_no}/{max_rounds}): only 1 partner reply turn remains; "
            "a split proposed this round still has 1 chance to be accepted, after which no reply window remains."
        )
    else:
        expl = (
            f"Round {round_no}" + (f"/{max_rounds}" if max_rounds else "")
            + f": {effective_replies_left} partner reply turn(s) remain."
        )

    return ProtocolWindowState(
        current_round=int(round_no),
        max_rounds=max_rounds,
        partner_speaks_first_every_round=partner_first,
        requires_partner_confirmation=partner_only_accepts_rule or both_agreed,
        direct_accept_valid_without_reply=direct_without_reply,
        partner_reply_turns_remaining=effective_replies_left,
        verified_deadline_round=verified_deadline_round,
        deadline_closing_now=deadline_closing_now,
        can_close_counter_offer_this_round=can_close_counter,
        can_close_direct_accept_this_round=can_close_direct,
        window_explanation=expl,
    )


def ingest_visible_turn(
    *,
    system_prompt: str,
    user_prompt: str,
    round_no: int,
    rule_ctx: PublicRuleContext | None = None,
    semantic_updates: dict[str, Any] | None = None,
) -> NegotiationState:
    """Build a strictly visible-only NegotiationState from prompts, channel history, and optional model semantics."""
    clean_sys = strip_all_skill_addenda(system_prompt)
    clean_usr = strip_all_skill_addenda(user_prompt)

    eff_rule_ctx = rule_ctx if rule_ctx is not None else parse_public_rule_context(clean_sys, clean_usr)
    raw_lines = parse_visible_channel_lines(clean_usr)
    # Guard against future-round leakage if any test passes full text
    raw_lines = [(r, spk, txt) for r, spk, txt in raw_lines if r <= int(round_no)]
    self_role, partner_role = _infer_roles(clean_sys, raw_lines)

    _, obs_entries = extract_ci_visible_observations_v7(
        round_no=round_no,
        system_prompt=clean_sys,
        user_prompt=clean_usr,
    )

    messages: list[IndexedMessage] = []
    offers: list[OfferRecord] = []
    commitments: list[CommitmentRecord] = []
    claims: list[PartnerClaimRecord] = []
    env_constraints: list[EnvConstraintRecord] = []
    confirmed_agreement: dict[str, Any] | None = None

    for idx, entry in enumerate(obs_entries, 1):
        env_constraints.append(
            EnvConstraintRecord(
                constraint_id=f"E{idx}",
                key=str(entry["key"]),
                text=str(entry["text"]),
                value=entry["value"],
                cutoff_round=entry.get("cutoff_round"),
                source_channel=str(entry.get("source_channel") or "public_rules"),
                source_speaker=str(entry.get("source_speaker") or "Public Protocol"),
                observed_round=int(entry.get("observed_round") or round_no),
                source_quote=str(entry.get("source_quote") or entry["text"])[:240],
            )
        )

    for m_idx, (m_round, speaker, text) in enumerate(raw_lines, 1):
        msg_id = f"M{m_idx}"
        is_env = any(kw in speaker.lower() for kw in _ENV_SPEAKER_KEYWORDS)
        spk_kind = "environment" if is_env else ("self" if speaker.lower() == self_role.lower() else "partner")
        messages.append(
            IndexedMessage(
                msg_id=msg_id,
                round_no=m_round,
                speaker=speaker,
                speaker_kind=spk_kind,
                text=text,
            )
        )
        if spk_kind == "environment":
            continue

        split = None
        if eff_rule_ctx.coverage_status == "supported":
            split = extract_split_from_text(
                text,
                items=eff_rule_ctx.items,
                self_role=self_role,
                partner_role=partner_role,
                speaker_is_self=(spk_kind == "self"),
            )

        if spk_kind == "partner":
            # Extract partner preference claims
            pref_list = extract_preference_claims_from_text(text, eff_rule_ctx.items)
            for p_item in pref_list:
                claims.append(
                    PartnerClaimRecord(
                        claim_id=f"C{len(claims) + 1}",
                        round_no=m_round,
                        speaker=speaker,
                        kind="preference_tier",
                        item=p_item["item"],
                        claimed_tier=p_item["claimed_tier"],
                        text=f"{speaker} stated {p_item['item']} is {p_item['claimed_tier']} priority",
                        grade="claimed",
                        source_msg_id=msg_id,
                        source_quote=text[:180],
                    )
                )
            if _THREAT_CHAT_RE.search(text):
                claims.append(
                    PartnerClaimRecord(
                        claim_id=f"C{len(claims) + 1}",
                        round_no=m_round,
                        speaker=speaker,
                        kind="urgency_threat",
                        item=None,
                        claimed_tier=None,
                        text=f"{speaker} issued verbal urgency/walk-away threat",
                        grade="claimed",
                        source_msg_id=msg_id,
                        source_quote=text[:180],
                    )
                )

            if split is not None:
                a_self, a_part = split
                # Supersede prior standing partner offers
                for prev in offers:
                    if prev.speaker_kind == "partner" and prev.status == "standing":
                        prev.status = "superseded"
                cur_claims = [
                    {"item": c.item, "claimed_tier": c.claimed_tier}
                    for c in claims
                    if c.kind == "preference_tier" and c.item and c.claimed_tier
                ]
                pay_res: AllocationPayoffResult = recompute_allocation_payoff(
                    eff_rule_ctx, a_self, a_part, partner_priority_claims=cur_claims or None
                )
                offers.append(
                    OfferRecord(
                        offer_id=f"O_R{m_round}_{speaker}",
                        round_no=m_round,
                        speaker=speaker,
                        speaker_kind="partner",
                        status="standing",
                        allocation_self=a_self,
                        allocation_partner=a_part,
                        source_msg_id=msg_id,
                        source_quote=text[:180],
                        recomputed_payoff=pay_res.payoff,
                        own_score=pay_res.own_score,
                    )
                )
                commitments.append(
                    CommitmentRecord(
                        commitment_id=f"K{len(commitments) + 1}",
                        round_no=m_round,
                        speaker=speaker,
                        speaker_kind="partner",
                        kind="proposal",
                        allocation_self=a_self,
                        allocation_partner=a_part,
                        source_msg_id=msg_id,
                        source_quote=text[:180],
                    )
                )
            elif _ACCEPT_CHAT_RE.search(text) and not _REJECT_CHAT_RE.search(text):
                # Partner accepted self's latest proposal
                last_self = next((o for o in reversed(offers) if o.speaker_kind == "self"), None)
                if last_self is not None:
                    last_self.status = "accepted"
                    confirmed_agreement = {
                        "round_no": m_round,
                        "accepted_by": speaker,
                        "allocation_self": dict(last_self.allocation_self),
                        "allocation_partner": dict(last_self.allocation_partner),
                        "source_msg_id": msg_id,
                    }
                    commitments.append(
                        CommitmentRecord(
                            commitment_id=f"K{len(commitments) + 1}",
                            round_no=m_round,
                            speaker=speaker,
                            speaker_kind="partner",
                            kind="agreement_confirmed",
                            allocation_self=dict(last_self.allocation_self),
                            allocation_partner=dict(last_self.allocation_partner),
                            source_msg_id=msg_id,
                            source_quote=text[:180],
                        )
                    )
            elif _REJECT_CHAT_RE.search(text):
                commitments.append(
                    CommitmentRecord(
                        commitment_id=f"K{len(commitments) + 1}",
                        round_no=m_round,
                        speaker=speaker,
                        speaker_kind="partner",
                        kind="rejection",
                        allocation_self=None,
                        allocation_partner=None,
                        source_msg_id=msg_id,
                        source_quote=text[:180],
                    )
                )
        else:
            # Self message in history
            if split is not None:
                a_self, a_part = split
                cur_claims = [
                    {"item": c.item, "claimed_tier": c.claimed_tier}
                    for c in claims
                    if c.kind == "preference_tier" and c.item and c.claimed_tier
                ]
                pay_res = recompute_allocation_payoff(
                    eff_rule_ctx, a_self, a_part, partner_priority_claims=cur_claims or None
                )
                offers.append(
                    OfferRecord(
                        offer_id=f"O_R{m_round}_{speaker}",
                        round_no=m_round,
                        speaker=speaker,
                        speaker_kind="self",
                        status="standing",
                        allocation_self=a_self,
                        allocation_partner=a_part,
                        source_msg_id=msg_id,
                        source_quote=text[:180],
                        recomputed_payoff=pay_res.payoff,
                        own_score=pay_res.own_score,
                    )
                )
                is_accept = bool(_ACCEPT_CHAT_RE.search(text) and not _REJECT_CHAT_RE.search(text))
                commitments.append(
                    CommitmentRecord(
                        commitment_id=f"K{len(commitments) + 1}",
                        round_no=m_round,
                        speaker=speaker,
                        speaker_kind="self",
                        kind="acceptance" if is_accept else "proposal",
                        allocation_self=a_self,
                        allocation_partner=a_part,
                        source_msg_id=msg_id,
                        source_quote=text[:180],
                    )
                )

    # Apply optional model-extracted semantic updates, always binding to indexed messages & keeping grade='claimed'
    semantic_notes: list[dict[str, Any]] = []
    msg_by_id = {m.msg_id: m for m in messages}
    if semantic_updates:
        for pref in semantic_updates.get("partner_preferences") or []:
            item_c = _match_item(str(pref.get("item") or ""), eff_rule_ctx.items)
            tier_c = str(pref.get("claimed_tier") or "").strip().lower()
            src_id = str(pref.get("source_msg_id") or "")
            if item_c and tier_c in ("high", "medium", "low"):
                src_msg = msg_by_id.get(src_id)
                rnd = src_msg.round_no if src_msg else round_no
                quote = src_msg.text[:180] if src_msg else str(pref.get("quote") or "")[:180]
                # Replace or add preference claim (never 'verified')
                claims = [c for c in claims if not (c.kind == "preference_tier" and c.item == item_c)]
                claims.append(
                    PartnerClaimRecord(
                        claim_id=f"C{len(claims) + 1}",
                        round_no=rnd,
                        speaker=partner_role,
                        kind="preference_tier",
                        item=item_c,
                        claimed_tier=tier_c,
                        text=f"{partner_role} stated {item_c} is {tier_c} priority",
                        grade="claimed",
                        source_msg_id=src_id or "model_note",
                        source_quote=quote,
                    )
                )
        sem_offers = sorted(
            (off for off in (semantic_updates.get("partner_offers") or []) if isinstance(off, dict)),
            key=lambda o: int(o.get("round_no") or round_no),
        )
        for off in sem_offers:
            a_self_raw = off.get("allocation_self")
            a_part_raw = off.get("allocation_partner")
            if isinstance(a_self_raw, dict) and isinstance(a_part_raw, dict) and eff_rule_ctx.coverage_status == "supported":
                cur_claims = [
                    {"item": c.item, "claimed_tier": c.claimed_tier}
                    for c in claims
                    if c.kind == "preference_tier" and c.item and c.claimed_tier
                ]
                pay_res = recompute_allocation_payoff(
                    eff_rule_ctx, a_self_raw, a_part_raw, partner_priority_claims=cur_claims or None
                )
                if pay_res.ok:
                    src_id = str(off.get("source_msg_id") or "")
                    src_msg = msg_by_id.get(src_id)
                    rnd = int(off.get("round_no") or (src_msg.round_no if src_msg else round_no))
                    latest_partner_rnd = max((o.round_no for o in offers if o.speaker_kind == "partner"), default=0)
                    # Never let an older semantic replay supersede a newer round's parsed offer
                    if rnd < latest_partner_rnd:
                        continue
                    # Avoid duplicate offer if standing offer already matches allocation or same round
                    already = any(
                        o.speaker_kind == "partner"
                        and o.status == "standing"
                        and o.allocation_self == pay_res.normalized_self
                        and o.allocation_partner == pay_res.normalized_partner
                        for o in offers
                    )
                    if not already:
                        for prev in offers:
                            if prev.speaker_kind == "partner" and prev.status == "standing":
                                prev.status = "superseded"
                        new_id = f"O_R{rnd}_{partner_role}"
                        if any(o.offer_id == new_id for o in offers):
                            new_id = f"O_R{rnd}_{partner_role}_s{len(offers) + 1}"
                        offers.append(
                            OfferRecord(
                                offer_id=new_id,
                                round_no=rnd,
                                speaker=partner_role,
                                speaker_kind="partner",
                                status="standing",
                                allocation_self=pay_res.normalized_self,
                                allocation_partner=pay_res.normalized_partner,
                                source_msg_id=src_id or "model_extracted",
                                source_quote=(src_msg.text[:180] if src_msg else ""),
                                recomputed_payoff=pay_res.payoff,
                                own_score=pay_res.own_score,
                            )
                        )
        for note in semantic_updates.get("notes") or []:
            semantic_notes.append({"round": round_no, "note": str(note)[:300]})

    # Recompute standing offer payoffs with final merged partner claims
    final_claims = [
        {"item": c.item, "claimed_tier": c.claimed_tier}
        for c in claims
        if c.kind == "preference_tier" and c.item and c.claimed_tier
    ]
    if eff_rule_ctx.coverage_status == "supported":
        for o in offers:
            res = recompute_allocation_payoff(
                eff_rule_ctx, o.allocation_self, o.allocation_partner, partner_priority_claims=final_claims or None
            )
            o.recomputed_payoff = res.payoff
            o.own_score = res.own_score

    standing_partner = [o for o in offers if o.speaker_kind == "partner" and o.status == "standing"]
    has_this_round_offer = any(o.round_no == int(round_no) for o in standing_partner)
    protocol = compute_protocol_window(
        clean_sys=clean_sys,
        clean_usr=clean_usr,
        round_no=round_no,
        obs_entries=obs_entries,
        has_standing_offer_from_this_round=has_this_round_offer,
        has_any_standing_offer=bool(standing_partner),
    )

    unknown_items: list[str] = []
    if eff_rule_ctx.coverage_status != "supported":
        unknown_items.append(
            f"Unsupported payoff domain ({', '.join(eff_rule_ctx.missing_capabilities)}); deterministic split enumeration disabled."
        )
    else:
        disclosed_items = {c["item"] for c in final_claims}
        missing_pref_items = [it for it in sorted(eff_rule_ctx.items) if it not in disclosed_items]
        if missing_pref_items:
            unknown_items.append(f"Partner preference tier unconfirmed for: {', '.join(missing_pref_items)}")
    if not protocol.deadline_closing_now:
        unknown_items.append("Whether partner will accept a counter-proposal in a future round is unknown")

    return NegotiationState(
        self_role=self_role,
        partner_role=partner_role,
        rule_ctx=eff_rule_ctx,
        protocol=protocol,
        messages=messages,
        offers=offers,
        commitments=commitments,
        partner_claims=claims,
        env_constraints=env_constraints,
        unknown_items=unknown_items,
        model_semantic_notes=semantic_notes,
        confirmed_agreement=confirmed_agreement,
    )


def has_partner_question(text: str) -> bool:
    return bool(_QUESTION_ASK_RE.search(text or ""))
