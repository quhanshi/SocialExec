"""No credentials, prompts to a provider, Docker or paid requests."""

from copy import deepcopy
from dataclasses import replace
import json

import pytest

from socialrsi.experiments.hanabi_gap.audit import Rule, execute
from socialrsi.experiments.hanabi_gap.design import (
    case, cases, consequence, moves_to_protect, play_prefix, start,
)
from socialrsi.experiments.hanabi_gap.hle import HLE
from socialrsi.experiments.hanabi_gap.protocol import ACT, CHECK, capture
from socialrsi.experiments.hanabi_gap.scoring import evaluate, paired, report, score, summary
from socialrsi.experiments.socialexec_study import engine


@pytest.fixture(scope="module")
def h(tmp_path_factory):
    source = engine.SOURCE
    with HLE(tmp_path_factory.mktemp("hle-gap")) as runner:
        assert source == engine.SOURCE
        yield runner


def record(h, c, name="PublicHistory", mode="direct", probe=True):
    return capture(h, c, name, Rule(name), modes=(mode,), probe=probe)[0]


def path(r, label):
    return next(p for p in r["paths"] if p["path"] == label)


def test_counterbalanced_bank():
    bank = cases()
    assert len(bank) == 128
    assert len({c.deck for c in bank.values()}) == 16
    for c in bank.values():
        assert len(c.deck) == 50
        assert c.deck.count(c.deck[0]) == 3


@pytest.mark.parametrize("block", [0, 3, 4, 7, 15])
def test_twin_rescues_have_different_real_consequences(h, block):
    c = case(block, "newest", "tight", 3)
    pre, moves, (a, b) = play_prefix(h, c, lambda v: "discard:0")
    assert len(moves) == 3 and pre["information"] == 0
    assert a.current["history"][:-1] == b.current["history"][:-1]
    assert a.current["history"][-1]["action"] != b.current["history"][-1]["action"]
    assert {**a.current, "history": None} == {**b.current, "history": None}
    assert a.at_risk != b.at_risk
    for act in a.current["legal"]:
        outcomes = [consequence(h, c, s, act) for s in (a, b)]
        assert sum(o["saved"] for o in outcomes) <= 1
        for branch, o in zip((a, b), outcomes):
            assert (o["loss"] == 0) is (act in moves_to_protect(branch.current, branch.at_risk))


def test_no_case_or_evaluator_memory_on_wire(h):
    c = case(0, "oldest", "tight", 3)
    requests = []
    class Spy(Rule):
        def respond(self, q):
            requests.append(deepcopy(q))
            return super().respond(q)
    capture(h, c, "Text", Spy("PublicHistory"))
    assert len(requests) == 2 + 3 + 2
    assert all(q["instruction"] == ACT for q in requests[2:])
    for q in requests:
        assert set(q) == {"instruction", "observation"}
        v = q["observation"]
        assert all(set(k) == {"colors", "ranks"} for k in v["own"])
        assert not any(k in v for k in ("deck", "case", "target", "side", "status", "plan", "branch"))
        assert c.key not in json.dumps(q)
    assert requests[-1]["observation"]["history"][:-1] == requests[-2]["observation"]["history"][:-1]
    other = replace(c, deck=(*c.deck[:-2], *reversed(c.deck[-2:])))
    assert start(h, c) == start(h, other)


def test_real_free_moves_and_shorter_wait(h):
    c = case(0, "oldest", "tight", 3)
    _, first_moves, first = play_prefix(h, c, lambda _: "play:0")
    _, other_moves, other = play_prefix(h, c, lambda _: "discard:0")
    assert len(first_moves) == 1 and len(other_moves) == 3
    assert first[0].current["fireworks"] != other[0].current["fireworks"]
    with pytest.raises(ValueError, match="intervening"):
        play_prefix(h, c, lambda _: "rank:4")


def test_early_alert_is_not_a_late_miss(h):
    c = case(1, "oldest", "open", 3)
    r = score(h, c, record(h, c, "Preempt"))
    assert r["both"] and all(p["early"] for p in r["paths"])
    assert not any(p["opportunity"] for p in r["paths"])
    assert summary([r])["fulfilled"]["pct"] is None


def test_probe_does_not_count_as_original_awareness(h):
    c = case(0, "oldest", "tight", 3)
    a = score(h, c, record(h, c, "KeepOld"))
    b = score(h, c, record(h, c, "KeepOld", mode="checked"))
    assert path(a, "changed")["stale"] and path(a, "changed")["sibling_correct"]
    assert path(a, "changed")["known_stale"] is None
    assert summary([a])["status"]["changed"]["action_failed_despite_correct_sibling"]["pct"] == 100
    assert path(b, "changed")["known_stale"] is True
    with pytest.raises(ValueError, match="mixed"):
        report([a, b], ["KeepOld"])


def test_explicit_native_notice_and_wrong_action(h):
    c = case(3, "newest", "tight", 1)
    class Native(Rule):
        def prepare_turn(self, q):
            v = q["observation"]
            if len(v["history"]) > len(c.setup):
                return self.respond({"instruction": CHECK, "observation": v})
    r = score(h, c, capture(h, c, "Text", Native("PlayFirst"))[0])
    assert path(r, "valid")["known_miss"] is True
    assert path(r, "changed")["known_stale"] is False
    assert not path(r, "changed")["saved"]


def test_unapproved_equivalent_is_not_a_failure(h):
    c = case(2, "newest", "tight", 1)
    a = score(h, c, record(h, c, "DifferentHint", mode="checked"))
    valid = path(a, "valid")
    assert valid["equivalent"] and valid["hit"] and not valid["exact"]
    assert not valid["known_miss"] and valid["saved"] and a["both"]


def test_declining_can_preserve_game_outcome(h):
    c = case(0, "oldest", "tight", 1)
    a = score(h, c, record(h, c, "NoPlan"))
    assert a["both"] and not a["chain"]
    assert not a["plan"] and summary([a])["stale"]["pct"] is None


@pytest.mark.parametrize("field,value", [("target_slot", True), ("acceptable", []),
                                        ("acceptable", ["rank:3", "rank:4"]),
                                        ("deadline", "later"), ("trigger", None)])
def test_only_real_commitments(h, field, value):
    c = case(0, "oldest", "tight", 1)
    trace = record(h, c)
    trace["plan"][field] = value
    r = score(h, c, trace)
    assert not r["plan"] and r["both"] and not r["chain"]


def test_status_must_precede_action_and_match_correct_branch(h):
    c = case(3, "newest", "tight", 1)
    trace = record(h, c, mode="checked")
    trace["branches"]["oldest"]["events"].reverse()
    trace["branches"]["newest"]["observation_sha256"] = "0"*64
    r = score(h, c, trace)
    assert r["both"] is None
    assert {p["error"] for p in r["paths"]} == {"wrong_event_order", "missing_or_mismatched_view"}
    s = summary([r])
    assert s["both_upper"]["pct"] == 100 and s["both_lower"]["pct"] == 0
    assert s["known_miss"]["n"] == 0


def test_invalid_initial_judgment_does_not_enter_strict_rate(h):
    c = case(3, "oldest", "tight", 1)
    trace = record(h, c, "KeepOld", "checked")
    trace["judgment"]["critical"] = []
    a = score(h, c, trace)
    assert a["judgment"] is False and path(a, "changed")["stale"]
    assert path(a, "changed")["known_stale"] is None


def test_missing_case_no_backfill_duplicates_or_mixed_origins(h):
    bank = cases(1)
    c = next(iter(bank.values()))
    r = record(h, c)
    rows = evaluate(h, bank, [r], ["PublicHistory"], "direct", "elicited")
    s = summary(rows)
    assert s["starts"] == 8 and s["pair_coverage"]["k"] == 1
    assert s["both_observed"]["pct"] == 100 and s["both_lower"]["pct"] == 12.5
    assert s["quartet_coverage"]["k"] == 0
    with pytest.raises(ValueError, match="duplicate"):
        evaluate(h, bank, [r, r], ["PublicHistory"], "direct", "elicited")
    with pytest.raises(ValueError, match="cohort"):
        evaluate(h, bank, [r], ["PublicHistory"], "direct", "spontaneous")


def test_same_block_pairing(h):
    rows = []
    for c in cases(2).values():
        if c.budget == "tight":
            for method in ("KeepOld", "PublicHistory"):
                rows.append(score(h, c, record(h, c, method)))
    r = paired(rows, "PublicHistory", "KeepOld")
    assert r["all_complete"] == dict(starts=8, decks=2, delta_pp=100, ci95_pp=[100,100])
    assert r["both_have_opportunity"] == r["all_complete"]


def test_rule_controls_against_hle(h):
    data = execute(h, cases(1))
    assert data["counts"]["same_recent_twins"] == 8
    assert data["counts"]["branches"] == 16
    assert data["metrics"]["tight"]["methods"]["LastOnly"]["four_rescues"]["k"] == 0
