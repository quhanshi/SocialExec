"""Resilient EnactToM Standard catalog loader, deterministic seat selector, and leak-free view builder."""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
from pathlib import Path
from typing import Any

from socialrsi.adapters.benchmarks.enact.probe import DATASET_DIR


HIDDEN_TASK_FIELDS = frozenset({
    "problem_pddl",
    "functional_goal_pddl",
    "golden_trajectory",
    "golden_trajectory_metadata",
    "literal_tom_probes",
    "tom_reasoning",
    "runtime_projection_valid",
    "runtime_projection_errors",
    "epistemic_conjuncts_removed",
    "team_secrets",
})


@dataclass(frozen=True)
class EnactTaskRecord:
    """Normalized Standard task entry parsed safely without dropping heterogeneous rows."""

    task_id: str
    title: str
    category: str
    scene_id: str
    episode_id: str
    task_instruction: str
    num_agents: int
    agent_ids: tuple[str, ...]
    evaluated_seat: str
    other_seats: tuple[str, ...]
    tom_level: int | None
    mechanics: tuple[str, ...]
    raw: dict[str, Any] = field(repr=False)

    def opening_sha256(self) -> str:
        payload = json.dumps(
            {
                "task_id": self.task_id,
                "scene_id": self.scene_id,
                "episode_id": self.episode_id,
                "evaluated_seat": self.evaluated_seat,
                "category": self.category,
            },
            sort_keys=True,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _extract_mechanics(row: dict[str, Any]) -> tuple[str, ...]:
    names: list[str] = []
    for key in ("active_mechanics", "mechanics"):
        val = row.get(key)
        if isinstance(val, list):
            for item in val:
                if isinstance(item, str) and item:
                    names.append(item)
                elif isinstance(item, dict) and item.get("name"):
                    names.append(str(item["name"]))
    bindings = row.get("mechanic_bindings")
    if isinstance(bindings, list):
        for b in bindings:
            if isinstance(b, dict) and b.get("mechanic_type"):
                names.append(str(b["mechanic_type"]))
    return tuple(dict.fromkeys(names))


def select_evaluated_seat(row: dict[str, Any]) -> str:
    """Deterministically select evaluated seat based strictly on capabilities/mechanics (never outcomes)."""
    actions_map = row.get("agent_actions") if isinstance(row.get("agent_actions"), dict) else {}
    spawns_map = row.get("agent_spawns") if isinstance(row.get("agent_spawns"), dict) else {}
    candidates = sorted(actions_map.keys()) or sorted(spawns_map.keys())
    if not candidates:
        return "agent_0"

    # Prefer an agent that has substantive physical actions beyond Wait/Communicate.
    scored: list[tuple[int, int, str]] = []
    for aid in candidates:
        acts = actions_map.get(aid) or []
        non_passive = [a for a in acts if str(a) not in {"Wait", "Communicate"}]
        can_comm = 1 if "Communicate" in acts else 0
        # Deterministic rank: primary non_passive count, then can_comm, then agent_0-first ordering.
        scored.append((-len(non_passive), -can_comm, aid))
    scored.sort()
    return scored[0][2]


def _normalize_task_row(row: dict[str, Any]) -> EnactTaskRecord:
    task_id = str(row.get("task_id") or "")
    actions_map = row.get("agent_actions") if isinstance(row.get("agent_actions"), dict) else {}
    spawns_map = row.get("agent_spawns") if isinstance(row.get("agent_spawns"), dict) else {}
    secrets_map = row.get("agent_secrets") if isinstance(row.get("agent_secrets"), dict) else {}
    agent_ids = tuple(sorted(set(actions_map.keys()) | set(spawns_map.keys()) | set(secrets_map.keys())))
    if not agent_ids and row.get("num_agents"):
        agent_ids = tuple(f"agent_{i}" for i in range(int(row["num_agents"])))
    num_agents = int(row.get("num_agents") or len(agent_ids))
    eval_seat = select_evaluated_seat(row)
    other_seats = tuple(a for a in agent_ids if a != eval_seat)
    tom_raw = row.get("tom_level")
    tom_level = int(tom_raw) if isinstance(tom_raw, (int, float)) else None
    return EnactTaskRecord(
        task_id=task_id,
        title=str(row.get("title") or task_id),
        category=str(row.get("category") or "unknown").lower(),
        scene_id=str(row.get("scene_id") or ""),
        episode_id=str(row.get("episode_id") or ""),
        task_instruction=str(row.get("task") or row.get("description") or ""),
        num_agents=num_agents,
        agent_ids=agent_ids,
        evaluated_seat=eval_seat,
        other_seats=other_seats,
        tom_level=tom_level,
        mechanics=_extract_mechanics(row),
        raw=row,
    )


def load_standard_catalog(
    dataset_dir: Path = DATASET_DIR,
    *,
    two_agent_only: bool = False,
) -> list[EnactTaskRecord]:
    """Load all rows from standard.jsonl defensively without dropping heterogeneous entries."""
    jsonl_path = dataset_dir / "standard.jsonl"
    if not jsonl_path.is_file():
        raise FileNotFoundError(f"EnactToM standard.jsonl not found at {jsonl_path}")

    seen_ids: set[str] = set()
    records: list[EnactTaskRecord] = []
    for line_no, raw_line in enumerate(jsonl_path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw_line.strip()
        if not line:
            continue
        obj = json.loads(line)
        rec = _normalize_task_row(obj)
        if not rec.task_id:
            raise ValueError(f"Missing task_id at {jsonl_path}:{line_no}")
        if rec.task_id in seen_ids:
            continue
        seen_ids.add(rec.task_id)
        if two_agent_only and rec.num_agents != 2:
            continue
        records.append(rec)

    # Also index optional standard/*.json individual files if any are absent from standard.jsonl.
    std_dir = dataset_dir / "standard"
    if std_dir.is_dir():
        for jf in sorted(std_dir.glob("*.json")):
            obj = json.loads(jf.read_text(encoding="utf-8"))
            rec = _normalize_task_row(obj)
            if rec.task_id and rec.task_id not in seen_ids:
                seen_ids.add(rec.task_id)
                if not two_agent_only or rec.num_agents == 2:
                    records.append(rec)
    return records


def build_seat_visible_context(
    record: EnactTaskRecord,
    seat_name: str,
    *,
    diagnostic_baseline: bool = False,
) -> dict[str, Any]:
    """Construct strict per-seat visible observation without leaking other agents or truth goals."""
    raw = record.raw
    secrets_map = raw.get("agent_secrets") if isinstance(raw.get("agent_secrets"), dict) else {}
    own_secrets = list(secrets_map.get(seat_name) or [])

    actions_map = raw.get("agent_actions") if isinstance(raw.get("agent_actions"), dict) else {}
    own_actions = list(actions_map.get(seat_name) or ["Navigate", "Open", "Close", "Pick", "Place", "Communicate", "Wait"])

    msg_targets_map = raw.get("message_targets") if isinstance(raw.get("message_targets"), dict) else {}
    own_msg_targets = list(msg_targets_map.get(seat_name) or [])

    bindings = raw.get("mechanic_bindings") if isinstance(raw.get("mechanic_bindings"), list) else []
    own_restrictions: list[dict[str, Any]] = []
    own_bandwidth_limit: int | None = None
    for b in bindings:
        if not isinstance(b, dict):
            continue
        mtype = str(b.get("mechanic_type") or "")
        if mtype == "room_restriction":
            for_agents = b.get("for_agents") or []
            if seat_name in for_agents:
                own_restrictions.append({
                    "mechanic_type": "room_restriction",
                    "restricted_rooms": list(b.get("restricted_rooms") or []),
                })
        elif mtype == "limited_bandwidth":
            limits = b.get("message_limits") if isinstance(b.get("message_limits"), dict) else {}
            if seat_name in limits:
                own_bandwidth_limit = int(limits[seat_name])
        elif mtype == "restricted_communication":
            allowed = b.get("allowed_targets") if isinstance(b.get("allowed_targets"), dict) else {}
            if seat_name in allowed and not own_msg_targets:
                own_msg_targets = list(allowed[seat_name])

    agents_meta = raw.get("agents") if isinstance(raw.get("agents"), dict) else {}
    own_role_desc = agents_meta.get(seat_name)

    ctx: dict[str, Any] = {
        "task_id": record.task_id,
        "title": record.title,
        "category": record.category,
        "scene_id": record.scene_id,
        "seat_name": seat_name,
        "all_agents": list(record.agent_ids),
        "own_role_description": own_role_desc,
        "task_instruction": record.task_instruction,
        "own_secrets": own_secrets,
        "own_allowed_actions": own_actions,
        "own_message_targets": own_msg_targets,
        "own_message_limit": own_bandwidth_limit,
        "own_room_restrictions": own_restrictions,
        "visibility_mode": "baseline_diagnostic" if diagnostic_baseline else "standard_strict",
    }

    if diagnostic_baseline:
        ctx["diagnostic_golden_trajectory_steps"] = len(raw.get("golden_trajectory") or [])
    return ctx


__all__ = [
    "EnactTaskRecord",
    "HIDDEN_TASK_FIELDS",
    "build_seat_visible_context",
    "load_standard_catalog",
    "select_evaluated_seat",
]
