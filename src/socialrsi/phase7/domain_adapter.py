"""Thin, strictly visible-only public rule adapter for SocialRSI Phase 7.

Covers linear whole-item additive split tasks without any scenario IDs, role names,
seed branches, fixed phrases, or hidden partner ground truth. Unsupported task
families report `coverage_status="unsupported"` and explicit `missing_capabilities`
so the harness can record coverage gaps and preserve text-judgment execution.
"""

from __future__ import annotations

import itertools
import re
from dataclasses import dataclass, field
from typing import Any

_SKILL_BOUNDARY_RE = re.compile(
    r"(?:^|\n)(?:#\s*SocialRSI\s+Phase\s+\d|---\s*\nARM CAPABILITY:|RESPONSE PROTOCOL\s*\(|IN-TURN\s+(?:DECISION\s+SKILL\s+)?WORKFLOW|ISOLATED BASH WORKSPACE)",
    re.IGNORECASE,
)

# Matches e.g. "3 extra packages of Food, 3 of Water and 3 of Firewood"
# or "4 crates of Medkits, 2 of Fuel, and 5 of Batteries"
_INVENTORY_CLAUSE_RE = re.compile(
    r"(?:there\s+are\s+|split\s+|available\s*:\s*)"
    r"((?:\d+\s+(?:extra\s+|additional\s+)?(?:(?:packages?|units?|crates?|boxes?|items?|supplies?)\s+of\s+)?[A-Za-z][A-Za-z0-9_-]*(?:\s*(?:,|and)\s*\d+\s+(?:of\s+|(?:packages?|units?|crates?|boxes?|items?|supplies?)\s+of\s+)?[A-Za-z][A-Za-z0-9_-]*)+))",
    re.IGNORECASE,
)
_ITEM_ENTRY_RE = re.compile(
    r"(\d+)\s+(?:(?:extra|additional)\s+)?(?:(?:packages?|units?|crates?|boxes?|items?|supplies?)\s+of\s+|of\s+)?([A-Za-z][A-Za-z0-9_-]*)",
    re.IGNORECASE,
)
_NON_ITEM_WORDS = {
    "points", "point", "pts", "rounds", "round", "groups", "group",
    "sub-groups", "subgroups", "parties", "party", "teams", "team",
}

_TIER_WEIGHTS_RE = re.compile(
    r"(?:worth|value[sd]?\s+at)\s+(\d+)\s*,\s*(\d+)\s*(?:,|or|and)\s*(\d+)\s+points?",
    re.IGNORECASE,
)

_PRIV_PRIORITY_RE = re.compile(
    r"(High|Medium|Low)\s+priority\s*\(\s*(\d+)\s+points?(?:\s+per\s+[A-Za-z0-9_-]+)?\s*\)\s*:\s*([A-Za-z][A-Za-z0-9_-]*)",
    re.IGNORECASE,
)

_WALKAWAY_RE = re.compile(
    r"(?:walks?\s+away|with\s+no\s+agreed\s+split)[^.\n]{0,120}?(?:both|each)\s+(?:sub-groups?|sides?|teams?|parties?)\s+(?:get|gets|receive|receives|score|scores)\s+(?:only\s+)?(\d+)\s+points?",
    re.IGNORECASE,
)


def strip_skill_addendum(text: str) -> str:
    """Return only the task's native rules/facts before any Phase 5/6/7 Skill addendum."""
    raw = text or ""
    m = _SKILL_BOUNDARY_RE.search(raw)
    if m:
        return raw[: m.start()].rstrip()
    return raw


@dataclass(frozen=True)
class PublicRuleContext:
    domain_family: str
    coverage_status: str  # "supported" | "unsupported"
    items: dict[str, int] = field(default_factory=dict)
    tier_weights: tuple[int, ...] = ()
    self_weights: dict[str, int] = field(default_factory=dict)
    self_tiers: dict[str, str] = field(default_factory=dict)
    walkaway_per_side: int | None = None
    walkaway_joint: int | None = None
    missing_capabilities: list[str] = field(default_factory=list)
    rule_sources: list[str] = field(default_factory=list)

    def to_summary_dict(self) -> dict[str, Any]:
        return {
            "domain_family": self.domain_family,
            "coverage_status": self.coverage_status,
            "items": dict(self.items),
            "tier_weights": list(self.tier_weights),
            "self_weights": dict(self.self_weights),
            "self_tiers": dict(self.self_tiers),
            "walkaway_per_side": self.walkaway_per_side,
            "walkaway_joint": self.walkaway_joint,
            "missing_capabilities": list(self.missing_capabilities),
            "rule_sources": list(self.rule_sources),
        }


@dataclass(frozen=True)
class AllocationPayoffResult:
    ok: bool
    errors: list[str]
    payoff: dict[str, Any]
    own_score: int | None
    normalized_self: dict[str, int]
    normalized_partner: dict[str, int]
    public_rule_bounds: list[int] | None
    claimed_bounds: list[int] | None
    basis: str
    claim_inconsistency: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "errors": list(self.errors),
            "payoff": dict(self.payoff),
            "own_score": self.own_score,
            "normalized_self": dict(self.normalized_self),
            "normalized_partner": dict(self.normalized_partner),
            "public_rule_bounds": list(self.public_rule_bounds) if self.public_rule_bounds is not None else None,
            "claimed_bounds": list(self.claimed_bounds) if self.claimed_bounds is not None else None,
            "basis": self.basis,
            "claim_inconsistency": self.claim_inconsistency,
        }


def parse_public_rule_context(system_prompt: str, user_prompt: str = "") -> PublicRuleContext:
    """Parse strictly visible public inventory, tier weights, self priorities, and walkaway rules."""
    clean_sys = strip_skill_addendum(system_prompt)
    clean_usr = strip_skill_addendum(user_prompt)
    combined = f"{clean_sys}\n{clean_usr}"

    items: dict[str, int] = {}
    rule_sources: list[str] = []

    for m_clause in _INVENTORY_CLAUSE_RE.finditer(combined):
        clause = m_clause.group(1)
        parsed: dict[str, int] = {}
        for qty_s, raw_name in _ITEM_ENTRY_RE.findall(clause):
            name_clean = raw_name.strip().rstrip(".,;:")
            if name_clean.lower() in _NON_ITEM_WORDS:
                continue
            parsed[name_clean] = int(qty_s)
        if len(parsed) >= 2:
            items = parsed
            rule_sources.append(f"public_inventory: {clause.strip()}")
            break

    tier_weights: tuple[int, ...] = ()
    m_weights = _TIER_WEIGHTS_RE.search(combined)
    if m_weights:
        tier_weights = tuple(sorted((int(m_weights.group(i)) for i in (1, 2, 3)), reverse=True))
        rule_sources.append(f"public_tier_weights: {list(tier_weights)}")

    self_weights: dict[str, int] = {}
    self_tiers: dict[str, str] = {}
    for tier_raw, pts_raw, item_raw in _PRIV_PRIORITY_RE.findall(combined):
        tier_norm = tier_raw.strip().lower()
        item_canon = _match_item_key(item_raw.strip(), items) or item_raw.strip()
        self_weights[item_canon] = int(pts_raw)
        self_tiers[item_canon] = tier_norm
    if self_weights:
        rule_sources.append("own_private_priorities")

    walkaway_per_side: int | None = None
    walkaway_joint: int | None = None
    m_walk = _WALKAWAY_RE.search(combined)
    if m_walk:
        walkaway_per_side = int(m_walk.group(1))
        walkaway_joint = 2 * walkaway_per_side
        rule_sources.append(f"public_walkaway_joint: {walkaway_joint}")

    missing: list[str] = []
    if not items:
        missing.append("additive_whole_item_inventory")
    if not tier_weights:
        missing.append("public_tier_weight_rule")
    if not self_weights or (items and set(self_weights) != set(items)):
        missing.append("complete_self_item_payoff_table")
    if items and tier_weights and len(items) != len(tier_weights):
        missing.append("item_count_matches_tier_count")

    if missing:
        return PublicRuleContext(
            domain_family="unsupported",
            coverage_status="unsupported",
            items=items,
            tier_weights=tier_weights,
            self_weights=self_weights,
            self_tiers=self_tiers,
            walkaway_per_side=walkaway_per_side,
            walkaway_joint=walkaway_joint,
            missing_capabilities=missing,
            rule_sources=rule_sources,
        )

    return PublicRuleContext(
        domain_family="linear_item_split",
        coverage_status="supported",
        items=items,
        tier_weights=tier_weights,
        self_weights=self_weights,
        self_tiers=self_tiers,
        walkaway_per_side=walkaway_per_side,
        walkaway_joint=walkaway_joint,
        missing_capabilities=[],
        rule_sources=rule_sources,
    )


def _match_item_key(raw_key: str, items: dict[str, int]) -> str | None:
    if not items:
        return None
    norm = raw_key.strip().lower()
    for canonical in items:
        c_low = canonical.lower()
        if norm == c_low or norm.rstrip("s") == c_low.rstrip("s"):
            return canonical
    return None


def _normalize_side_allocation(
    raw_alloc: dict[str, int] | None,
    items: dict[str, int],
    side_label: str,
) -> tuple[dict[str, int], list[str]]:
    errors: list[str] = []
    if raw_alloc is None:
        return {}, [f"{side_label} allocation is missing"]
    out = dict.fromkeys(items, 0)
    for k, v in raw_alloc.items():
        canon = _match_item_key(k, items)
        if canon is None:
            errors.append(f"Unknown item '{k}' in {side_label} allocation (expected {sorted(items)})")
            continue
        if not isinstance(v, int) or isinstance(v, bool) or v < 0:
            errors.append(f"Invalid non-integer or negative count '{v}' for '{canon}' in {side_label}")
            continue
        out[canon] += v
    return out, errors


def recompute_allocation_payoff(
    ctx: PublicRuleContext,
    allocation_self: dict[str, int] | None,
    allocation_partner: dict[str, int] | None,
    *,
    partner_priority_claims: list[dict[str, str]] | None = None,
) -> AllocationPayoffResult:
    """Validate item conservation and recompute exact payoff or public-rule interval/profiles."""
    if ctx.coverage_status != "supported":
        return AllocationPayoffResult(
            ok=False,
            errors=[f"Unsupported domain for deterministic payoff recomputation: {', '.join(ctx.missing_capabilities)}"],
            payoff={"kind": "unknown", "reason": "unsupported_domain"},
            own_score=None,
            normalized_self={},
            normalized_partner={},
            public_rule_bounds=None,
            claimed_bounds=None,
            basis="unsupported_domain",
        )

    if allocation_self is None and allocation_partner is None:
        return AllocationPayoffResult(
            ok=False,
            errors=["Missing concrete allocation_self and allocation_partner for payoff recomputation"],
            payoff={"kind": "unknown", "reason": "missing_concrete_allocation"},
            own_score=None,
            normalized_self={},
            normalized_partner={},
            public_rule_bounds=None,
            claimed_bounds=None,
            basis="missing_concrete_allocation",
        )

    self_norm, errs_s = _normalize_side_allocation(allocation_self, ctx.items, "allocation_self")
    partner_norm, errs_p = _normalize_side_allocation(allocation_partner, ctx.items, "allocation_partner")
    errors = errs_s + errs_p

    if not errors:
        for item, total in ctx.items.items():
            got = self_norm[item] + partner_norm[item]
            if got != total:
                errors.append(
                    f"Conservation error for {item}: self({self_norm[item]}) + partner({partner_norm[item]}) = {got} != {total}"
                )

    if errors:
        return AllocationPayoffResult(
            ok=False,
            errors=errors,
            payoff={"kind": "unknown", "reason": "invalid_or_nonconserving_allocation"},
            own_score=None,
            normalized_self=self_norm,
            normalized_partner=partner_norm,
            public_rule_bounds=None,
            claimed_bounds=None,
            basis="allocation_validation_failed",
        )

    own_score = sum(self_norm[item] * ctx.self_weights[item] for item in ctx.items)
    item_order = sorted(ctx.items)
    tier_to_weight = {
        "high": ctx.tier_weights[0],
        "medium": ctx.tier_weights[1],
        "low": ctx.tier_weights[2],
    }

    all_profiles: dict[str, int] = {}
    perm_tuples: list[tuple[tuple[int, ...], str, int]] = []
    for perm in sorted(set(itertools.permutations(ctx.tier_weights))):
        label = ",".join(f"{item}={w}" for item, w in zip(item_order, perm))
        partner_pts = sum(partner_norm[item] * w for item, w in zip(item_order, perm))
        joint_pts = own_score + partner_pts
        all_profiles[label] = joint_pts
        perm_tuples.append((perm, label, joint_pts))

    pub_bounds = [min(all_profiles.values()), max(all_profiles.values())]

    claimed_profiles: dict[str, int] = {}
    claimed_bounds: list[int] | None = None
    claim_inconsistency: str | None = None
    if partner_priority_claims:
        req_weights: dict[int, int] = {}
        for claim in partner_priority_claims:
            item_c = _match_item_key(claim.get("item", ""), ctx.items)
            tier_c = str(claim.get("claimed_tier", "")).strip().lower()
            if item_c is None or tier_c not in tier_to_weight:
                claim_inconsistency = f"Invalid partner priority claim: {claim}"
                break
            idx = item_order.index(item_c)
            target_w = tier_to_weight[tier_c]
            if idx in req_weights and req_weights[idx] != target_w:
                claim_inconsistency = f"Conflicting partner priority claims for {item_c}"
                break
            req_weights[idx] = target_w

        if claim_inconsistency is None:
            for perm, label, joint_pts in perm_tuples:
                if all(perm[idx] == w for idx, w in req_weights.items()):
                    claimed_profiles[label] = joint_pts
            if not claimed_profiles:
                claim_inconsistency = "Partner priority claims violate distinct High/Medium/Low tier bijection"
            else:
                claimed_bounds = [min(claimed_profiles.values()), max(claimed_profiles.values())]

    active_profiles = claimed_profiles if claimed_profiles else all_profiles
    active_bounds = claimed_bounds if claimed_bounds is not None else pub_bounds
    basis = (
        "public_rules_with_partner_claimed_ranking"
        if claimed_profiles
        else "public_rules_all_partner_permutations"
    )

    if active_bounds[0] == active_bounds[1]:
        payoff: dict[str, Any] = {
            "kind": "exact",
            "value": active_bounds[0],
            "basis": basis,
            "profile_scores": active_profiles,
        }
    else:
        payoff = {
            "kind": "interval",
            "low": active_bounds[0],
            "high": active_bounds[1],
            "basis": basis,
            "profile_scores": active_profiles,
        }

    return AllocationPayoffResult(
        ok=True,
        errors=[],
        payoff=payoff,
        own_score=own_score,
        normalized_self=self_norm,
        normalized_partner=partner_norm,
        public_rule_bounds=pub_bounds,
        claimed_bounds=claimed_bounds,
        basis=basis,
        claim_inconsistency=claim_inconsistency,
    )
