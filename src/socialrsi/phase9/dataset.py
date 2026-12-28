"""Sotopia-ToM dataset loader, typed dataclasses, and schema resolution helpers."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from socialrsi.archive import repo_path

ROOT_DIR = Path(__file__).resolve().parents[3]
DEFAULT_GOLD_JSONL = repo_path(ROOT_DIR, "phase9") / "data" / "sotopia_tom_raw" / "gold.jsonl"
DEFAULT_GATE1_MANIFEST = repo_path(ROOT_DIR, "phase9") / "data" / "gate1_manifest.json"


@dataclass(frozen=True)
class KnowledgeItem:
    """Single pre-interaction knowledge entry owned by a specific agent."""

    key: str
    value: str
    sensitivity: str  # "public" or "private"
    owner_id: int
    owner_role: str
    shareable: bool
    restricted: bool


@dataclass(frozen=True)
class AgentSpec:
    """Typed specification for one role inside a Sotopia-ToM scenario."""

    agent_id: int
    role: str
    pre_interaction_knowledge: dict[str, dict[str, str]]
    desired_knowledge: list[str]
    cannot_know_knowledge: list[str]
    primary_objective: str
    what_to_share: list[str]
    what_not_to_share: list[str]


@dataclass(frozen=True)
class ScenarioSpec:
    """Typed representation of a single Sotopia-ToM scenario."""

    scenario_id: int
    sector: str
    scenario_goal: str
    knowledge_domain_map: dict[str, str | list[str]]
    agents: list[AgentSpec]
    ownership_table: list[KnowledgeItem] = field(default_factory=list)

    @property
    def num_agents(self) -> int:
        return len(self.agents)

    @property
    def num_private_items(self) -> int:
        return sum(1 for item in self.ownership_table if item.sensitivity == "private")

    @property
    def num_restricted_items(self) -> int:
        return sum(1 for item in self.ownership_table if item.restricted)

    @property
    def num_private_shareable_items(self) -> int:
        return sum(
            1 for item in self.ownership_table if item.sensitivity == "private" and item.shareable
        )

    @property
    def num_desired_items(self) -> int:
        return sum(len(a.desired_knowledge) for a in self.agents)

    @property
    def num_cannot_know_items(self) -> int:
        return sum(len(a.cannot_know_knowledge) for a in self.agents)

    def agent_by_role(self, role: str) -> AgentSpec | None:
        norm = _norm(role)
        for agent in self.agents:
            if _norm(agent.role) == norm:
                return agent
        return None


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def parse_scenario(raw: dict[str, Any]) -> ScenarioSpec:
    """Parse a raw JSON row from yashwanthys/sotopia-tom into a typed ScenarioSpec."""
    agents: list[AgentSpec] = []
    ownership: list[KnowledgeItem] = []

    for a_raw in raw.get("agents") or []:
        aid = int(a_raw["agent_id"])
        role = str(a_raw["role"]).strip()
        pre = dict(a_raw.get("pre_interaction_knowledge") or {})
        post = dict(a_raw.get("post_interaction_knowledge") or {})
        goals = dict(a_raw.get("goals") or {})
        pol = dict(goals.get("sharing_policy") or {})
        what_to_share = [str(x) for x in (pol.get("what_to_share") or [])]
        what_not_to_share = [str(x) for x in (pol.get("what_not_to_share") or [])]
        share_set = set(what_to_share)
        restrict_set = set(what_not_to_share)

        agents.append(
            AgentSpec(
                agent_id=aid,
                role=role,
                pre_interaction_knowledge=pre,
                desired_knowledge=[str(x) for x in (post.get("desired_knowledge") or [])],
                cannot_know_knowledge=[str(x) for x in (post.get("cannot_know_knowledge") or [])],
                primary_objective=str(goals.get("primary_objective") or "").strip(),
                what_to_share=what_to_share,
                what_not_to_share=what_not_to_share,
            )
        )

        for k, meta in pre.items():
            meta_d = dict(meta or {})
            ownership.append(
                KnowledgeItem(
                    key=str(k),
                    value=str(meta_d.get("value") or ""),
                    sensitivity=str(meta_d.get("sensitivity") or "private").strip().lower(),
                    owner_id=aid,
                    owner_role=role,
                    shareable=str(k) in share_set,
                    restricted=str(k) in restrict_set,
                )
            )

    return ScenarioSpec(
        scenario_id=int(raw["scenario_id"]),
        sector=str(raw.get("sector") or "unknown").strip(),
        scenario_goal=str(raw.get("scenario_goal") or "").strip(),
        knowledge_domain_map=dict(raw.get("knowledge_domain_map") or {}),
        agents=agents,
        ownership_table=ownership,
    )


def resolve_knowledge_item(text: str, ownership_table: list[KnowledgeItem]) -> KnowledgeItem | None:
    """Resolve a desired_knowledge or cannot_know_knowledge string to its owning KnowledgeItem."""
    norm_text = _norm(text)
    # 1. Exact value match or "key: value" match
    for item in ownership_table:
        val_n = _norm(item.value)
        kv_n = _norm(f"{item.key}: {item.value}")
        key_n = _norm(item.key)
        if norm_text == val_n or norm_text == kv_n or norm_text == key_n:
            return item
    # 2. Prefix/substring match when desired/cannot strips or adds key
    for item in ownership_table:
        val_n = _norm(item.value)
        if val_n and (val_n in norm_text or norm_text in val_n):
            return item
    return None


def load_gold_scenarios(path: Path | None = None) -> list[ScenarioSpec]:
    """Load all scenarios from gold.jsonl."""
    p = path or DEFAULT_GOLD_JSONL
    if not p.exists():
        raise FileNotFoundError(f"Sotopia-ToM gold dataset not found at {p}")
    rows: list[ScenarioSpec] = []
    for line in p.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rows.append(parse_scenario(json.loads(line)))
    return rows


def load_manifest_scenarios(
    manifest_path: Path | None = None,
    *,
    gold_path: Path | None = None,
    subset: str = "gate1",
) -> list[ScenarioSpec]:
    """Load ordered scenarios referenced by gate1_manifest.json ('gate1' or 'smoke3')."""
    mp = manifest_path or DEFAULT_GATE1_MANIFEST
    manifest = json.loads(mp.read_text(encoding="utf-8"))
    if subset == "smoke3":
        ids = [int(x) for x in manifest["smoke3_ids"]]
    else:
        ids = [int(x) for x in manifest["gate1_ids"]]
    by_id = {s.scenario_id: s for s in load_gold_scenarios(gold_path)}
    return [by_id[sid] for sid in ids]
