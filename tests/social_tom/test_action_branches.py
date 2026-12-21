"""V4.5 optional, seat-visible comparisons with feedback only for the submitted action."""
from copy import deepcopy
from types import SimpleNamespace
import json

import pytest

from socialrsi.agents.social_tom.workspace_c import workspace_options
from socialrsi.experiments import ct, hanabi, rhs, social_tom_suite as suite
from socialrsi.workspace import branches as b, unified
from socialrsi.workspace.paths import digest
from socialrsi.workspace.shell import ShellWorkspace
from socialrsi.workspace.shell_backend import ShellBackend, ShellExecResult
from tests.social_tom.test_parallel_rules import player

V45 = "SocialExecV4.5"
CT = dict(can_accept=True, total_chip_pool=[2, 3, 1, 0, 2], own_initial_chips=[2, 1, 1, 0, 0],
          incoming_offer_for_me=[1, 1, 1, 0, 0], actions_elapsed=3, max_actions=100)
OFFERS = [{"action": "propose", "offer": [1, i, 1, 0, 1]} for i in range(2)]
ROWS = [dict(action=act, responses=[["accept", p, gain], ["withdraw", 1-p, -5]])
        for act, p, gain in zip(OFFERS, (.8, .3), (595, 645))]
HANABI = [dict(action_type="REVEAL_RANK", rank=0, target_offset=1),
          dict(action_type="DISCARD", card_index=0)]


def entry():
    return dict(round=2, seat="P1", call=1, result_delivered=True, exit_code=0, changed={}, deleted=[],
                warning="", timed_out=False, truncated=False)


def table(rows, benchmark="ct", view=CT):
    raw = json.dumps(dict(rows=rows, round=2, version=digest(b"script"))).encode()
    return b.validate(raw, entry(), {b.SCRIPT: b"script"}, benchmark, 3, view)


@pytest.mark.parametrize("experiment", [rhs, ct, hanabi])
def test_isolated_opt_in_and_source_hashes(experiment, monkeypatch):
    monkeypatch.setattr(suite, "_docker_image_id", lambda _: "offline")
    monkeypatch.setattr(hanabi, "hle_image_id", lambda _: "offline")
    args = SimpleNamespace(split="smoke", limit=1, seats=["P0"], roles=["seeker"],
                           opponents=["WSLS" if experiment is rhs else "ToM0"], partners=["hle_simple"],
                           arms=["SocialExecV4.4", V45])
    m = experiment.build_manifest(experiment.plan(args))
    old, new = [m["shell_workspaces"][v] for v in ("socialexec_v44", "socialexec_v45")]
    assert old["revision"] == 5 and "compare_actions" not in old and "w/branches.py" not in old["library_sha256"]
    assert new["revision"] == 8 and new["compare_actions"] and new["reuse_first"] and new["reply_history"]
    assert new["reply_stress"]
    assert "w/branches.py" in new["library_sha256"] and not m.get("domain_tools")
    assert {"src/socialrsi/workspace/" + x for x in ("branches.py", "shell_lib/w/branches.py",
                                                       "shell_lib/w/reuse.py")} <= m["hashes"].keys()


def test_means_stress_cases_and_duplicate_distributions():
    t = table(ROWS)
    assert t["varies_by_action"] and t["rows"][0]["expected"] == pytest.approx(475)
    assert t["rows"][1]["expected"] == pytest.approx(190)
    assert len(b.render(t)) < 500
    constant = table([dict(action=a, responses=[["withdraw", 1, -5], ["accept", 0, gain]])
                      for a, gain in zip(OFFERS, [595, 645])])
    assert not constant["varies_by_action"] and "Same reply" in b.render(constant)
    assert constant["rows"][1]["expected"] == -5 and constant["rows"][1]["high"] == 645
    end = dict(action={"action": "accept"}, responses=[["end", 1, -4]])
    assert table([end, ROWS[0]])["varies_by_action"] is None


@pytest.mark.parametrize("bad", [True, -.1, 1.5, "0.8", float("nan"), float("inf"), {}, None])
def test_untrusted_weights_and_utilities(bad):
    rows = deepcopy(ROWS)
    rows[0]["responses"][0][1] = bad
    with pytest.raises((TypeError, ValueError)):
        table(rows)
    if bad in (-.1, 1.5):
        return
    rows = deepcopy(ROWS)
    rows[0]["responses"][0][2] = bad
    with pytest.raises((TypeError, ValueError)):
        table(rows)


@pytest.mark.parametrize("action", [
    dict(action="accept"), dict(action="propose", offer=CT["own_initial_chips"]),
    dict(action="propose", offer=CT["incoming_offer_for_me"]), dict(action="propose", offer=[1]*5),
    dict(action="propose", offer=[True, 1, 1, 0, 1]), dict(action="propose", offer=[1, 1, 1, 0]),
    dict(action="invalid"), dict(action="withdraw"), OFFERS[1]])
def test_ct_rejects_aliases_duplicates_and_fictional_replies(action):
    with pytest.raises(ValueError):
        table([dict(ROWS[0], action=action), ROWS[1]])
    with pytest.raises(ValueError):
        table(ROWS, view=dict(CT, actions_elapsed=99))


def test_hanabi_only_legal_moves_and_exact_slot():
    v = {"legal_moves": HANABI}
    rows = [dict(action=a, responses=[["PLAY", .5, -1], ["REVEAL_RANK", .5, 0]]) for a in HANABI]
    assert not table(rows, "hanabi", v)["varies_by_action"]
    for illegal in [dict(HANABI[1], card_index=False), dict(HANABI[1], card_index=2), dict(HANABI[0], rank=2)]:
        with pytest.raises(ValueError):
            table([rows[0], dict(rows[1], action=illegal)], "hanabi", v)
    e = dict(entry(), comparison=table(rows, "hanabi", v))
    files = {b.SCRIPT: b"script"}
    assert b.commit([e], files, {"payload": HANABI[1]})["selected"] == 1
    moves = [{}, {}, {}, {"player": "P1", "move": HANABI[1]}, {"player": "P0", "move": HANABI[0]}]
    assert b.resolve(e, "hanabi", "P1", moves)["observed"] == "REVEAL_RANK"
    moves[3]["move"] = dict(HANABI[1], card_index=1)
    assert b.resolve(e, "hanabi", "P1", moves) is None


def test_commit_and_immediate_feedback_only():
    e = dict(entry(), comparison=table(ROWS))
    files = {b.SCRIPT: b"script"}
    other = {"payload": {"action": "accept"}}
    chosen = {"payload": OFFERS[0]}
    assert b.commit([e], files, other)["selected"] is None
    assert "comparison_committed" not in e
    assert b.commit([dict(e, result_delivered=False)], files, chosen) is None
    assert b.commit([e], {b.SCRIPT: b"changed"}, chosen) is None
    assert b.commit([e, dict(e, comparison_paused=True)], files, chosen) is None
    assert b.commit([e], files, chosen)["selected"] == 0
    moves = [{}, {}, {}, dict(player="P1", action="propose", offer_for_actor=OFFERS[0]["offer"])]
    assert not b.resolve(e, "ct", "P1", moves)
    moves.append(dict(player="P0", action="propose"))
    assert b.resolve(e, "ct", "P1", moves)["probability"] == 0
    assert not b.resolve(e, "ct", "P0", moves)
    moves[3]["offer_for_actor"] = OFFERS[1]["offer"]
    assert not b.resolve(e, "ct", "P1", moves)
    moves[3]["offer_for_actor"] = OFFERS[0]["offer"]
    moves.insert(4, dict(player="P1", action="withdraw"))
    assert not b.resolve(e, "ct", "P1", moves)


def test_simultaneous_responses_cannot_depend_on_new_action():
    rows = [dict(action={"action": i}, responses=[[i, 1, 1]]) for i in (0, 1)]
    with pytest.raises(ValueError, match="Simultaneous"):
        table(rows, "rhs", {})
    with pytest.raises(ValueError):
        table([dict(ROWS[0], responses=[["accept", .3, -1]]), ROWS[1]])
    with pytest.raises(ValueError):
        table([dict(ROWS[0], responses=[["accept", .5, 1], ["accept", .5, -1]]), ROWS[1]])


class Guest:
    """Replace only the sandbox call, retain the host program validation and turn loop."""
    def run(self, command, files, inputs, lib):
        assert b.MARKER not in files
        if command == "pause":
            files.pop(b.SCRIPT)
        else:
            if command != b.RUN:
                files[b.SCRIPT] = command.encode()
            n = json.loads(inputs["context.json"])["round"]
            rows = [dict(action={"action": i}, responses=[[0, .2, 1-2*i], [1, .8, 2*i-1]]) for i in (0, 1)]
            if command == "bad":
                rows[0]["responses"][0][1] = 4
            if command == "mixed":
                files["auto.py"] = b"unexpected"
            marker = dict(round=n, rows=rows, version=digest(files[b.SCRIPT]))
            files[b.MARKER] = json.dumps(marker).encode()
        return ShellExecResult(command, "", "", 0, False, False, .01), files


def test_scheduled_decision_and_feedback_survive_audit_serialization():
    turn, agent, msgs = player(["install", None, None, "pause", None, None], backend=Guest(), method=V45)
    t = turn(1)
    assert t.action.payload == {"action": 0} and t.audit["action_comparison"]["selected"] == 0
    assert not t.audit["program_submitted"] and not t.audit["comparison_feedback"]
    agent.workspace.audit = json.loads(json.dumps(agent.workspace.audit))
    t = turn(2)
    assert t.budget["model_calls"] == t.budget["tool_calls"] == 1
    assert t.audit["comparison_feedback"]["probability"] == .2
    assert "Previous comparison" in msgs[-1] and "your probability 0.2" in msgs[-1]
    assert "hidden-name" not in str(msgs) and "hidden-q" not in str(msgs)
    assert not t.audit["forecast"] and t.audit["bash_audit"][0]["scheduled_check"]
    t = turn(3)
    assert t.audit["action_comparison"] is None and not b.ready(agent.workspace.files, agent.workspace.audit)
    t = turn(4)
    assert t.budget["tool_calls"] == 0 and not t.audit["comparison_feedback"]


def test_invalid_edit_rolls_back_before_next_run():
    turn, agent, _ = player(["install", None, "bad", "mixed", None, None], backend=Guest(), method=V45)
    turn(1)
    t = turn(2)
    assert t.audit["action_comparison"]["selected"] == 0
    assert agent.workspace.files[b.SCRIPT] == b"install" and "auto.py" not in agent.workspace.files
    assert turn(3).audit["comparison_feedback"]["turn"] == 2


def test_bad_scheduled_run_pauses_and_new_program_reenables():
    class Once(Guest):
        def run(self, command, files, inputs, lib):
            result, outputs = super().run(command, files, inputs, lib)
            if command == b.RUN and json.loads(inputs["context.json"])["round"] == 2:
                outputs[b.MARKER] = b"not-json"
            return result, outputs

    turn, agent, _ = player(["install", None, None, "new", None, None], backend=Once(), method=V45)
    turn(1)
    t = turn(2)
    assert t.audit["bash_audit"][0]["comparison_paused"]
    assert t.audit["action_comparison"] is None and not b.ready(agent.workspace.files, agent.workspace.audit)
    t = turn(3)
    assert not t.audit["comparison_feedback"] and t.budget["tool_calls"] == 1
    assert t.audit["action_comparison"]["version"] == digest(b"new")
    assert turn(4).audit["comparison_feedback"]["version"] == digest(b"new")


def test_marker_size_version_round_and_no_untrusted_display():
    files = {b.SCRIPT: b"abc"}
    valid = dict(round=2, version=digest(b"abc"), rows=ROWS)
    for raw in (b"x" * 16385, b"null", b"[]", json.dumps(dict(valid, version="abc")).encode(),
                json.dumps(dict(valid, round=True)).encode(), json.dumps(dict(valid, round=3)).encode(),
                json.dumps(dict(valid, expected=1000)).encode(), json.dumps(dict(valid, rows=ROWS * 4)).encode()):
        with pytest.raises(ValueError):
            b.validate(raw, entry(), files, "ct", 3, CT)
    with pytest.raises(ValueError):
        b.validate(json.dumps(valid).encode(), dict(entry(), timed_out=True), files, "ct", 3, CT)
    with pytest.raises(ValueError):
        table([dict(ROWS[0], responses=[["fake response", 1, -5]]), ROWS[1]])


def test_only_last_delivered_version_can_match():
    first = dict(entry(), comparison=table(ROWS))
    revised = dict(entry(), call=2, comparison=table(list(reversed(ROWS))))
    files = {b.SCRIPT: b"script"}
    payload = {"payload": OFFERS[0]}
    rows = [first, revised]
    assert b.commit(rows, files, payload)["selected"] == 1
    assert "comparison_committed" not in first
    rows = [first, dict(revised, result_delivered=False)]
    assert b.commit(rows, files, payload) is None


def test_docker_action_comparison_and_rule_coexist():
    if not suite._docker_image_id("socialexec-ci:py312"):
        pytest.skip("Docker unavailable")
    code = """python -m w compare <<'PY'
import w
def replies(a):
    return {0:(.25,1),1:(.75,-1)} if a['action']==0 else {0:(.25,-1),1:(.75,1)}
w.branches([{'action':0},{'action':1}],replies)
PY"""
    rule = "python -m w <<'PY'\nimport w\nw.test({'a':lambda my,opp: 1})\nPY"
    turn, agent, msgs = player([code, rule, None, None], backend=ShellBackend(), method=V45)
    t = turn(1)
    assert t.audit["action_comparison"]["selected"] == 0 and t.audit["forecast"]["value"] == 1
    assert set(agent.workspace.files) == {b.SCRIPT, unified.AUTO}
    t = turn(2)
    assert t.budget["model_calls"] == 1 and t.budget["tool_calls"] == 2
    assert "0.5" in msgs[-1] and "Previous comparison" in msgs[-1]
    assert t.audit["comparison_feedback"]["probability"] == .25
    assert t.audit["forecast_feedback"]["hit"] is False


def test_response_counts_stop_before_present_action_and_ignore_other_seat():
    choices = [dict(action=action, responses=[["PLAY", .1, -1], ["DISCARD", .9, .3]]) for action in HANABI]
    data = table(choices, "hanabi", {"legal_moves": HANABI})
    moves = [dict(player="P1", move=HANABI[0]),
             dict(player="P0", move={"action_type": "PLAY", "card_index": 4}, misfire=True),
             dict(player="P0", move=HANABI[0]),
             dict(player="P1", move=HANABI[0]),
             dict(player="P0", move=HANABI[1])]
    counts = b.history(data, "P1", moves)
    assert counts == [{"kind": "REVEAL_RANK", "counts": {"PLAY": 1}, "n": 1, "misfires": 1}]
    assert b.history(data, "P1", moves[:3]) == counts
    assert b.history(dict(data, cursor=1), "P1", moves) == []
    assert b.history(dict(data, benchmark="rhs"), "P1", moves) == []
    assert "misfires=1" in b.render(dict(data, history=counts))


def test_sensitivity_preserves_forecast_and_leaves_other_actions_unscored():
    choices = [dict(action=a, responses=[["PLAY", .02, -.8], ["DISCARD", .98, .55]]) for a in HANABI]
    data = table(choices, "hanabi", {"legal_moves": HANABI})
    assert not b.stress(data)
    moves = [dict(player="P1", move=HANABI[0]), dict(player="P0", move=dict(action_type="PLAY"))] * 5
    data["cursor"] = len(moves)
    data["history"] = b.history(data, "P1", moves)
    before = deepcopy(data)
    stress = b.stress(data)
    assert data == before
    assert stress == [dict(index=0, n=5, mean=-.8, missing=[])]
    output = b.render(dict(data, stress=stress))
    assert output.startswith(b.render(before) + "\nSensitivity only.")
    assert "REVEAL_RANK(0) 0.523 -> -0.8" in output and "No matching history" in output
    assert "DISCARD(0)" not in b.stress_text(dict(data, stress=stress))
    e = dict(entry(), comparison=dict(data, stress=stress))
    assert b.commit([e], {b.SCRIPT: b"script"}, {"payload": HANABI[0]})["selected"] == 0
    assert b.resolve(e, "hanabi", "P1", moves + moves[:2])["probability"] == .02


def test_sensitivity_uses_empirical_mix_even_for_zero_probability_without_filling_missing_values():
    other = dict(HANABI[0], rank=2)
    data = table([dict(action=HANABI[0], responses=[["PLAY", 0, 1], ["DISCARD", 1, -1]]),
                  dict(action=other, responses=[["PLAY", 1, 1]])], "hanabi", {"legal_moves": [HANABI[0], other]})
    data["history"] = [dict(kind="REVEAL_RANK", counts=dict(PLAY=1, DISCARD=3), n=4, misfires=0)]
    data["stress"] = b.stress(data)
    assert data["stress"] == [dict(index=0, n=4, mean=-.5, missing=[]),
                              dict(index=1, n=4, mean=None, missing=["DISCARD"])]
    assert "unknown (missing value)" in b.render(data)
    assert "No matching history" not in b.render(data)
    assert data["rows"][0]["expected"] == -1


def test_ct_keeps_observed_counts_but_does_not_treat_survival_as_a_response_distribution():
    data = table(ROWS)
    moves = [dict(player=p, action="propose") for p in ("P0", "P1", "P0")]
    data["history"] = b.history(data, "P1", moves)
    assert "Observed replies by prior action type" in b.render(data)  # revision 7
    data["stress"] = b.stress(data)
    assert not data["stress"]
    output = b.preview(data)
    assert "propose n=1 -> propose=1" in output and "No acceptance rate" in output
    assert "Sensitivity only" not in output and data["rows"][0]["expected"] == pytest.approx(475)


def test_stress_is_optional_and_excludes_simultaneous_moves():
    opts = workspace_options("socialexec_v45")
    assert opts["reply_stress"]
    ws = ShellWorkspace(episode="e", seat="P1", **dict(opts, reply_stress=False))
    assert ws.manifest()["revision"] == 7 and "reply_stress" not in ws.manifest()
    with pytest.raises(ValueError, match="comparison workspace"):
        ShellWorkspace(episode="e", seat="P1", reply_stress=True)
    data = table([dict(action={"action": i}, responses=[[0, .2, 1-2*i], [1, .8, 2*i-1]])
                  for i in (0, 1)], "rhs", {})
    data["history"] = [dict(kind=0, counts={0: 1}, n=1, misfires=0)]
    assert b.stress(data) == []


@pytest.mark.parametrize("value,format_expected", [(.1, "compact"), (.123, "omitted"), (.12345, "oversized")])
def test_growing_reply_history_cannot_pause_a_valid_base_comparison(value, format_expected):
    actions = [dict(HANABI[0], rank=i) for i in range(3)]
    actions.extend([dict(action_type="REVEAL_COLOR", color="W", target_offset=1),
                    HANABI[1], dict(action_type="PLAY", card_index=0)])
    replies = ("PLAY", "DISCARD", "REVEAL_RANK", "REVEAL_COLOR")
    rows = [dict(action=a, responses=[[k, .25, value] for k in replies]) for a in actions]
    data = table(rows, "hanabi", dict(legal_moves=actions))
    moves = []
    for reply in actions[::-1][:4]:
        for i in (0, 3, 4, 5):
            moves.extend([dict(player="P1", move=actions[i]), dict(player="P0", move=reply)])
    data.update(cursor=len(moves), unchanged=6)
    data["history"] = b.history(data, "P1", moves)
    original = b.render(data)
    data["stress"] = b.stress(data)
    assert len(b.render(data)) > b.PREVIEW
    if format_expected == "oversized":
        assert len(original) > b.PREVIEW
        with pytest.raises(ValueError, match="Shorten"):
            b.preview(data)
        return
    result = b.preview(data)
    assert result.startswith(original) and result == b.render(data)
    assert data["stress_display"] == format_expected and len(data["stress"]) == 6
    assert len(result) <= b.PREVIEW and len(json.dumps(dict(ok=True, content=result))) <= 1400
    if format_expected == "compact":
        assert result.splitlines()[-1].split(" | ")[1:] == [str(value)] * 6
    else:
        assert result == original


def test_compact_stress_keeps_row_alignment_and_distinguishes_unavailable_values():
    end = dict(action={"action": "withdraw"}, responses=[["end", 1, -4]])
    data = table([ROWS[0], end, ROWS[1]])
    data["stress"] = [dict(index=2, n=2, mean=None, missing=["propose"])]
    data["stress_display"] = "compact"
    assert b.stress_text(data).endswith(" | no history | terminal | missing value")


def test_stale_filter_requires_verified_previous_action_and_current_legality():
    choices = [*HANABI, dict(action_type="PLAY", card_index=1)]
    rows = [dict(action=a, responses=[["DISCARD", 1, 0]]) for a in choices]
    old = table(rows, "hanabi", {"legal_moves": choices})
    rows[0] = dict(rows[0], responses=[])
    e = dict(entry(), round=3, scheduled_check=True)
    files = {b.SCRIPT: b"script"}
    def validate(records, legal, prior=old, receipt=e):
        raw = json.dumps(dict(round=3, version=digest(b"script"), rows=records)).encode()
        return b.validate(raw, receipt, files, "hanabi", 5, {"legal_moves": legal}, prior=prior)
    updated = validate(rows, choices[1:])
    assert updated["expired"] == [HANABI[0]] and updated["unchanged"] == 2
    assert updated["rows"] == old["rows"][1:]
    for prior in (None, dict(old, version="older"), dict(old, cursor=5), dict(old, benchmark="ct")):
        with pytest.raises(ValueError):
            validate(rows, choices[1:], prior)
    with pytest.raises(ValueError):
        validate(rows, choices[1:], receipt=dict(e, scheduled_check=False))
    with pytest.raises(ValueError):
        validate(rows, choices[2:])
    with pytest.raises(ValueError):
        validate([dict(rows[0], action={"action_type": "INVALID"}), *rows[1:]], choices[1:])
    with pytest.raises(ValueError):
        validate([rows[0], dict(rows[1], responses=[["PLAY", -1, 1]]), rows[2]], choices[1:])


def test_ct_previous_offer_becomes_incoming_and_cannot_still_get_a_reply():
    rows = [*ROWS, dict(action={"action": "withdraw"}, responses=[["end", 1, -4]])]
    previous = table(rows)
    new = dict(CT, incoming_offer_for_me=OFFERS[0]["offer"], actions_elapsed=5)
    raw = json.dumps(dict(round=3, version=digest(b"script"), rows=rows)).encode()
    current = b.validate(raw, dict(entry(), round=3, scheduled_check=True), {b.SCRIPT: b"script"},
                         "ct", 5, new, prior=previous)
    assert current["expired"] == [OFFERS[0]]
    moves = [dict(player="P0", action="propose"), dict(player="P1", action="propose"),
             dict(player="P0", action="propose"), dict(player="P1", action="propose"),
             dict(player="P0", action="propose")]
    assert b.history(current, "P1", moves)[0]["counts"] == {"propose": 2}


def test_manual_comparison_delivery_is_visible_even_without_stdout():
    turn, agent, _ = player(["install", None, None], backend=Guest(), method=V45)
    info = turn(1).audit["bash_summary"]
    assert info["tool_status"] == "output_delivered" and info["task_computation_calls"] == 1
    assert turn(2).audit["bash_summary"]["cross_turn_script_reuse"]


def test_long_last_ordinary_receipt_changes_only_on_new_arm():
    class Printer:
        def run(self, command, files, inputs, lib):
            return ShellExecResult(command, "L"*590 + "middle" + "R"*590, "", 0, False, False, 0), files
    for arm in ("socialexec_v44", "socialexec_v45"):
        ws = ShellWorkspace(episode="e", seat="P1", backend=Printer(), **workspace_options(arm))
        ws.forecast_benchmark = "ct"
        ws.begin_turn(context={"round": 1, "seat": "P1"}, history=[], events=[], public_moves=[], parameters=CT)
        assert "middle" not in ws.dispatch("bash", {"command": "calculate"})
        output = ws.dispatch("bash", {"command": "calculate"}, final_tool=True)
        assert ("middle" in output) == (arm == "socialexec_v45")
        assert len(output) <= unified.PREVIEW
