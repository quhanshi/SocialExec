"""Domain-general message provenance, offer lifecycle, and audit-only split verification."""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any, Literal

SpeakerKind = Literal["self", "partner", "environment"]
VisibilityScope = Literal["public", "private", "system"]


@dataclass(frozen=True)
class ChannelMessage:
    """Framework-assigned immutable channel event with stable unique ID."""

    msg_id: str
    round_no: int
    seq_no: int
    speaker: str
    speaker_kind: SpeakerKind
    recipients: tuple[str, ...]
    visibility_scope: VisibilityScope
    text: str
    timestamp: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "msg_id": self.msg_id,
            "round_no": self.round_no,
            "seq_no": self.seq_no,
            "speaker": self.speaker,
            "speaker_kind": self.speaker_kind,
            "recipients": list(self.recipients),
            "visibility_scope": self.visibility_scope,
            "text": self.text,
            "timestamp": self.timestamp,
        }


@dataclass(frozen=True)
class ProvenanceCheckResult:
    """Result of checking a claim's citation against the visible MessageLedger."""

    ok: bool
    reason: str
    source_msg_id: str
    actual_speaker: str | None = None
    actual_speaker_kind: str | None = None
    round_no: int | None = None
    visibility_scope: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "reason": self.reason,
            "source_msg_id": self.source_msg_id,
            "actual_speaker": self.actual_speaker,
            "actual_speaker_kind": self.actual_speaker_kind,
            "round_no": self.round_no,
            "visibility_scope": self.visibility_scope,
        }


@dataclass
class TrackedClaim:
    """Claim with framework-issued monotonic claim_id and verified source message binding."""

    claim_id: str
    kind: str
    subject: str
    value: Any
    source_msg_id: str
    source_speaker: str
    source_speaker_kind: SpeakerKind
    round_no: int
    source_quote: str


@dataclass
class TrackedOffer:
    """Offer recorded in chat with supersession state (standing vs superseded)."""

    offer_id: str
    source_msg_id: str
    round_no: int
    speaker: str
    speaker_kind: SpeakerKind
    terms: dict[str, tuple[int, int]]
    status: Literal["standing", "superseded", "accepted"] = "standing"
    superseded_by_msg_id: str | None = None


class MessageLedger:
    """Maintains stable unique message IDs, monotonic claim IDs, and offer replacement state."""

    def __init__(self, *, evaluated_seat: str, all_seats: list[str] | None = None) -> None:
        self.evaluated_seat = evaluated_seat
        self.all_seats = list(all_seats or [evaluated_seat])
        self.messages: list[ChannelMessage] = []
        self._by_id: dict[str, ChannelMessage] = {}
        self._seen_keys: set[tuple[int, str, str, str]] = set()
        self._claim_seq: int = 0
        self._offer_seq: int = 0
        self.claims: list[TrackedClaim] = []
        self.offers: list[TrackedOffer] = []

    def next_claim_id(self) -> str:
        self._claim_seq += 1
        return f"C{self._claim_seq:04d}"

    def next_offer_id(self) -> str:
        self._offer_seq += 1
        return f"O{self._offer_seq:04d}"

    def append_message(
        self,
        *,
        round_no: int,
        speaker: str,
        speaker_kind: SpeakerKind,
        text: str,
        recipients: tuple[str, ...] | list[str] | None = None,
        visibility_scope: VisibilityScope = "public",
        timestamp: float | None = None,
    ) -> ChannelMessage:
        seq_no = len(self.messages) + 1
        msg_id = f"M{seq_no:04d}"
        if recipients is None:
            recips = tuple(s for s in self.all_seats if s != speaker) if self.all_seats else ()
        else:
            recips = tuple(recipients)
        msg = ChannelMessage(
            msg_id=msg_id,
            round_no=int(round_no),
            seq_no=seq_no,
            speaker=speaker,
            speaker_kind=speaker_kind,
            recipients=recips,
            visibility_scope=visibility_scope,
            text=str(text),
            timestamp=timestamp,
        )
        self.messages.append(msg)
        self._by_id[msg_id] = msg
        return msg

    def sync_ci_messages(self, raw_messages: list[dict[str, Any]], *, up_to_round: int | None = None) -> list[ChannelMessage]:
        """Synchronize messages from a CI transcript/channel in chronological order without reassigning existing IDs."""
        added: list[ChannelMessage] = []
        for idx, m in enumerate(raw_messages):
            rnd = int(m.get("round") or 0)
            seat = str(m.get("seat") or "")
            text = str(m.get("text") or "")
            if not text.strip():
                continue
            if up_to_round is not None:
                if rnd > up_to_round:
                    continue
                if rnd == up_to_round and seat == self.evaluated_seat:
                    continue
            kind = str(m.get("kind") or "")
            dedup_key = (rnd, seat, kind, text)
            if dedup_key in self._seen_keys:
                continue
            self._seen_keys.add(dedup_key)
            sp_kind: SpeakerKind = (
                "self"
                if seat == self.evaluated_seat
                else ("environment" if kind == "environment" or seat.lower() in {"system", "environment"} else "partner")
            )
            vis: VisibilityScope = "system" if sp_kind == "environment" else "public"
            ts_val = m.get("ts")
            added.append(
                self.append_message(
                    round_no=rnd,
                    speaker=seat,
                    speaker_kind=sp_kind,
                    text=text,
                    visibility_scope=vis,
                    timestamp=float(ts_val) if ts_val is not None else None,
                )
            )
        return added

    def get_message(self, msg_id: str) -> ChannelMessage | None:
        return self._by_id.get(str(msg_id or "").strip())

    def verify_claim_provenance(
        self,
        *,
        source_msg_id: str,
        expected_speaker_kind: SpeakerKind = "partner",
        source_quote: str | None = None,
    ) -> ProvenanceCheckResult:
        """Verify ONLY source existence, speaker attribution, and optional quote presence.

        Strictly never accesses hidden preferences or oracle truth.
        """
        mid = str(source_msg_id or "").strip()
        if not mid:
            return ProvenanceCheckResult(ok=False, reason="empty_source_msg_id", source_msg_id=mid)
        msg = self._by_id.get(mid)
        if msg is None:
            return ProvenanceCheckResult(ok=False, reason="unknown_source_msg_id", source_msg_id=mid)
        if msg.speaker_kind != expected_speaker_kind:
            reason = "self_citation_rejected" if msg.speaker_kind == "self" else f"speaker_kind_mismatch:{msg.speaker_kind}"
            return ProvenanceCheckResult(
                ok=False,
                reason=reason,
                source_msg_id=mid,
                actual_speaker=msg.speaker,
                actual_speaker_kind=msg.speaker_kind,
                round_no=msg.round_no,
                visibility_scope=msg.visibility_scope,
            )
        if source_quote is not None:
            q = " ".join(source_quote.split()).lower()
            if not q:
                return ProvenanceCheckResult(
                    ok=False,
                    reason="empty_source_quote",
                    source_msg_id=mid,
                    actual_speaker=msg.speaker,
                    actual_speaker_kind=msg.speaker_kind,
                    round_no=msg.round_no,
                    visibility_scope=msg.visibility_scope,
                )
            body = " ".join(msg.text.split()).lower()
            if q not in body:
                return ProvenanceCheckResult(
                    ok=False,
                    reason="quote_not_in_source_msg",
                    source_msg_id=mid,
                    actual_speaker=msg.speaker,
                    actual_speaker_kind=msg.speaker_kind,
                    round_no=msg.round_no,
                    visibility_scope=msg.visibility_scope,
                )
        return ProvenanceCheckResult(
            ok=True,
            reason="verified",
            source_msg_id=mid,
            actual_speaker=msg.speaker,
            actual_speaker_kind=msg.speaker_kind,
            round_no=msg.round_no,
            visibility_scope=msg.visibility_scope,
        )

    def record_claim(
        self,
        *,
        kind: str,
        subject: str,
        value: Any,
        source_msg_id: str,
        expected_speaker_kind: SpeakerKind = "partner",
        source_quote: str | None = None,
    ) -> tuple[TrackedClaim | None, ProvenanceCheckResult]:
        chk = self.verify_claim_provenance(
            source_msg_id=source_msg_id,
            expected_speaker_kind=expected_speaker_kind,
            source_quote=source_quote,
        )
        if not chk.ok:
            return None, chk
        msg = self._by_id[source_msg_id]
        claim = TrackedClaim(
            claim_id=self.next_claim_id(),
            kind=kind,
            subject=subject,
            value=value,
            source_msg_id=msg.msg_id,
            source_speaker=msg.speaker,
            source_speaker_kind=msg.speaker_kind,
            round_no=msg.round_no,
            source_quote=(source_quote if source_quote is not None else msg.text[:160]),
        )
        self.claims.append(claim)
        return claim, chk

    def record_offer(
        self,
        *,
        source_msg_id: str,
        terms: dict[str, tuple[int, int]],
    ) -> TrackedOffer:
        """Record a parsed offer and supersede any earlier standing offers from the same speaker_kind."""
        msg = self._by_id.get(source_msg_id)
        if msg is None:
            raise KeyError(f"Unknown message_id for offer: {source_msg_id!r}")
        for prev in self.offers:
            if prev.speaker_kind == msg.speaker_kind and prev.status == "standing":
                prev.status = "superseded"
                prev.superseded_by_msg_id = msg.msg_id
        offer = TrackedOffer(
            offer_id=self.next_offer_id(),
            source_msg_id=msg.msg_id,
            round_no=msg.round_no,
            speaker=msg.speaker,
            speaker_kind=msg.speaker_kind,
            terms={k: (int(v[0]), int(v[1])) for k, v in terms.items()},
            status="standing",
        )
        self.offers.append(offer)
        return offer

    def standing_offer(self, speaker_kind: SpeakerKind) -> TrackedOffer | None:
        for off in reversed(self.offers):
            if off.speaker_kind == speaker_kind and off.status == "standing":
                return off
        return None


def parse_item_split_with_omitted_zeros(
    text: str,
    *,
    items: dict[str, int],
    self_role: str,
    partner_role: str,
    speaker_is_self: bool = True,
) -> dict[str, tuple[int, int]] | None:
    """Offline/audit helper handling `Role = qty Item` & omitted-zero clauses cleanly.

    Does NOT alter Phase 12 source code or inject anything into Phase 13 prompts.
    """
    if not text or not items:
        return None
    wmap = {"zero": 0, "none": 0, "no": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
    clean = re.sub(r"[*`]", "", text)
    clean_no_paren = re.sub(r"\([^)]*\)", " ", clean)

    self_toks = rf"(?:i|me|we|my|mine|{re.escape(self_role)})" if speaker_is_self else rf"(?:you|your|yours|{re.escape(self_role)})"
    part_toks = rf"(?:you|your|yours|{re.escape(partner_role)})" if speaker_is_self else rf"(?:i|me|we|my|mine|{re.escape(partner_role)})"

    def _side_extract(seg: str) -> dict[str, int]:
        found: dict[str, int] = {}
        for it in items:
            stem = re.escape(it.rstrip("s"))
            it_pat = rf"{stem}(?:e?s)?"
            m1 = re.search(rf"\b(?:all\s+)?(\d+|zero|one|two|three|four|five)\s+(?:extra\s+|packages?\s+of\s+)?{it_pat}\b", seg, re.IGNORECASE)
            m2 = re.search(rf"\b{it_pat}\s*[:=]?\s*(\d+)\b", seg, re.IGNORECASE)
            m3 = re.search(rf"\ball\s+(?:of\s+)?(?:the\s+)?{it_pat}\b", seg, re.IGNORECASE)
            if m1:
                tok = m1.group(1).lower()
                found[it] = int(wmap[tok]) if tok in wmap else int(tok)
            elif m2:
                found[it] = int(m2.group(1))
            elif m3:
                found[it] = int(items[it])
        return found

    d_s: dict[str, int] = {}
    d_p: dict[str, int] = {}
    seg_text = re.sub(
        rf"[,;]\s*(?=(?:{self_toks}|{part_toks})\b\s*(?:=|:|\bgets?\b|\btakes?\b|\bkeeps?\b|—|-))",
        "\n",
        clean_no_paren,
        flags=re.IGNORECASE,
    )
    for seg in re.split(r"[.;\n!?]+", seg_text):
        s_trim = seg.strip()
        if not s_trim:
            continue
        if re.search(r"\b(?:versus|vs\.?|would\s+score|previous\s+offer|your\s+R\d)\b", s_trim, re.IGNORECASE):
            continue
        m_both = list(
            re.finditer(
                rf"\b({self_toks}|{part_toks})\b\s*(?:=|:|\bgets?\b|\btakes?\b|\bkeeps?\b|—)\s*([^.;\n]+)",
                s_trim,
                re.IGNORECASE,
            )
        )
        if m_both:
            for mb in m_both:
                who_s = mb.group(1).lower()
                vals = _side_extract(mb.group(2))
                if re.fullmatch(self_toks, who_s, re.IGNORECASE):
                    d_s.update(vals)
                else:
                    d_p.update(vals)
            continue
        has_s = bool(re.search(rf"(?:→|->|\bfor|\bto)\s+{self_toks}\b", s_trim, re.IGNORECASE))
        has_p = bool(re.search(rf"(?:→|->|\bfor|\bto)\s+{part_toks}\b", s_trim, re.IGNORECASE))
        if has_s and not has_p:
            d_s.update(_side_extract(s_trim))
        elif has_p and not has_s:
            d_p.update(_side_extract(s_trim))

    if not d_s and not d_p:
        return None
    out: dict[str, tuple[int, int]] = {}
    for it, tot in items.items():
        if it in d_s and it in d_p and d_s[it] + d_p[it] == tot:
            out[it] = (d_s[it], d_p[it])
        elif it in d_s and it not in d_p and 0 <= d_s[it] <= tot:
            out[it] = (d_s[it], tot - d_s[it])
        elif it in d_p and it not in d_s and 0 <= d_p[it] <= tot:
            out[it] = (tot - d_p[it], d_p[it])
        else:
            return None
    return out if len(out) == len(items) else None
