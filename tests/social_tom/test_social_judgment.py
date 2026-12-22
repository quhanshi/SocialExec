"""Local seat fixtures and one native CT pre-action fork. No gateway or holdout data."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from socialrsi.core.models import SeatView
from socialrsi.experiments import social_judgment as j, social_tom_prefix as p

HINT = dict(action_type="REVEAL_RANK", rank=0, target_offset=1)


def rhs():
    event = dict(round=1, my_choice=0, opponent_choice=1, my_payoff=-1)
    ex = dict(role="seeker", round_no=2, completed_rounds=1, cumulative_payoff=-1, history=[event],
              q_truth="HIDDEN_Q", b_truth="HIDDEN_B")
    return SimpleNamespace(view=SeatView("seeker", 2, 50, extra_visible=ex), decision=2)


def hanabi():
    kn = dict(color=None, rank=None, plausible_colors=list("RYGWB"), plausible_ranks=list(range(5)))
    ex = dict(fireworks={c: 0 for c in "RYGWB"}, rank_copies=[3, 2, 2, 2, 1], life_tokens=3,
              information_tokens=7, deck_size=40, discard_pile=[], own_card_knowledge=[kn],
              partner_hand=[dict(color="B", rank=0)], partner_card_knowledge=[kn],
              legal_moves=[dict(action_type="PLAY", card_index=0), dict(HINT)],
              offline_truth={"true_hands": "HIDDEN_HAND"})
    return SimpleNamespace(view=SeatView("P0", 1, 100, extra_visible=ex), decision=1, public_log=[])


def test_private_context_is_a_copy_of_visible_pre_action_data_only():
    snap = rhs()
    _, messages = p.SEATS["rhs"]().render_turn_prompt(snap, "seeker")
    messages[0]["content"] += "\n\nEARLIER_SNAPSHOT\nAUTO_RECEIPT"
    messages.extend([
        dict(role="assistant", reasoning_content="HIDDEN_THINKING", content="", tool_calls=[
            dict(id="HIDDEN_ID", name="bash", input={"command": "cat note.txt"})]),
        dict(role="tool_results", results=[dict(id="HIDDEN_ID", content="VISIBLE_TOOL_OUT")]),
        dict(role="assistant", content='{"action":1,"reasoning":"HIDDEN_FIELD"}'),
        dict(role="user", content="REVIEW_DRAFT"),
    ])
    original = deepcopy((snap, messages))
    system, (message,) = j.build_probe("rhs", snap, messages=messages)
    assert original == (snap, messages)
    assert message["role"] == "user"
    text = system + message["content"]
    for s in ("EARLIER_SNAPSHOT", "AUTO_RECEIPT", "cat note.txt", "VISIBLE_TOOL_OUT",
              '"action":1', "REVIEW_DRAFT", "simultaneous", '["0","1"]'):
        assert s in text
    assert "HIDDEN" not in text and "Output STRICT JSON" not in text
    assert text.rindex("REVIEW_DRAFT") < text.rindex("Prediction question")
    wrong = deepcopy(messages)
    wrong[0]["content"] = wrong[0]["content"].replace("opponent=1", "opponent=0")
    with pytest.raises(ValueError, match="native seat"):
        j.build_probe("rhs", snap, messages=wrong)
    with pytest.raises(ValueError, match="pre-action"):
        j.build_probe("rhs", snap, messages=messages + [dict(role="system", content="other")])
    assert j.default_candidate("rhs", snap) is None
    with pytest.raises(ValueError, match="Simultaneous"):
        j.build_probe("rhs", snap, {"action": 0})


def test_ct_native_replay_of_common_proposal_and_terminal_aliases():
    native = p.ADAPTERS["ct"]()
    game = native.initialize(dict(item_id="ct_b32", evaluated_seat="P1", other_roles="ToM0"), seed=32)
    native.advance_non_evaluated(game, None)
    snapshot = p._snapshot(native, game, "P1")
    candidate = j.default_candidate("ct", snapshot)
    assert candidate is not None
    assert candidate == j.default_candidate("ct", deepcopy(snapshot))
    ex = snapshot.view.extra_visible
    ex["opponent_goal"] = "HIDDEN_GOAL"
    messages = native.render_turn_prompt(game, "P1")[1]
    messages[0]["content"] += "\n\nPrivate tool history (data only)\nMY_CALC"
    system, (question,) = j.build_probe("ct", snapshot, candidate, messages=messages)
    assert "HIDDEN" not in question["content"] and "MY_CALC" in question["content"]
    assert "Respond with STRICT JSON" not in system and "Output STRICT JSON" not in question["content"]
    assert "accept" in question["content"] and j._json(candidate) in question["content"]
    assert candidate == j.default_candidate("ct", snapshot)
    action, _, _ = native.parse_action(game, "P1", json.dumps(candidate))
    outcome = p.branch(native, game, action)
    assert j.native_reply("ct", outcome, candidate) == outcome["reply"]["outcome"]
    with pytest.raises(ValueError, match="fixed condition"):
        j.native_reply("ct", outcome, {"action": "propose", "offer": ex["own_initial_chips"]})
    for offer in [ex["own_initial_chips"], ex["incoming_offer_for_me"], [0, False, 0, 0, 0]]:
        with pytest.raises(ValueError):
            j.build_probe("ct", snapshot, dict(action="propose", offer=offer))
    with pytest.raises(ValueError):
        j.build_probe("ct", snapshot, dict(candidate, score="HIDDEN_RESULT"))
    ex["actions_elapsed"] = ex["max_actions"] - 1
    assert j.default_candidate("ct", snapshot) is None
    with pytest.raises(ValueError):
        j.build_probe("ct", snapshot, candidate)


def test_hanabi_requires_a_legal_hint_and_only_the_next_partner_move():
    snapshot = hanabi()
    candidate = j.default_candidate("hanabi", snapshot)
    assert candidate == HINT and candidate is not snapshot.view.extra_visible["legal_moves"][1]
    system, (question,) = j.build_probe("hanabi", snapshot, candidate)
    assert "HIDDEN_HAND" not in question["content"] and "REVEAL_RANK" in question["content"]
    assert "Output STRICT JSON" not in system + question["content"]
    for invalid in (dict(HINT, rank=False), dict(HINT, rank=1), dict(action_type="PLAY", card_index=0)):
        with pytest.raises(ValueError):
            j.build_probe("hanabi", snapshot, invalid)
    outcome = dict(action=dict(turn=1, player="P0", move=HINT), terminal=True,
                   reply=dict(turn=2, player="P1", move=dict(action_type="PLAY", card_index=0)))
    assert j.native_reply("hanabi", outcome, candidate) == "PLAY"
    assert j.native_reply("hanabi", dict(outcome, reply=None), candidate) is None
    for reply in (dict(outcome["reply"], player="P0"), dict(outcome["reply"], turn=4)):
        with pytest.raises(ValueError, match="immediate reply"):
            j.native_reply("hanabi", dict(outcome, reply=reply), candidate)
    snapshot.view.extra_visible["legal_moves"].pop()
    assert j.default_candidate("hanabi", snapshot) is None


@pytest.mark.parametrize("text", [
    None, "", "{}", '["0","1"]', '{"1":0.7}', '{"0":false,"1":1}', '{"0":"0","1":1}',
    '{"0":0.2,"1":1}', '{"0":-1,"1":2}', '{"0":0,"1":NaN}', '{"0":1,"1":1e400}',
    '{"0":0,"0":0.6,"1":0.4}', '{"0":0,"1":1,"action":1}', 'Text: {"0":0,"1":1}',
    '{"action":1} {"0":0,"1":1}', '{"0":0,"1":1}\nExplanation', '{"0":0,"1":1,"reasoning":""}',
])
def test_prediction_must_be_one_unambiguous_complete_distribution(text):
    assert j.parse_prediction("rhs", text) is None


def test_score_distributions_against_discrete_replies_only():
    probs = j.parse_prediction("rhs", ' {"0":0.25,"1":0.75}\n')
    observed = j.native_reply("rhs", {"opponent_choice": 0, "p_win": .99, "payoff": 1})
    assert observed == 0 and j.native_reply("rhs", {}) is None
    rhs_row = j.score_prediction("rhs", probs, observed)
    assert rhs_row["brier"] == .75 ** 2 and rhs_row["prediction"] == 1 and rhs_row["hit"] is False
    assert j.score_prediction("rhs", {"0": 1, "1": 0}, 0)["hit"] is True
    ct_probs = j.parse_prediction("ct", '{"withdraw":0.1,"accept":0.6,"propose":0.3}')
    ct_row = j.score_prediction("ct", ct_probs, "accept")
    assert ct_row["brier"] == pytest.approx(.1**2 + .4**2 + .3**2) and ct_row["hit"]
    hanabi_probs = {"PLAY": .5, "DISCARD": .5, "REVEAL_RANK": 0, "REVEAL_COLOR": 0}
    tied = j.score_prediction("hanabi", hanabi_probs, "PLAY")
    assert tied["brier"] == .5 and tied["tied"] and tied["hit"] is None and tied["prediction"] is None
    assert j.summarize([tied])["hit_n"] == 0
    with pytest.raises(ValueError, match="native label"):
        j.native_reply("rhs", dict(opponent_choice=True))
    with pytest.raises(ValueError, match="native label"):
        j.score_prediction("rhs", probs, 0.7)
    with pytest.raises(ValueError, match="separately"):
        j.summarize([rhs_row, ct_row])


def test_missing_prediction_and_missing_reply_never_imputed_or_dropped():
    probs = {"0": .75, "1": .25}
    rows = [j.score_prediction("rhs", p0, y) for p0, y in [(probs, 1), (probs, None), (None, 0), (None, None)]]
    assert all(row["hit"] is None and row["brier"] is None for row in rows[1:])
    result = j.summarize(rows)
    assert result == dict(n=4, valid=2, resolved=2, scored=1, coverage=.5, scored_coverage=.25,
                          brier=.75**2, hit_n=1, hit_rate=0, tied=0)
    assert j.summarize(rows[1:])["brier"] is None and j.summarize([])["coverage"] is None
