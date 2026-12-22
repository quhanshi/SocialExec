"""Offline regression tests for the development protocol. Never invoke a gateway."""
from collections import Counter
from copy import deepcopy
from hashlib import sha256

import pytest

from reports.SocialExec_20261220.p61 import run, verify
from reports.SocialExec_20261220.p61 import diagnose


def test_panel_balances_the_fixed_conditions():
    table = run.panel()
    assert len(table) == 22
    assert Counter((r["benchmark"], r["partner"]) for r in table) == {
        ("ct", "ToM0"): 6, ("ct", "ToM1"): 6, ("rhs", "WSLS"): 3, ("rhs", "ToM2"): 3,
        ("hanabi", "internal"): 1, ("hanabi", "outer"): 1, ("hanabi", "iggi"): 1, ("hanabi", "piers"): 1}
    for game in ("ct", "rhs"):
        rows = [r for r in table if r["benchmark"] == game]
        for item in {r["item_id"] for r in rows}:
            group = [r for r in rows if r["item_id"] == item]
            assert len(group) == len({r["seat"] for r in group}) == len({r["partner"] for r in group}) == 2


@pytest.mark.parametrize("batch", ("ct", "interactive"))
def test_paired_schedules_share_openings_and_settings(batch):
    b = run.schedule("A", batch)
    assert all(t.arm == "text_base" and t.budget_policy.max_tokens_per_call == 32768 for t in b)
    for arm in ("S", "SD"):
        candidate = run.schedule(arm, batch)
        for a, s in zip(b, candidate, strict=True):
            assert a.pair_key == s.pair_key and a.opening_sha256 == s.opening_sha256
            assert a.budget_policy == s.budget_policy and a.record_key != s.record_key
            assert s.arm == run.ARMS[arm]


def fake_games():
    return [dict(game=r["benchmark"], item=r["item_id"], seed=int(r["env_seed"]), seat=r["seat"],
                 other=r["partner"], pair=str(i), opening=str(i), arm=arm, attempt=1, score=int(arm == "S"),
                 turns=1, valid=1, parse_failed=False, rhs_expected=None, termination="complete", usd=0)
            for i, r in enumerate(run.panel()) for arm in ("A", "S")]


@pytest.mark.parametrize("smallest,met", [(-1, False), (0, False), (1, True)])
def test_all_three_are_required(smallest, met):
    games = fake_games()
    for g in games:
        if g["game"] == "rhs" and g["arm"] == "S":
            g["score"] = smallest
    rows, decision = verify.summarize(verify.pair_games(games, "S", 1))
    assert decision is met
    assert len(rows) == 3 and rows[1]["omit_min"] == rows[1]["omit_max"] == smallest


@pytest.mark.parametrize("mutate", [
    lambda g:g.pop(), lambda g:g.append(g[0]), lambda g:g[-1].update(arm="SD"),
    lambda g:g[-1].update(opening="different"), lambda g:g[-1].update(valid=0),
    lambda g:g[-1].update(parse_failed=True), lambda g:g[-1].update(score=float("nan")),
    lambda g:g[-1].update(attempt=2),
])
def test_incomplete_or_mixed_rounds_cannot_pass(mutate):
    sample = fake_games()
    mutate(sample)
    with pytest.raises(ValueError):
        verify.pair_games(sample, "S", 1)


def test_leave_one_whole_opening_out():
    pairs = verify.pair_games(fake_games(), "S", 1)
    for r in pairs:
        if r["game"] == "ct":
            r["delta"] = 10 if r["item"] == pairs[0]["item"] else -1
    rows, met = verify.summarize(pairs)
    assert met and rows[0]["omit_min"] == -1 and rows[0]["omit_max"] > 0
    pairs[5]["candidate"] = "S2"
    with pytest.raises(ValueError):
        verify.summarize(pairs)


@pytest.mark.parametrize("seat,expected", [("seeker", 25), ("hider", -25)])
def test_conditional_score_uses_correct_payoff_direction(seat, expected):
    events = [dict(kind="rhs_round", seeker_action=1, hider_action=1, q_truth=0.75, eval_payoff=1)]*50
    row = dict(benchmark="rhs", evaluated_seat=seat, primary_score=50, parse_failed=False)
    assert verify.conditional_score(row, dict(events=events)) == expected


def test_earlier_controller_code_must_remain_recoverable(monkeypatch, tmp_path):
    monkeypatch.setattr(verify, "ROOT", tmp_path)
    monkeypatch.setattr(verify, "STUDY", tmp_path / "raw")
    name = verify.AGENTS + "deliberation/review.py"
    file = tmp_path / name
    file.parent.mkdir(parents=True)
    file.write_bytes(b"first")
    digest = sha256(b"first").hexdigest()
    m = {"hashes": {name: digest}}
    verify.sources(m, snapshot=True)
    file.write_bytes(b"second")
    verify.sources(m)
    (verify.STUDY / "sources" / digest / file.name).write_bytes(b"changed")
    with pytest.raises(ValueError):
        verify.sources(m)


def test_lag_diagnostic_uses_only_earlier_revealed_transitions():
    def diagnostic(last):
        row = dict(evaluated_seat="seeker")
        moves = [dict(kind="rhs_round", seeker_action=1, hider_action=y, eval_payoff=2*y-1, q_truth=.5)
                 for y in (1, 1, 0, last)]
        trace = dict(turns=[dict(turn_idx=i, audit={}) for i in range(1, 5)],
                     events=moves + [dict(kind="rhs_terminal")])
        return list(diagnose.strategic(row, trace, {}))
    left, right = diagnostic(0), diagnostic(1)
    assert [r["lag_count"] for r in left] == [0, 0, 1, 2]
    assert [r["lag_p1"] for r in left] == [r["lag_p1"] for r in right] == [.5, .5, 2/3, .5]


def test_physical_journal_includes_failed_and_unpriced_calls():
    events = [dict(usage={"input_tokens":10, "output_tokens":4}, cost_usd=.1, ok=True),
              dict(usage=None, cost_usd=None, ok=False)]
    status = dict(usage=dict(input_tokens=10, output_tokens=4, reasoning_tokens=0,
                             requests=2, failed_requests=1, unpriced_requests=1, accounted_usd=.1))
    verify.check_ledger(status, events)
    with pytest.raises(ValueError):
        verify.check_ledger(status, events[:1])
    events[0]["cost_usd"] = .2
    with pytest.raises(ValueError):
        verify.check_ledger(status, events)


def test_policy_code_and_game_protocol_cannot_change_between_batches():
    policy = verify.AGENTS+"workspace_c.py"
    m = dict(arms=["text_base"], method_notes={}, model="test", effort="low", budget={},
             docker_image_id=None, protocol_version="screen", upstream={}, split="screen", episodes=10,
             extra=dict(native_settings={}, protocol_by_game={}), hashes={policy:"version1"})
    s = dict(m, arms=["socialexec"], hashes={policy:"version1",verify.AGENTS+"deliberation/visible.py":"v"})
    a, b = [deepcopy(m),deepcopy(m)], [deepcopy(s),deepcopy(s)]
    verify.check_shared_inputs((a,b))
    b[1]["hashes"][policy] = "version2"
    with pytest.raises(ValueError):
        verify.check_shared_inputs((a,b))
    b[1]["hashes"][policy] = "version1"
    b[1]["extra"]["native_settings"]["partner"] = "changed"
    with pytest.raises(ValueError):
        verify.check_shared_inputs((a,b))


@pytest.mark.parametrize("reply,hit", [(1, 1), (3, 0)])
def test_team_play_aligns_partner_opening_and_last_hint(reply, hit):
    def event(player, action, total, card=None):
        return dict(kind="hanabi_move", player=player, move=dict(action_type=action, card_index=card),
                    life_lost=False, fireworks={"B":total})
    row = dict(evaluated_seat="P1", other_roles="partner", item_id="sample", primary_score=3)
    trace = dict(events=[event("P0", "PLAY", 1, 0), event("P1", "PLAY", 2, 1),
                         event("P0", "DISCARD", 2, 3), event("P1", "REVEAL_RANK", 2),
                         event("P0", "PLAY", 3, reply), event("P1", "REVEAL_COLOR", 3)],
                 score_raw=dict(auxiliary_metrics=dict(fireworks_total=3)))
    turns = [dict(action="PLAY"), dict(action="REVEAL_RANK", newly_playable_slots=[1]),
             dict(action="REVEAL_COLOR", newly_playable_slots=[2])]
    r = diagnose.team_play(row, trace, "SD", turns)
    assert (r["own_points"], r["partner_points"], r["partner_scored_next"]) == (1, 2, 1)
    assert (r["newly_playable_hints"], r["newly_playable_with_reply"], r["played_new_slot_next"]) == (2, 1, hit)
    trace["events"][4]["life_lost"] = True
    with pytest.raises(ValueError, match="scoring move"):
        diagnose.team_play(row, trace, "SD", turns)
