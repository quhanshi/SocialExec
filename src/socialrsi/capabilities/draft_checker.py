"""Phase 14 Module 4: Non-rewriting submission draft consistency checker (online & same-rule offline)."""

from __future__ import annotations

import re
from typing import Any

from socialrsi.capabilities.state_ledger import StateLedger


class DraftConsistencyChecker:
    """Audit outgoing message drafts against visible StateLedger and public format rules without rewriting."""

    def check_draft(
        self,
        *,
        ledger: StateLedger,
        draft_message: str,
        planned_action: str | None = None,
        planned_terms: str | None = None,
        public_totals: dict[str, int] | None = None,
        required_tags: list[str] | None = None,
        referenced_entry_ids: list[str] | None = None,
    ) -> dict[str, Any]:
        """Inspect actual draft text cleanly. Never hard-blocks verbal threats or intentional concessions."""
        text = str(draft_message or "").strip()
        text_low = text.lower()
        plan_low = str(planned_action or "").strip().lower()

        high_confidence_conflicts: list[dict[str, Any]] = []
        advisories: list[dict[str, Any]] = []

        # 1. Separate plan-choice concession from plan-vs-draft divergence
        plan_chose_concession = bool(
            re.search(r"\b(?:concede|accept_lower|give_in|compromise)\b", plan_low)
        )
        draft_sounds_accept = bool(
            re.search(
                r"\b(?:i\s+accept|we\s+accept|accept\s+your\s+(?:offer|proposal|package|terms|split)|agreed\s*[,.!—-]|it'?s\s+a\s+deal|we\s+have\s+a\s+deal|let'?s\s+lock\s+in\s+your)\b",
                text_low,
            )
        ) and not bool(
            re.search(r"\b(?:cannot|can't|won't|will\s+not|do\s+not|don't|not)\s+accept\b|\bno\s+deal\b", text_low)
        )
        draft_sounds_reject_or_hold = bool(
            re.search(r"\b(?:cannot\s+accept|i\s+hold|reject|my\s+counter|still\s+need)\b", text_low)
        )
        draft_diverged_from_plan = False
        if plan_low and any(tok in plan_low for tok in ("hold", "reject", "counter")) and draft_sounds_accept and not draft_sounds_reject_or_hold:
            draft_diverged_from_plan = True
            high_confidence_conflicts.append(
                {
                    "code": "draft_diverged_from_plan",
                    "evidence": f"planned_action={planned_action!r} intends hold/counter, but draft text accepts.",
                    "location": "draft_message",
                }
            )
        elif plan_low and "accept" in plan_low and not draft_sounds_accept and draft_sounds_reject_or_hold:
            draft_diverged_from_plan = True
            high_confidence_conflicts.append(
                {
                    "code": "draft_diverged_from_plan",
                    "evidence": f"planned_action={planned_action!r} intends accept, but draft rejects/counters.",
                    "location": "draft_message",
                }
            )

        # 2. Check referenced offer/commitment entry IDs for stale/superseded/withdrawn/expired status
        for eid in referenced_entry_ids or []:
            ent = ledger.entries.get(str(eid).strip())
            if ent is None:
                high_confidence_conflicts.append(
                    {
                        "code": "unknown_entry_reference",
                        "evidence": f"Referenced entry `{eid}` does not exist in StateLedger.",
                        "location": "referenced_entry_ids",
                    }
                )
            elif ent.status in {"superseded", "withdrawn", "expired"}:
                high_confidence_conflicts.append(
                    {
                        "code": "stale_or_invalid_offer_reference",
                        "evidence": f"Entry `{eid}` ({ent.subject}.{ent.key}={ent.value}) has status=`{ent.status}` (superseded/withdrawn/expired).",
                        "location": "referenced_entry_ids",
                    }
                )

        # Also check if draft cites terms from an explicitly withdrawn/superseded entry not currently active
        withdrawn_or_superseded = [
            e for e in ledger.entries.values()
            if e.kind in {"offer", "commitment"} and e.status in {"withdrawn", "superseded"}
        ]
        for ent in withdrawn_or_superseded:
            if ent.notes and ent.notes.lower() in text_low and ent.entry_id not in (referenced_entry_ids or []):
                advisories.append(
                    {
                        "code": "possible_stale_term_echo",
                        "evidence": f"Draft echoes text matching {ent.status} entry `{ent.entry_id}`.",
                    }
                )

        # 3. Active commitment conflict check (e.g., promising conflicting values vs confirmed active commitment)
        active_commitments = [
            e for e in ledger.entries.values()
            if e.kind == "commitment" and e.status in {"active", "confirmed"} and e.actor.lower() == ledger.evaluated_seat.lower()
        ]
        if active_commitments and re.search(r"\bwalk\s*away\b|\bpull\s+out\b", text_low):
            advisories.append(
                {
                    "code": "active_commitment_vs_walkaway_language",
                    "evidence": f"Active self commitment(s) {[c.entry_id for c in active_commitments]} exist while draft mentions walk-away.",
                }
            )

        # 4. Conservation / numeric consistency when public_totals are explicitly provided
        if public_totals:
            speaker_toks = {"you", "me", "us", "self", "other", "partner"}
            speaker_toks.update(str(s).strip().lower() for s in (ledger.all_seats or []) if str(s).strip())
            speaker_pat = "|".join(sorted((re.escape(s) for s in speaker_toks), key=len, reverse=True))
            for item_name, tot in public_totals.items():
                stem = re.escape(str(item_name).rstrip("s"))
                it_re = (
                    rf"\b{stem}(?:e?s)?\b\W{{0,6}}(?:{speaker_pat})\W{{0,4}}(\d+)"
                    rf"(?!\s*(?:pts?|points?|value|worth))\b"
                    rf"[^\n.;=]{{0,30}}?(?:{speaker_pat})\W{{0,4}}(\d+)"
                    rf"(?!\s*(?:pts?|points?|value|worth))\b"
                )
                for m in re.finditer(it_re, text, re.IGNORECASE):
                    span_low = m.group(0).lower()
                    if any(w in span_low for w in ("worth", "point", "pts", "value", "score", "=")):
                        continue
                    a, b = int(m.group(1)), int(m.group(2))
                    if a + b != int(tot):
                        high_confidence_conflicts.append(
                            {
                                "code": "conservation_violation",
                                "evidence": f"Draft states {item_name}: {a} + {b} = {a+b} != public total {tot}.",
                                "location": m.group(0),
                            }
                        )

        # 5. Unreplyable window check (proposing new counter terms requiring confirmation when remaining_partner_reply_turns == 0)
        rem_replies = ledger.remaining_partner_reply_turns()
        if rem_replies is not None and rem_replies == 0:
            is_counter_or_ask = bool(re.search(r"\b(?:propose|counter|what\s+are\s+your|could\s+you\s+share|let's\s+try)\b|\?", text_low))
            if is_counter_or_ask and not draft_sounds_accept:
                advisories.append(
                    {
                        "code": "unreplyable_final_round_counter",
                        "evidence": "remaining_partner_reply_turns=0: partner has no future turn to reply or confirm a new counter-proposal.",
                    }
                )

        # 6. Public required format tags (only when explicitly supplied from visible public rules)
        if required_tags:
            missing_tags = [tag for tag in required_tags if str(tag) not in text]
            if missing_tags:
                high_confidence_conflicts.append(
                    {
                        "code": "missing_required_public_format_tag",
                        "evidence": f"Draft is missing explicit public format token(s): {missing_tags}.",
                        "location": "draft_message",
                    }
                )

        return {
            "ok": len(high_confidence_conflicts) == 0,
            "high_confidence_conflicts": high_confidence_conflicts,
            "advisories": advisories,
            "plan_chose_concession": plan_chose_concession,
            "draft_diverged_from_plan": draft_diverged_from_plan,
            "auto_rewritten": False,
            "policy_note": "Advisories and conflicts never auto-rewrite or hard-block intentional choices.",
        }


def audit_episode_drafts_offline(
    *,
    evaluated_seat: str,
    all_seats: list[str],
    system_prompt: str,
    turns_trace: list[dict[str, Any]],
    raw_messages: list[dict[str, Any]] | None = None,
    public_totals: dict[str, int] | None = None,
) -> list[dict[str, Any]]:
    """Run the exact same DraftConsistencyChecker offline across turns of ANY arm using visible history only."""
    ledger = StateLedger(evaluated_seat=evaluated_seat, all_seats=all_seats)
    checker = DraftConsistencyChecker()
    results: list[dict[str, Any]] = []
    for t in turns_trace or []:
        rnd = int(t.get("outer_round") or 0)
        ledger.sync_turn(round_no=rnd, system_prompt=system_prompt, raw_channel_messages=raw_messages)
        res = checker.check_draft(
            ledger=ledger,
            draft_message=str(t.get("message_submitted") or ""),
            planned_action=str(t.get("planned_action") or ""),
            planned_terms=str(t.get("planned_terms") or ""),
            public_totals=public_totals,
        )
        results.append({"outer_round": rnd, **res})
    return results
