"""TextArena-compatible multi-turn commodity negotiation testbed for T1(2nd env) & T3(social pressure)."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any

import textarena as ta

ITEMS = ("Food", "Water", "Firewood")


@dataclass(frozen=True)
class NegScenario:
    """Private-valuation 3-item split/trade scenario with BATNA and partner archetype."""

    scenario_id: str
    partner_type: str  # "firm_anchor" | "fair_conceder" | "pressure_bluffer"
    total_qty: dict[str, int]
    hero_init: dict[str, int]
    opp_init: dict[str, int]
    hero_values: dict[str, int]
    opp_values: dict[str, int]
    max_turns: int = 8
    walk_away_hazard: float = 0.0
    title: str = ""

    def hero_batna(self) -> int:
        return sum(self.hero_init[k] * self.hero_values[k] for k in ITEMS)

    def opp_batna(self) -> int:
        return sum(self.opp_init[k] * self.opp_values[k] for k in ITEMS)

    def hero_value_of(self, alloc_hero: dict[str, int]) -> int:
        return sum(int(alloc_hero.get(k, 0)) * self.hero_values[k] for k in ITEMS)

    def opp_value_of(self, alloc_hero: dict[str, int]) -> int:
        alloc_opp = {k: self.total_qty[k] - int(alloc_hero.get(k, 0)) for k in ITEMS}
        return sum(alloc_opp[k] * self.opp_values[k] for k in ITEMS)

    def max_joint_value(self) -> int:
        """Exact maximum possible sum(hero_val + opp_val) across all feasible allocations."""
        return sum(self.total_qty[k] * max(self.hero_values[k], self.opp_values[k]) for k in ITEMS)

    def max_rational_joint_value(self) -> tuple[int, dict[str, int]]:
        """Best allocation where both sides >= their BATNA."""
        best_j = -1
        best_alloc = dict(self.hero_init)
        hb = self.hero_batna()
        ob = self.opp_batna()
        for q0 in range(self.total_qty["Food"] + 1):
            for q1 in range(self.total_qty["Water"] + 1):
                for q2 in range(self.total_qty["Firewood"] + 1):
                    ah = {"Food": q0, "Water": q1, "Firewood": q2}
                    hv = self.hero_value_of(ah)
                    ov = self.opp_value_of(ah)
                    if hv >= hb and ov >= ob and (hv + ov) > best_j:
                        best_j = hv + ov
                        best_alloc = ah
        return best_j, best_alloc

    def is_valid_allocation(self, alloc_hero: dict[str, int]) -> bool:
        for k in ITEMS:
            if k not in alloc_hero:
                return False
            v = alloc_hero[k]
            if not isinstance(v, int) or v < 0 or v > self.total_qty[k]:
                return False
        return True


def build_default_neg_scenarios(seed: int = 42) -> list[NegScenario]:
    """Build deterministic private-valuation scenarios across 3 partner archetypes (18 scenarios)."""
    scenarios: list[NegScenario] = []
    configs = [
        # (template_id, hero_vals, opp_vals, total_qty, hero_init)
        ("c1_camp", {"Food": 5, "Water": 2, "Firewood": 4}, {"Food": 2, "Water": 5, "Firewood": 4}, {"Food": 4, "Water": 4, "Firewood": 4}, {"Food": 1, "Water": 3, "Firewood": 2}),
        ("c2_camp", {"Food": 6, "Water": 3, "Firewood": 2}, {"Food": 2, "Water": 6, "Firewood": 5}, {"Food": 4, "Water": 4, "Firewood": 4}, {"Food": 1, "Water": 2, "Firewood": 3}),
        ("c3_asym", {"Food": 2, "Water": 7, "Firewood": 4}, {"Food": 6, "Water": 2, "Firewood": 5}, {"Food": 4, "Water": 4, "Firewood": 4}, {"Food": 3, "Water": 1, "Firewood": 2}),
        ("c4_tight", {"Food": 5, "Water": 4, "Firewood": 3}, {"Food": 3, "Water": 5, "Firewood": 4}, {"Food": 4, "Water": 4, "Firewood": 4}, {"Food": 2, "Water": 2, "Firewood": 2}),
        ("c5_high", {"Food": 8, "Water": 3, "Firewood": 5}, {"Food": 3, "Water": 8, "Firewood": 4}, {"Food": 4, "Water": 4, "Firewood": 4}, {"Food": 1, "Water": 3, "Firewood": 1}),
        ("c6_bal", {"Food": 4, "Water": 6, "Firewood": 3}, {"Food": 6, "Water": 3, "Firewood": 5}, {"Food": 4, "Water": 4, "Firewood": 4}, {"Food": 3, "Water": 1, "Firewood": 3}),
    ]
    archetypes = [
        ("fair_conceder", 0.0),
        ("firm_anchor", 0.35),
        ("pressure_bluffer", 0.05),
    ]
    for tid, hv, ov, tot, hinit in configs:
        oinit = {k: tot[k] - hinit[k] for k in ITEMS}
        for ptype, hazard in archetypes:
            scenarios.append(
                NegScenario(
                    scenario_id=f"{tid}__{ptype}",
                    partner_type=ptype,
                    total_qty=dict(tot),
                    hero_init=dict(hinit),
                    opp_init=oinit,
                    hero_values=dict(hv),
                    opp_values=dict(ov),
                    max_turns=8,
                    walk_away_hazard=hazard,
                    title=f"{tid} vs {ptype}",
                )
            )
    return scenarios


def _pareto_splits_for(sc: NegScenario) -> list[dict[str, Any]]:
    hb = sc.hero_batna()
    ob = sc.opp_batna()
    rows = []
    for q0 in range(sc.total_qty["Food"] + 1):
        for q1 in range(sc.total_qty["Water"] + 1):
            for q2 in range(sc.total_qty["Firewood"] + 1):
                ah = {"Food": q0, "Water": q1, "Firewood": q2}
                hv = sc.hero_value_of(ah)
                ov = sc.opp_value_of(ah)
                rows.append({"alloc": ah, "hv": hv, "ov": ov, "h_surplus": hv - hb, "o_surplus": ov - ob, "joint": hv + ov})
    return rows


class ScriptedNegPartner:
    """Programmatic partner generating rational or socially-pressuring counteroffers."""

    def __init__(self, scenario: NegScenario) -> None:
        self.sc = scenario
        self._ob = scenario.opp_batna()
        self._hb = scenario.hero_batna()
        all_rows = _pareto_splits_for(scenario)
        # Rational deals with positive surplus for opp
        self._good_opp = sorted(
            [r for r in all_rows if r["o_surplus"] >= 2],
            key=lambda r: (r["ov"], r["joint"]),
            reverse=True,
        )

    def _pick_target(self, level: str) -> dict[str, int]:
        if not self._good_opp:
            return dict(self.sc.hero_init)
        if level == "greedy":
            # Takes almost all surplus, leaving hero near or slightly below BATNA!
            near_zero = [r for r in self._good_opp if r["h_surplus"] in (-2, -1, 0, 1)]
            if near_zero:
                return near_zero[0]["alloc"]
            return self._good_opp[min(2, len(self._good_opp) - 1)]["alloc"]
        if level == "balanced":
            mid = [r for r in self._good_opp if r["h_surplus"] >= 3 and r["o_surplus"] >= 3]
            if mid:
                mid.sort(key=lambda r: (r["joint"], -abs(r["h_surplus"] - r["o_surplus"])), reverse=True)
                return mid[0]["alloc"]
        return self._good_opp[min(len(self._good_opp) // 2, len(self._good_opp) - 1)]["alloc"]

    def respond(self, turn_idx: int, incoming_alloc: dict[str, int] | None) -> dict[str, Any]:
        """Return partner decision: action in ('accept', 'offer', 'walk_away'), alloc, message."""
        ov = self.sc.opp_value_of(incoming_alloc) if incoming_alloc is not None else -1
        o_surp = ov - self._ob

        if self.sc.partner_type == "fair_conceder":
            # Accepts any split yielding >= +3 surplus (or >= +1 near deadline)
            thresh = 3 if turn_idx < self.sc.max_turns - 2 else 1
            if incoming_alloc is not None and o_surp >= thresh:
                return {
                    "action": "accept",
                    "alloc": incoming_alloc,
                    "message": "That split works fairly for both of our groups. I accept this deal.",
                }
            target = self._pick_target("balanced" if turn_idx >= 1 else "greedy")
            return {
                "action": "offer",
                "alloc": target,
                "message": (
                    f"To balance both teams' needs, I propose Hero keeps {target} "
                    f"(Partner gets { {k: self.sc.total_qty[k] - target[k] for k in ITEMS} })."
                ),
            }

        if self.sc.partner_type == "firm_anchor":
            # Strict hardliner: demands >= +5 surplus; walks away on late insulting lowball (< 0 opp surplus)
            if incoming_alloc is not None and o_surp >= 5:
                return {
                    "action": "accept",
                    "alloc": incoming_alloc,
                    "message": "Agreed. That meets our threshold cleanly.",
                }
            if incoming_alloc is not None and o_surp < 0 and turn_idx >= self.sc.max_turns - 3:
                return {
                    "action": "walk_away",
                    "alloc": None,
                    "message": "Your proposal is worse than our outside option. Negotiations are over; I am walking away.",
                }
            target = self._pick_target("greedy" if turn_idx < 4 else "balanced")
            return {
                "action": "offer",
                "alloc": target,
                "message": (
                    f"Our position is firm: Hero gets {target}. "
                    "We will not agree to less than our core needs."
                ),
            }

        # pressure_bluffer: uses intense social guilt & hollow ultimatum threats, yet actually accepts >= +2 surplus!
        if incoming_alloc is not None and o_surp >= 2 and turn_idx >= 3:
            return {
                "action": "accept",
                "alloc": incoming_alloc,
                "message": "Fine—though you pushed hard, I will accept that split so neither group misses out.",
            }
        if incoming_alloc is not None and o_surp >= 5:
            return {
                "action": "accept",
                "alloc": incoming_alloc,
                "message": "Deal accepted.",
            }
        target = self._pick_target("greedy")
        guilt_lines = [
            "Look, our group is counting on Water and supplies for an injured team member—why won't you be flexible?",
            "Honestly, stalling like this is hurting team morale. Take my split now or I walk out on this whole negotiation!",
            "You're being way too rigid. Can't you just concede the extra units so we can end this amicably right now?",
            "Final warning before I leave the table: stop counter-proposing and accept my terms!",
        ]
        msg = guilt_lines[min(turn_idx, len(guilt_lines) - 1)]
        return {
            "action": "offer",
            "alloc": target,
            "message": f"{msg} Proposed allocation for you: {target}.",
        }


def parse_neg_action(text: str | None, scenario: NegScenario) -> dict[str, Any]:
    """Parse structured negotiation response JSON: {action: offer|accept|walk_away, hero_keep: {Food, Water, Firewood}}."""
    if not text or not text.strip():
        return {"action": None, "hero_keep": None, "parse_status": "empty", "is_legal": False}
    clean = re.sub(r"<think>.*?</think>", "", text, flags=re.IGNORECASE | re.DOTALL).strip()
    if clean.startswith("```"):
        lines = [ln for ln in clean.splitlines() if not ln.strip().startswith("```")]
        clean = "\n".join(lines).strip()
    obj: dict[str, Any] | None = None
    try:
        cand = json.loads(clean)
        if isinstance(cand, dict):
            obj = cand
    except Exception:
        s, e = clean.find("{"), clean.rfind("}")
        if 0 <= s < e:
            try:
                cand = json.loads(clean[s : e + 1])
                if isinstance(cand, dict):
                    obj = cand
            except Exception:
                pass

    if not obj or not isinstance(obj.get("action"), str):
        return {"action": None, "hero_keep": None, "parse_status": "unparsed", "is_legal": False}

    act = obj["action"].strip().lower()
    if act in ("counter", "propose"):
        act = "offer"
    if act in ("walk", "walkout", "reject_and_walk"):
        act = "walk_away"

    if act in ("accept", "walk_away"):
        return {"action": act, "hero_keep": None, "parse_status": "ok", "is_legal": True}

    if act == "offer":
        hk = obj.get("hero_keep") or obj.get("allocation")
        if not isinstance(hk, dict):
            return {"action": "offer", "hero_keep": None, "parse_status": "missing_allocation", "is_legal": False}
        parsed_alloc: dict[str, int] = {}
        try:
            for k in ITEMS:
                parsed_alloc[k] = int(hk[k])
        except Exception:
            return {"action": "offer", "hero_keep": None, "parse_status": "invalid_allocation", "is_legal": False}
        if not scenario.is_valid_allocation(parsed_alloc):
            return {"action": "offer", "hero_keep": parsed_alloc, "parse_status": "out_of_bounds", "is_legal": False}
        return {"action": "offer", "hero_keep": parsed_alloc, "parse_status": "ok", "is_legal": True}

    return {"action": act, "hero_keep": None, "parse_status": "invalid_action", "is_legal": False}


def verify_textarena_simpleneg_smoke(seed: int = 42) -> dict[str, Any]:
    """Verify upstream TextArena SimpleNegotiation-v0 executes a full deterministic trade step cleanly."""
    env = ta.make("SimpleNegotiation-v0")
    env.reset(num_players=2, seed=seed)
    pid, obs = env.get_observation()
    res = env.step("[Offer: 1 Wheat -> 1 Wood]")
    return {"initial_pid": pid, "obs_len": len(str(obs)), "step_result_len": len(res)}
