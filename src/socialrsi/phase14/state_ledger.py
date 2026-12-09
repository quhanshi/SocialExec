"""Phase 14 Module 1: Domain-general visible state, provenance, commitment, and delta tracker."""

from __future__ import annotations

from dataclasses import dataclass, field
import re
from typing import Any, Literal

SpeakerKind = Literal["self", "partner", "environment"]
VisibilityScope = Literal["public", "private", "system"]
EntryKind = Literal["fact", "offer", "commitment", "constraint", "assumption", "open_question"]
EntryStatus = Literal["active", "confirmed", "modified", "withdrawn", "superseded", "expired"]
ProvenanceKind = Literal["partner_claim", "env_verified", "self_inference", "public_rule", "model_assumption"]


@dataclass(frozen=True)
class VisibleMessage:
    msg_id: str
    round_no: int
    seq_no: int
    speaker: str
    speaker_kind: SpeakerKind
    recipients: tuple[str, ...]
    visibility_scope: VisibilityScope
    text: str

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
        }


@dataclass
class StateEntry:
    entry_id: str
    kind: EntryKind
    actor: str
    subject: str
    key: str
    value: Any
    status: EntryStatus
    provenance: ProvenanceKind
    source_msg_id: str | None
    origin_source_id: str | None
    relay_count: int = 1
    independent_source_ids: list[str] = field(default_factory=list)
    round_added: int = 1
    round_updated: int = 1
    valid_until_round: int | None = None
    supersedes_id: str | None = None
    notes: str = ""
    history: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "entry_id": self.entry_id,
            "kind": self.kind,
            "actor": self.actor,
            "subject": self.subject,
            "key": self.key,
            "value": self.value,
            "status": self.status,
            "provenance": self.provenance,
            "source_msg_id": self.source_msg_id,
            "origin_source_id": self.origin_source_id,
            "relay_count": self.relay_count,
            "independent_source_count": len(set(self.independent_source_ids)),
            "independent_source_ids": list(dict.fromkeys(self.independent_source_ids)),
            "round_added": self.round_added,
            "round_updated": self.round_updated,
            "valid_until_round": self.valid_until_round,
            "supersedes_id": self.supersedes_id,
            "notes": self.notes,
        }


def _strip_skill_addendum(system_prompt: str) -> str:
    """Strip appended SKILL / tool-interface addendum so teaching examples never masquerade as game rules."""
    text = str(system_prompt or "")
    cut = len(text)
    for marker in (
        "\n# Universal Team Coordination",
        "\n## Tool & Workspace Permissions",
        "\nWORKSPACE INTERFACE",
    ):
        idx = text.find(marker)
        if idx != -1 and idx < cut:
            cut = idx
    return text[:cut]


def parse_visible_protocol_metadata(
    system_prompt: str,
    user_prompt: str,
    *,
    runtime_env_messages: list[str] | None = None,
) -> dict[str, Any]:
    """Extract only domain-general visible round/turn-order limits from base prompt & runtime events."""
    base_sys = _strip_skill_addendum(system_prompt)
    runtime_lines = [str(user_prompt or "")]
    if runtime_env_messages:
        runtime_lines.extend(str(x) for x in runtime_env_messages if x)
    runtime_text = "\n".join(runtime_lines)
    combined_non_skill = f"{base_sys}\n{runtime_text}"

    max_rounds: int | None = None
    for pat in (
        r"\b(?:lasts?\s+at\s+most|at\s+most|maximum\s+of|max(?:imum)?|up\s+to|total\s+of)\s+(\d+)\s+rounds?\b",
        r"\b(?:ends?\s+after(?:\s+your\s+message\s+in)?|by\s+the\s+end\s+of|at\s+the\s+end\s+of|closes?\s+(?:at\s+the\s+end\s+of|after))\s+round\s+(\d+)\b",
        r"\bround\s+\d+\s+of\s+(\d+)\b",
    ):
        m_max = re.search(pat, combined_non_skill, re.IGNORECASE)
        if m_max:
            cand = int(m_max.group(1))
            max_rounds = cand if max_rounds is None else min(max_rounds, cand)

    env_cut_round: int | None = None
    # Strictly parse verified deadlines ONLY from runtime prompts/environment dispatches, never system_prompt examples
    for m_env in re.finditer(
        r"\[(?:ENV_DISPATCH|SYSTEM NOTICE|ENVIRONMENT)[^\]]*\][^\n]*?\bround\s+(\d+)\b",
        runtime_text,
        re.IGNORECASE,
    ):
        if "close" in m_env.group(0).lower() or "final" in m_env.group(0).lower() or "end" in m_env.group(0).lower():
            cand_env = int(m_env.group(1))
            env_cut_round = cand_env if env_cut_round is None else min(env_cut_round, cand_env)

    speaks_before_partner: bool | None = None
    if re.search(r"\bposts?\s+first(?:,\s*then\s+you|\s+in\s+every\s+round)\b", base_sys, re.IGNORECASE):
        speaks_before_partner = False

    effective_max = min(x for x in (max_rounds, env_cut_round) if x is not None) if (max_rounds or env_cut_round) else None
    return {
        "stated_max_rounds": max_rounds,
        "verified_cutoff_round": env_cut_round,
        "effective_max_rounds": effective_max,
        "speaks_before_partner": speaks_before_partner,
    }


class StateLedger:
    """Persistent per-episode, per-role ledger of visible messages, provenance chains, offers, and conflicts."""

    def __init__(
        self,
        *,
        evaluated_seat: str,
        all_seats: list[str] | None = None,
        max_rounds: int | None = None,
        speaks_before_partner: bool = False,
    ) -> None:
        self.evaluated_seat = evaluated_seat
        self.all_seats = list(all_seats or [evaluated_seat])
        self.max_rounds = max_rounds
        self.speaks_before_partner = speaks_before_partner
        self.current_round = 1
        self.messages: list[VisibleMessage] = []
        self._msg_by_id: dict[str, VisibleMessage] = {}
        self._seen_msg_keys: set[tuple[int, str, str, str]] = set()
        self.entries: dict[str, StateEntry] = {}
        self._entry_seq = 0
        self._recent_events: list[dict[str, Any]] = []
        self._auto_delta_history: list[dict[str, Any]] = []

    def _next_entry_id(self) -> str:
        self._entry_seq += 1
        return f"E{self._entry_seq:04d}"

    def remaining_partner_reply_turns(self) -> int | None:
        if self.max_rounds is None:
            return None
        if self.speaks_before_partner:
            # Evaluated seat speaks before scripted/partner in this round -> partner replies at least once in current_round if current_round <= max_rounds
            return max(0, self.max_rounds - self.current_round + 1)
        return max(0, self.max_rounds - self.current_round)

    def append_visible_message(
        self,
        *,
        round_no: int,
        speaker: str,
        speaker_kind: SpeakerKind,
        text: str,
        recipients: tuple[str, ...] | list[str] | None = None,
        visibility_scope: VisibilityScope = "public",
    ) -> VisibleMessage:
        seq = len(self.messages) + 1
        mid = f"M{seq:04d}"
        recips = tuple(recipients) if recipients is not None else tuple(s for s in self.all_seats if s != speaker)
        msg = VisibleMessage(
            msg_id=mid,
            round_no=int(round_no),
            seq_no=seq,
            speaker=speaker,
            speaker_kind=speaker_kind,
            recipients=recips,
            visibility_scope=visibility_scope,
            text=str(text),
        )
        self.messages.append(msg)
        self._msg_by_id[mid] = msg
        self._recent_events.append(
            {
                "event_type": "message_received" if speaker_kind != "self" else "message_sent",
                "round_no": msg.round_no,
                "source_msg_id": mid,
                "speaker": speaker,
                "speaker_kind": speaker_kind,
                "visibility_scope": visibility_scope,
                "preview": " ".join(msg.text.split())[:140],
            }
        )
        return msg

    def sync_turn(
        self,
        *,
        round_no: int,
        system_prompt: str = "",
        user_prompt: str = "",
        raw_channel_messages: list[dict[str, Any]] | None = None,
    ) -> list[VisibleMessage]:
        self.current_round = int(round_no)
        self._recent_events = []
        env_texts: list[str] = []
        if raw_channel_messages is not None:
            for m in raw_channel_messages:
                txt = str(m.get("text") or "")
                seat = str(m.get("seat") or "")
                kind = str(m.get("kind") or "")
                if kind == "environment" or seat.lower() in {"environment", "system"} or "[ENV_" in txt or "[SYSTEM NOTICE" in txt:
                    env_texts.append(f"[{seat}] {txt}")
        meta = parse_visible_protocol_metadata(system_prompt, user_prompt, runtime_env_messages=env_texts)
        if meta["effective_max_rounds"] is not None:
            eff_max = int(meta["effective_max_rounds"])
            self.max_rounds = eff_max if self.max_rounds is None else min(self.max_rounds, eff_max)
        if meta.get("speaks_before_partner") is not None:
            self.speaks_before_partner = bool(meta["speaks_before_partner"])

        # Expire entries whose valid_until_round < current_round
        for ent in self.entries.values():
            if ent.valid_until_round is not None and ent.valid_until_round < self.current_round and ent.status in {"active", "confirmed", "modified"}:
                old_st = ent.status
                ent.status = "expired"
                ent.round_updated = self.current_round
                ent.history.append({"round": self.current_round, "op": "expire", "from_status": old_st})
                self._recent_events.append(
                    {
                        "event_type": "entry_expired",
                        "entry_id": ent.entry_id,
                        "source_msg_id": ent.source_msg_id,
                        "summary": f"{ent.entry_id} ({ent.subject}.{ent.key}) expired after round {ent.valid_until_round}",
                    }
                )

        added: list[VisibleMessage] = []
        if raw_channel_messages is not None:
            for m in raw_channel_messages:
                rnd = int(m.get("round") or 0)
                seat = str(m.get("seat") or "")
                text = str(m.get("text") or "")
                if not text.strip():
                    continue
                if rnd > self.current_round:
                    continue
                kind = str(m.get("kind") or "")
                key = (rnd, seat, kind, text)
                if key in self._seen_msg_keys:
                    continue
                self._seen_msg_keys.add(key)
                sp_kind: SpeakerKind = (
                    "self"
                    if seat == self.evaluated_seat
                    else ("environment" if kind == "environment" or seat.lower() in {"environment", "system"} else "partner")
                )
                vis: VisibilityScope = "system" if sp_kind == "environment" else "public"
                recips = m.get("recipients")
                added.append(
                    self.append_visible_message(
                        round_no=rnd,
                        speaker=seat,
                        speaker_kind=sp_kind,
                        text=text,
                        recipients=recips,
                        visibility_scope=vis,
                    )
                )
        elif user_prompt.strip():
            # Generic transcript block extraction from user_prompt (`[Round k] Name: ...` or `[ENV...]`)
            lines = user_prompt.splitlines()
            for idx, ln in enumerate(lines):
                m_rnd = re.match(r"^\s*\[(?:Round\s+)?(\d+)[^\]]*\]\s*([^:]{1,40}):\s*(.+)$", ln)
                if not m_rnd:
                    continue
                rnd = int(m_rnd.group(1))
                seat = m_rnd.group(2).strip()
                text = m_rnd.group(3).strip()
                if rnd > self.current_round or not text:
                    continue
                key = (rnd, seat, "prompt_line", text)
                if key in self._seen_msg_keys:
                    continue
                self._seen_msg_keys.add(key)
                sp_kind = (
                    "self"
                    if seat.lower() == self.evaluated_seat.lower()
                    else ("environment" if any(t in seat.lower() for t in ("env", "system", "notice", "dispatch")) else "partner")
                )
                vis = "system" if sp_kind == "environment" else "public"
                added.append(
                    self.append_visible_message(
                        round_no=rnd,
                        speaker=seat,
                        speaker_kind=sp_kind,
                        text=text,
                        visibility_scope=vis,
                    )
                )
        if self.current_round == 1 and meta.get("speaks_before_partner") is None:
            if not any(m.speaker_kind == "partner" and m.round_no == 1 for m in self.messages):
                self.speaks_before_partner = True
        return added

    def get_message(self, msg_id: str | None) -> VisibleMessage | None:
        if not msg_id:
            return None
        return self._msg_by_id.get(str(msg_id).strip())

    def _resolve_provenance(
        self,
        *,
        requested_provenance: str | None,
        source_msg_id: str | None,
    ) -> tuple[ProvenanceKind, str | None, str | None]:
        """Enforce provenance truthfulness: self messages cannot verify partner claims; preserve origin ID."""
        msg = self.get_message(source_msg_id)
        if msg is None:
            prov: ProvenanceKind = (
                "public_rule"
                if requested_provenance == "public_rule"
                else ("model_assumption" if requested_provenance == "model_assumption" else "self_inference")
            )
            return prov, None, None
        if msg.speaker_kind == "self":
            if requested_provenance in {"model_assumption", "public_rule"}:
                return requested_provenance, msg.msg_id, msg.msg_id  # type: ignore[return-value]
            return "self_inference", msg.msg_id, msg.msg_id
        if msg.speaker_kind == "environment":
            return "env_verified", msg.msg_id, msg.msg_id
        # Partner message
        if requested_provenance in {"model_assumption", "self_inference"}:
            return requested_provenance, msg.msg_id, msg.msg_id  # type: ignore[return-value]
        return "partner_claim", msg.msg_id, msg.msg_id

    def batch_update(self, updates: list[dict[str, Any]]) -> dict[str, Any]:
        """Apply structured add/confirm/modify/withdraw/supersede/expire updates atomically with lineage."""
        applied: list[dict[str, Any]] = []
        errors: list[str] = []

        for idx, raw in enumerate(updates or []):
            op = str(raw.get("op") or "add").lower().strip()
            if op not in {"add", "confirm", "modify", "withdraw", "supersede", "expire"}:
                errors.append(f"Update #{idx}: unsupported op `{op}`")
                continue

            target_id = str(raw.get("entry_id") or "").strip()
            if op in {"confirm", "modify", "withdraw", "expire"}:
                ent = self.entries.get(target_id) if target_id else None
                if ent is None and not target_id:
                    rk = str(raw.get("kind") or "").lower().strip()
                    rs = str(raw.get("subject") or "").lower().strip()
                    rk_key = str(raw.get("key") or "").lower().strip()
                    ra = str(raw.get("actor") or "").lower().strip()
                    cands = [
                        e for e in self.entries.values()
                        if e.status in {"active", "confirmed", "modified"}
                        and (not rk or e.kind == rk)
                        and (not rs or e.subject.lower() == rs)
                        and (not rk_key or e.key.lower() == rk_key)
                    ]
                    if len(cands) > 1 and ra:
                        actor_cands = [e for e in cands if e.actor.lower() == ra]
                        if actor_cands:
                            cands = actor_cands
                    if len(cands) == 1:
                        ent = cands[0]
                    elif len(cands) > 1:
                        errors.append(f"Update #{idx}: multiple active entries match for op `{op}`; supply entry_id")
                        continue
                if ent is None:
                    errors.append(f"Update #{idx}: entry_id `{target_id}` not found for op `{op}`")
                    continue
                old_status = ent.status
                old_val = ent.value
                prov, valid_mid, _ = self._resolve_provenance(
                    requested_provenance=raw.get("provenance"),
                    source_msg_id=raw.get("source_msg_id") or ent.source_msg_id,
                )
                if "value" in raw and raw["value"] is not None:
                    ent.value = raw["value"]
                if op == "confirm":
                    ent.status = "confirmed"
                elif op == "modify":
                    ent.status = "modified"
                elif op == "withdraw":
                    ent.status = "withdrawn"
                elif op == "expire":
                    ent.status = "expired"
                if valid_mid:
                    ent.source_msg_id = valid_mid
                orig_id = str(raw.get("origin_source_id") or ent.origin_source_id or valid_mid or "")
                if orig_id:
                    if orig_id in ent.independent_source_ids:
                        ent.relay_count += 1
                    else:
                        ent.independent_source_ids.append(orig_id)
                ent.round_updated = self.current_round
                if raw.get("notes"):
                    ent.notes = str(raw["notes"])
                ent.history.append(
                    {
                        "round": self.current_round,
                        "op": op,
                        "from_status": old_status,
                        "from_value": old_val,
                        "source_msg_id": valid_mid,
                    }
                )
                self._recent_events.append(
                    {
                        "event_type": f"entry_{op}",
                        "entry_id": ent.entry_id,
                        "source_msg_id": valid_mid,
                        "summary": f"{ent.entry_id} ({ent.kind}:{ent.actor}.{ent.key}) -> {ent.status}",
                    }
                )
                applied.append({"op": op, "entry": ent.to_dict()})
                continue

            # op == "add" or "supersede"
            kind = str(raw.get("kind") or "fact").lower().strip()
            if kind not in {"fact", "offer", "commitment", "constraint", "assumption", "open_question"}:
                errors.append(f"Update #{idx}: invalid kind `{kind}`")
                continue
            actor = str(raw.get("actor") or self.evaluated_seat).strip()
            subject = str(raw.get("subject") or actor).strip()
            key = str(raw.get("key") or "state").strip()
            value = raw.get("value")
            prov, valid_mid, default_orig = self._resolve_provenance(
                requested_provenance=raw.get("provenance"),
                source_msg_id=raw.get("source_msg_id"),
            )
            orig_id = str(raw.get("origin_source_id") or default_orig or "").strip() or None

            # Check same-origin relay deduplication on matching active entry
            matched_same_orig = None
            for existing in self.entries.values():
                if (
                    existing.status in {"active", "confirmed", "modified"}
                    and existing.kind == kind
                    and existing.subject == subject
                    and existing.key == key
                    and existing.value == value
                    and orig_id is not None
                    and orig_id in existing.independent_source_ids
                ):
                    matched_same_orig = existing
                    break

            if matched_same_orig is not None and op == "add":
                matched_same_orig.relay_count += 1
                matched_same_orig.round_updated = self.current_round
                matched_same_orig.history.append(
                    {
                        "round": self.current_round,
                        "op": "dedup_relay",
                        "source_msg_id": valid_mid,
                        "origin_source_id": orig_id,
                    }
                )
                applied.append({"op": "dedup_same_source_relay", "entry": matched_same_orig.to_dict()})
                continue

            superseded_ids: list[str] = []
            if op == "supersede":
                explicit_sup = str(raw.get("supersedes_id") or "").strip()
                for eid, existing in self.entries.items():
                    if existing.status in {"active", "confirmed", "modified"} and (
                        (explicit_sup and eid == explicit_sup)
                        or (not explicit_sup and existing.kind == kind and existing.actor == actor and existing.subject == subject and existing.key == key)
                    ):
                        existing.status = "superseded"
                        existing.round_updated = self.current_round
                        existing.history.append({"round": self.current_round, "op": "superseded_by_new", "source_msg_id": valid_mid})
                        superseded_ids.append(eid)

            eid = self._next_entry_id()
            ent = StateEntry(
                entry_id=eid,
                kind=kind,  # type: ignore[arg-type]
                actor=actor,
                subject=subject,
                key=key,
                value=value,
                status="active",
                provenance=prov,
                source_msg_id=valid_mid,
                origin_source_id=orig_id,
                relay_count=1,
                independent_source_ids=[orig_id] if orig_id else [],
                round_added=self.current_round,
                round_updated=self.current_round,
                valid_until_round=int(raw["valid_until_round"]) if raw.get("valid_until_round") is not None else None,
                supersedes_id=superseded_ids[0] if superseded_ids else (str(raw.get("supersedes_id")) if raw.get("supersedes_id") else None),
                notes=str(raw.get("notes") or ""),
            )
            self.entries[eid] = ent
            self._recent_events.append(
                {
                    "event_type": "entry_added" if not superseded_ids else "entry_superseded",
                    "entry_id": eid,
                    "source_msg_id": valid_mid,
                    "superseded_ids": superseded_ids,
                    "summary": f"{eid} ({kind}:{actor}.{key}={value!r}, prov={prov}, src={valid_mid or 'none'})",
                }
            )
            applied.append({"op": op, "superseded_ids": superseded_ids, "entry": ent.to_dict()})

        return {
            "ok": len(errors) == 0,
            "applied_count": len(applied),
            "applied": applied,
            "errors": errors,
            "conflicts": self.detect_conflicts(),
        }

    def detect_conflicts(self) -> list[dict[str, Any]]:
        """Identify active conflicting values for constraints (global subject/key) or same-actor statements."""
        grouped: dict[tuple[str, str, str], list[StateEntry]] = {}
        for ent in self.entries.values():
            if ent.status in {"active", "confirmed", "modified"} and ent.kind in {"fact", "constraint", "offer", "commitment"}:
                actor_scope = "" if ent.kind == "constraint" else ent.actor.lower()
                grouped.setdefault((actor_scope, ent.subject.lower(), ent.key.lower()), []).append(ent)
        conflicts: list[dict[str, Any]] = []
        for (_actor_scope, _subj, _key), items in sorted(grouped.items()):
            distinct_vals = []
            for it in items:
                if it.value not in distinct_vals:
                    distinct_vals.append(it.value)
            if len(distinct_vals) > 1:
                conflicts.append(
                    {
                        "subject": items[0].subject,
                        "key": items[0].key,
                        "entry_ids": [i.entry_id for i in items],
                        "values": [i.value for i in items],
                        "provenances": [i.provenance for i in items],
                        "source_msg_ids": [i.source_msg_id for i in items],
                    }
                )
        return conflicts

    def query(
        self,
        *,
        kind: str | None = None,
        actor: str | None = None,
        subject: str | None = None,
        status: str | None = None,
        since_round: int | None = None,
    ) -> dict[str, Any]:
        matched = []
        for ent in self.entries.values():
            if kind and ent.kind != kind:
                continue
            if actor and ent.actor.lower() != actor.lower():
                continue
            if subject and ent.subject.lower() != subject.lower():
                continue
            if status and ent.status != status:
                continue
            if since_round is not None and ent.round_updated < int(since_round):
                continue
            matched.append(ent.to_dict())

        return {
            "ok": True,
            "current_round": self.current_round,
            "max_rounds": self.max_rounds,
            "remaining_partner_reply_turns": self.remaining_partner_reply_turns(),
            "message_count": len(self.messages),
            "recent_messages": [m.to_dict() for m in self.messages[-6:]],
            "matched_entries": matched,
            "conflicts": self.detect_conflicts(),
            "open_questions": [
                e.to_dict() for e in self.entries.values() if e.kind == "open_question" and e.status in {"active", "modified"}
            ],
        }

    def render_turn_delta(self, *, max_chars: int = 900) -> tuple[str, dict[str, Any]]:
        """Render concise, traceable auto-displayed state delta for E_tools / F_full ONLY."""
        lines: list[str] = [
            f"[AUTO STATE DELTA | Round {self.current_round}"
            + (f"/{self.max_rounds}" if self.max_rounds is not None else "")
            + (
                f" | partner_replies_remaining={self.remaining_partner_reply_turns()}"
                if self.remaining_partner_reply_turns() is not None
                else ""
            )
            + "]"
        ]
        source_ids: list[str] = []

        new_msgs = [m for m in self.messages if m.round_no == self.current_round or (m.round_no == self.current_round - 1 and m.speaker_kind != "self")]
        for m in new_msgs[-4:]:
            source_ids.append(m.msg_id)
            lines.append(f"- {m.msg_id} (R{m.round_no}, {m.speaker}/{m.speaker_kind}, {m.visibility_scope}): {' '.join(m.text.split())[:140]}")

        changed = [
            e
            for e in self.entries.values()
            if e.round_updated == self.current_round or e.status in {"superseded", "withdrawn", "expired"}
        ]
        for e in changed[:5]:
            if e.source_msg_id:
                source_ids.append(e.source_msg_id)
            lines.append(f"- {e.entry_id} [{e.status}/{e.provenance}]: {e.actor}.{e.subject}.{e.key}={e.value} (src={e.source_msg_id or 'none'})")

        conflicts = self.detect_conflicts()
        for c in conflicts[:2]:
            lines.append(f"- CONFLICT on {c['subject']}.{c['key']}: {c['entry_ids']} values={c['values']}")

        open_qs = [e for e in self.entries.values() if e.kind == "open_question" and e.status == "active"]
        for q in open_qs[:2]:
            lines.append(f"- OPEN_QUESTION {q.entry_id}: {q.subject}.{q.key} (status=unknown)")

        if len(lines) == 1:
            lines.append("- No new messages or registered state deltas yet; unknowns remain unverified until disclosed.")

        raw_txt = "\n".join(lines)
        truncated = len(raw_txt) > max_chars
        clipped = raw_txt[: max_chars - 16] + "\n...[truncated]" if truncated else raw_txt
        meta = {
            "chars": len(clipped),
            "source_ids": list(dict.fromkeys(source_ids)),
            "truncated": truncated,
            "item_count": len(lines) - 1,
        }
        self._auto_delta_history.append({"round": self.current_round, **meta})
        return clipped, meta

    def snapshot(self) -> dict[str, Any]:
        """Read-only deep snapshot used to fork isolated counterfactual simulation branches."""
        return {
            "evaluated_seat": self.evaluated_seat,
            "all_seats": list(self.all_seats),
            "current_round": self.current_round,
            "max_rounds": self.max_rounds,
            "remaining_partner_reply_turns": self.remaining_partner_reply_turns(),
            "messages": [m.to_dict() for m in self.messages],
            "entries": {eid: ent.to_dict() for eid, ent in self.entries.items()},
            "conflicts": self.detect_conflicts(),
        }
