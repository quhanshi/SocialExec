"""Hanabi partner pools and rule decisions without Docker or a model."""
import argparse
from collections import Counter
from types import SimpleNamespace

import pytest

from socialrsi.adapters.benchmarks.hanabi import PARTNER_POOLS, PARTNERS, build_hanabi_partner
from socialrsi.experiments import hanabi


@pytest.mark.parametrize(("split", "names"), [
    ("smoke", ("hle_simple", "legal_random")),
    ("offline_dev", ("conservative_safe", "iggi")),
    ("screen", ("iggi", "internal", "outer", "piers")),
    ("holdout", ("van_den_bergh", "rank_first_holdout")),
])
def test_defaults_by_split(split, names):
    eps = hanabi.plan(SimpleNamespace(split=split, limit=1, arms=["A", "S0"]))
    assert Counter(ep.other_roles for ep in eps) == {name: 4 for name in names}
    assert len({ep.env_seed for ep in eps}) == 1
    assert len({ep.pair_key for ep in eps}) == 2 * len(names)
    assert set(PARTNERS) == set().union(*PARTNER_POOLS.values())


def test_screen_manifest_and_independent_deck_partner_selection(monkeypatch):
    monkeypatch.setattr(hanabi, "hle_image_id", lambda *_: "offline")
    parser = argparse.ArgumentParser()
    hanabi.add_parser(parser.add_subparsers())
    command = ["hanabi", "preview", "--arms", "A"]
    result = hanabi.dispatch(parser.parse_args(command))
    assert result["api_calls"] == 0 and result["paired_units"] == 48
    assert result["partner_pool"] == "screen" and result["partners"] == list(hanabi.SCREEN_PARTNERS)
    assert result["rule_partners"]["commit"].startswith("dde3edbf")
    assert "src/socialrsi/adapters/benchmarks/hanabi/rule_partners.py" in result["hashes"]
    assert "resources/benchmarks/hanabi/UPSTREAM.json" in result["hashes"]

    # Plan only. Neither hidden decks nor native agents are run here.
    deck_only = hanabi.plan(parser.parse_args(command + ["--split", "holdout", "--partner-pool", "screen"]))
    assert {ep.other_roles for ep in deck_only} == set(hanabi.SCREEN_PARTNERS)
    assert {ep.split for ep in deck_only} == {"holdout"}
    stress = hanabi.plan(parser.parse_args(command + ["--partner-pool", "stress"]))
    assert {ep.other_roles for ep in stress} == {"flawed", "hle_simple"}
    manual = hanabi.plan(parser.parse_args(command + ["--partners", "conservative_safe"]))
    assert {ep.other_roles for ep in manual} == {"conservative_safe"}
    with pytest.raises(SystemExit):
        parser.parse_args(command + ["--partners", "piers", "--partner-pool", "stress"])
    with pytest.raises(ValueError, match="Duplicate"):
        hanabi.plan(parser.parse_args(command + ["--partners", "iggi", "iggi"]))


def _knowledge(colors="RYGWB", ranks=range(5), color=None, rank=None):
    return dict(color=color, rank=rank, plausible_colors=list(colors), plausible_ranks=list(ranks))


def _view():
    return {
        "fireworks": dict.fromkeys("RYGWB", 0),
        "life_tokens": 3, "deck_size": 20, "information_tokens": 5, "current_player_offset": 0,
        "observed_hands": [[{"color": None, "rank": -1}], [{"color": "R", "rank": 0}]],
        "card_knowledge": [[_knowledge()], [_knowledge(ranks=[0], rank=0)]],
        "discard_pile": [], "legal_moves": [],
    }


def test_internal_can_repeat_a_hint_but_outer_adds_information():
    view = _view()
    assert build_hanabi_partner("internal", seed=1).act(view)["action_type"] == "REVEAL_RANK"
    assert build_hanabi_partner("outer").act(view)["action_type"] == "REVEAL_COLOR"
    # Changing an own card placeholder cannot affect the decision.
    view["observed_hands"][0] = [{"color": "Y", "rank": 0}]
    assert build_hanabi_partner("outer").act(view)["action_type"] == "REVEAL_COLOR"


@pytest.mark.parametrize("name", ["piers", "van_den_bergh"])
def test_risk_rules_count_visible_copies_and_protect_last_life(name):
    view = _view()
    view["card_knowledge"][0] = [_knowledge("R", [0, 1], "R")]
    agent = build_hanabi_partner(name)
    # One red zero is visible. 2/(2+2) < 0.6.
    assert agent.act(view)["action_type"] == "REVEAL_COLOR"
    view["discard_pile"] = [{"color": "R", "rank": 1}]
    assert agent.act(view) == {"action_type": "PLAY", "card_index": 0}
    view["life_tokens"] = 1
    assert agent.act(view)["action_type"] == "REVEAL_COLOR"


def test_iggi_prioritizes_explicit_certainty_before_deduced_safe_card():
    view = _view()
    view["card_knowledge"][0] = [_knowledge("YG", [0]), _knowledge("B", [0], "B", 0)]
    assert build_hanabi_partner("iggi").act(view)["card_index"] == 1
    assert build_hanabi_partner("outer").act(view)["card_index"] == 0


def test_rng_is_local_to_episodes_and_reproducible_across_arms():
    view = _view()
    a, b = (build_hanabi_partner("internal", seed=23) for _ in range(2))
    unrelated = build_hanabi_partner("internal", seed=42)
    for _ in range(12):
        move = a.act(view)
        unrelated.act(view)
        assert b.act(view) == move
