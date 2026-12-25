"""Opt-in, seat-local evidence and matched CT preview sizes."""
from copy import deepcopy
from itertools import permutations
import json
from types import SimpleNamespace

import pytest

from socialrsi.adapters.benchmarks.hanabi.adapter import _is_critical_discard
from socialrsi.agents.social_tom import ReviewOptions, build_social_tom_agent
from socialrsi.experiments.social_tom_prefix import ADAPTERS, SEATS, _snapshot
from socialrsi.workspace import ct_offers, domain


def _catalogue(rows):
    return dict(proposals=rows, countered=[], anchor="incoming", accept=3, withdraw=-3,
                decline=-4, can_reply=True)


def test_equal_length_extensions_change_only_candidates():
    data = _catalogue([
        [[0, 0], -10, 4, 0], [[0, 1], 1, 3, 1], [[1, 0], 2, 3, 0],
        [[1, 2], 3, 1, 0], [[1, 3], 8, 2, 0], [[2, 0], 5, 2, 0],
        [[2, 1], 0, 1, 0], [[3, 2], 7, 1, 0],
    ])
    before = deepcopy(data)
    old = ct_offers.preview(data)
    distance = ct_offers.preview(data, variant="distance")
    small = ct_offers.preview(data, variant="small")
    assert old == ct_offers.preview(data, variant="nearest") and "variant" not in old
    assert [v[0] for v in old["shown"]] == [[1, 2], [3, 2]]
    assert small["shown"] == ct_offers.preview(data, include_small=True)["shown"]
    assert [v[0] for v in small["shown"][2:]] == [[0, 1], [1, 0]]
    assert [v[0] for v in distance["shown"][2:]] == [[1, 3], [2, 0]]
    assert distance["text"].rsplit("\n", 1)[0] == small["text"].rsplit("\n", 1)[0]
    assert data == before
    for name in ct_offers.PREVIEW_VARIANTS:
        privileged = dict(data, actual_replies={"hidden": True}, opponent_goal=[1, 1])
        assert ct_offers.preview(privileged, variant=name) == ct_offers.preview(data, variant=name)
    with pytest.raises(ValueError):
        ct_offers.preview(data, variant="optimal")
    with pytest.raises(ValueError):
        ct_offers.preview(data, variant="distance", include_small=True)


@pytest.mark.parametrize("near_n", range(11))
def test_preview_budget_and_overlap(near_n):
    near = [[[i, 11-i], 3, 1, 0] for i in range(near_n)]
    rows = near + [[[i, 4-i], 1, 3, 0] for i in range(5)] + [[[1, 4], 2, 2, 0]]
    data = _catalogue(rows)
    near_rows, longer, small = [ct_offers.preview(data, variant=v)["shown"] for v in ct_offers.PREVIEW_VARIANTS]
    assert len(longer) == len(small) <= ct_offers.PREVIEW_ROWS
    for result in (longer, small):
        assert result[:len(near_rows)] == near_rows
        assert len({tuple(x[0]) for x in result}) == len(result)
    for blank in ([], [[[1, 0], 0, 1, 0]], [[[0, 0], -1, 1, 0]]):
        assert all(not ct_offers.preview(_catalogue(blank), variant=v)["shown"] for v in ct_offers.PREVIEW_VARIANTS)


def _slot(colors, ranks):
    return dict(plausible_colors=list(colors), plausible_ranks=list(ranks))


def _card(color, rank):
    return dict(color=color, rank=rank)


def _view():
    return dict(rank_copies=[3, 2, 2, 2, 1], fireworks={"R": 1, "B": 0},
                discard_pile=[_card("R", 1)], partner_hand=[_card("R", 0), _card("B", 0)],
                partner_card_knowledge=[_slot("RB", range(5)) for _ in range(2)],
                own_card_knowledge=[_slot("RB", [0, 1, 4]), _slot("R", [1, 4])],
                deck_size=14, legal_moves=[])


@pytest.mark.parametrize("args", [{}, {"hint": "4", "touched": [1]}, {"hint": "R", "touched": [1]}])
def test_joint_risks_match_exhaustive_draws_and_native_discard_metric(args):
    c = _view()
    before = deepcopy(c)
    report = domain.hanabi_evidence(c, args)
    old = domain.query("hanabi", c, args)
    assert {key: report[key] for key in old} == old
    assert set(report) - set(old) == {"critical_discard", "critical_misplay"}
    # Count distinct physical copies. Rank copies match the native metric.
    cards = [_card(color, r) for color in c["fireworks"] for r, n in enumerate(c["rank_copies"])
             for _ in range(n)]
    for card in [*c["discard_pile"], *c["partner_hand"], _card("R", 0)]:
        cards.remove(card)

    def allowed(i, card):
        k = c["own_card_knowledge"][i]
        if "hint" in args and ((args["hint"] in (card["color"], str(card["rank"]))) != (i in args["touched"])):
            return False
        return card["color"] in k["plausible_colors"] and card["rank"] in k["plausible_ranks"]

    draws = [p for p in permutations(cards, 2) if all(allowed(i, card) for i, card in enumerate(p))]
    for slot in range(2):
        critical = [_is_critical_discard(hand[slot], c["fireworks"], c["discard_pile"]) for hand in draws]
        plays = [hand[slot]["rank"] == c["fireworks"][hand[slot]["color"]] for hand in draws]
        assert report["playable"][slot] == pytest.approx(sum(plays)/len(draws))
        assert report["critical_discard"][slot] == pytest.approx(sum(critical)/len(draws))
        assert report["critical_misplay"][slot] == pytest.approx(
            sum(lost and not play for lost, play in zip(critical, plays, strict=True))/len(draws))
    assert c == before


def test_partner_copy_and_already_played_rank_are_not_critical():
    c = dict(_view(), own_card_knowledge=[_slot("R", [0]), _slot("B", [1])],
             partner_hand=[_card("R", 0), _card("B", 1)])
    assert domain.hanabi_evidence(c, {})["critical_discard"] == [0, 0]
    c.update(partner_hand=[_card("R", 0)], discard_pile=[_card("R", 1), _card("B", 1)])
    assert domain.hanabi_evidence(c, {})["critical_misplay"] == [0, 1]


def test_legal_hint_consequences_include_negative_information_and_no_policy():
    c = dict(_view(), discard_pile=[], deck_size=13, own_card_knowledge=[_slot("R", [4])],
             partner_hand=[_card("R", 1), _card("B", 0), _card("R", 0), _card("B", 0), _card("R", 1)],
             partner_card_knowledge=[_slot("RB", [1]), _slot("RB", [0]), _slot("RB", [0]),
                                     _slot("B", [0]), _slot("R", [1])],
             legal_moves=[dict(action_type="REVEAL_COLOR", color="R", target_offset=1),
                          dict(action_type="REVEAL_RANK", rank=0, target_offset=1),
                          dict(action_type="PLAY", card_index=0)])
    before = deepcopy(c)
    evidence = domain.hanabi_evidence(c, {"hints": True, "all_slots": True})
    assert evidence["partner_playable"] == [0, 1, 3, 4]
    assert evidence["partner_clue_playable"] == [3, 4]
    assert evidence["hints"] == [
        dict(hint="R", touched=[0, 2, 4], changed=[0, 1, 2], new_playable=[0, 1]),
        dict(hint="0", touched=[1, 2, 3], changed=[], new_playable=[])]
    assert "hints" not in domain.hanabi_evidence(c, {})
    private = dict(c, own_hand="HIDDEN", partner_policy="HIDDEN", next_move="HIDDEN", offline_truth="HIDDEN")
    preview = domain.hanabi_preview(private)
    assert preview == domain.hanabi_preview(c)
    assert len(preview["text"]) < 700 and "HIDDEN" not in json.dumps(preview, allow_nan=False)
    assert preview["hints"] == evidence["hints"]
    assert c == before
    with pytest.raises(ValueError):
        domain.hanabi_preview(dict(c, partner_card_knowledge=c["partner_card_knowledge"][:-1]))
    with pytest.raises(ValueError):
        domain.hanabi_preview(dict(c, legal_moves=[dict(action_type="REVEAL_RANK", rank=3, target_offset=1)]))


def test_no_hints_and_strict_tool_boundary():
    c = _view()
    preview = domain.hanabi_preview(c)
    assert preview["hints"] == [] and "Legal hints" not in preview["text"]
    assert "hints" not in domain.TOOLS["hanabi"]["input_schema"]["properties"]
    with pytest.raises(ValueError):
        domain.query("hanabi", c, {"hints": True})
    for args in (None, {"hints": 1}, {"hidden": "secret"}, {"critical": True}, {"hint": "R"},
                 {"hints": True, "all_slots": True, "slot": 0}, {"touched": [0, 0], "hint": "B"}):
        with pytest.raises(ValueError):
            domain.hanabi_evidence(c, args)


def _hanabi_opening():
    colors = "RYGWB"
    k = dict(color=None, rank=None, **_slot(colors, range(5)))
    fields = dict(rank_copies=[3, 2, 2, 2, 1], fireworks=dict.fromkeys(colors, 0),
                  life_tokens=3, information_tokens=8, deck_size=40, discard_pile=[],
                  partner_hand=[_card(c, 0) for c in colors],
                  own_card_knowledge=[deepcopy(k) for _ in colors],
                  partner_card_knowledge=[deepcopy(k) for _ in colors],
                  legal_moves=[dict(action_type="PLAY", card_index=i) for i in range(5)]
                  + [dict(action_type="REVEAL_COLOR", color=c, target_offset=1) for c in colors]
                  + [dict(action_type="REVEAL_RANK", rank=0, target_offset=1)])
    view = SimpleNamespace(seat_name="P0", extra_visible=fields, visible_messages=[], round_no=1)
    return SimpleNamespace(view=view, public_log=[], decision=1)


@pytest.mark.parametrize("game,variant", [("ct", k) for k in ct_offers.PREVIEW_VARIANTS]
                         + [("hanabi", True), ("hanabi", False)])
def test_r15_controls_deliver_identical_domain_evidence_only_to_d_and_sd(game, variant):
    if game == "ct":
        adapter = ADAPTERS[game]()
        state = adapter.initialize(dict(item_id="ct_b32", evaluated_seat="P0", other_roles="ToM0"), seed=32)
        opening = _snapshot(adapter, state, "P0")
        options = ReviewOptions(mode="off", ct_preview=variant)
        tool, query = ct_offers.DOMAIN_TOOL, {"offers_from": 0}
        payload, key, marker = {"action": "withdraw"}, "ct_offer_evidence", "Private CT calculation."
    else:
        opening = _hanabi_opening()
        options = ReviewOptions(mode="off", hanabi_evidence=variant)
        tool = domain.tool_for(game, {"rank_base": 1}, evidence=variant)
        assert tool["input_schema"]["properties"]["hint"]["enum"] == list("RYGWB12345")
        query = {"hints": True} if variant else {}
        payload, key = opening.view.extra_visible["legal_moves"][0], "hanabi_evidence"
        marker = "Private Hanabi calculation."
    receipts = []
    for arm in ("A", "DomainTools", "SocialExec", "SocialExec+Domain"):
        with_domain = arm in ("DomainTools", "SocialExec+Domain")
        show = with_domain and (game == "ct" or variant)
        requests = []

        def scripted(model, system, messages, tools=None, **kwargs):
            requests.append(deepcopy(messages))
            if len(requests) == 1:
                assert [t for t in tools or [] if t["name"] == "domain"] == ([tool] if with_domain else [])
                if with_domain:
                    return dict(text="", finish_reason="tool_calls", usage={},
                                tool_calls=[dict(id="D", name="domain", input=query)])
            return dict(text=json.dumps(payload), finish_reason="stop", usage={})

        agent = build_social_tom_agent(method_id=arm, benchmark=game, episode_key="offline", seat_name="P0",
                                       model="offline", call_model=scripted, control_revision=15,
                                       review_options=options)
        result = agent.decide_turn(adapter=SEATS[game](), state=opening, seat_name="P0", turn_idx=1,
                                   tag_prefix="offline")
        assert result.action.payload == payload and len(requests) == 1 + int(with_domain)
        prompt = requests[0][0]["content"]
        assert (marker in prompt) == (key in result.audit) == show
        if with_domain:
            entry, = result.audit["domain_audit"]
            assert entry["ok"] and entry["result_delivered"]
            preview = result.audit.get(key, {})
            if show:
                assert preview["text"] in prompt
            if game == "ct":
                assert preview.get("variant", "nearest") == variant
            else:
                assert ("hints" in entry["evidence"]) == variant
            receipts.append((preview.get("text"), entry["evidence"]))
        else:
            assert not result.audit.get("domain_audit")
    assert receipts[0] == receipts[1]
