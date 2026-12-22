"""Offline invariants for the fixed P60 screen and its analysis."""
from collections import Counter, defaultdict
import json
import pytest
from reports.SocialExec_20261220.p60 import evidence, resources, run, verify


def test_stages_cover_pairs_without_overlap():
    seen = set()
    totals = Counter()
    for stage, n in [(1, 24), (2, 72)]:
        tasks = run.schedule(stage)
        assert len(tasks) == n
        pairs = defaultdict(list)
        for t in tasks:
            assert t.split == "screen" and t.effort == "low" and t.model == run.MODEL
            assert t.budget_policy.max_tokens_per_call == 32768
            assert t.budget_policy.max_total_tokens_per_turn is None
            assert (t.budget_policy.max_model_calls_per_turn, t.budget_policy.max_tool_calls_per_turn) == (5, 3)
            pairs[t.pair_key].append(t)
            totals[t.benchmark] += 1
        assert not seen.intersection(pairs)
        seen.update(pairs)
        for pair in pairs.values():
            assert {t.arm for t in pair} == set(run.ARMS)
            assert len(pair) == 2 and pair[0].opening_sha256 == pair[1].opening_sha256
        for game in run.GAMES:
            if stage == 1:
                assert sum(t.benchmark == game for t in tasks) == 8
    assert len(seen) == 48
    assert totals == {"ct": 48, "hanabi": 24, "rhs": 24}


def test_schedule_rejects_changed_input(tmp_path, monkeypatch):
    altered = tmp_path / "modified.csv"
    altered.write_bytes(run.LIST.read_bytes().replace(b"challenge", b"neutral"))
    monkeypatch.setattr(run, "LIST", altered)
    with pytest.raises(ValueError, match="original"):
        run.schedule(1)


def test_resource_resume_requires_saved_paid_decisions_and_idle_batch(tmp_path):
    a, b = run.schedule(1)[:2]
    frozen = {"tasks": [a.manifest_entry(), b.manifest_entry()]}
    run.p.save_snapshot(tmp_path / "frozen_manifest.json", frozen)
    status = dict(state="paused", stop_reason="token_budget_reached", active=0, completed=1, errors=0,
                  usage=dict(requests=2, input_tokens=60, output_tokens=4), balance=dict(drawdown=".01"))
    path = tmp_path / "progress.json"
    run.p.save_snapshot(path, status)
    (tmp_path / "episodes.jsonl").write_text(json.dumps({"record_key":a.record_key}), encoding="utf-8")
    usage = dict(input_tokens=30, output_tokens=2)
    (tmp_path / "requests.jsonl").write_text("\n".join(json.dumps(
        dict(record_key=t.record_key, attempt_id="old", ok=True, turn_idx=1, round_no=1, usage=usage))
        for t in (a,b)), encoding="utf-8")
    def validate():
        return resources.validate_state(1, tmp_path, [a,b], frozen)
    with pytest.raises(FileNotFoundError):
        validate()
    saved = resources.EpisodeCheckpoint(tmp_path, b)
    row = dict(request_attempt_id="old", turn_idx=1, round_no=1, call_records=[usage],budget=dict(model_calls=1))
    run.p.save_snapshot(saved.path, {"data":{"identity":saved._identity(), "turns":[row]}})
    assert validate()["saved"] == 1
    for change in (dict(state="running", active=1), dict(stop_reason="user_pause"),
                   dict(stop_reason="gateway_auth_or_quota"), dict(errors=1)):
        run.p.save_snapshot(path, {**status, **change})
        with pytest.raises(ValueError):
            validate()


def test_live_wrapper_rejects_cap_or_tool_drift_before_chat(monkeypatch):
    task = run.schedule(1)[0]
    def stub(**kwargs):
        assert kwargs["control_revision"] == 15
        assert kwargs["review_options"].mode == "challenge"
        return kwargs["call_model"](task.model, "", [], tools=tools, reasoning_effort="low", max_tokens=limit)
    monkeypatch.setattr(run.suite, "play_social_tom_episode", stub)
    for tools, limit in [(None, 3072), ([{"name":"domain"}], 32768), ([{"name":"bash"}], 32768)]:
        with pytest.raises(ValueError, match="Unexpected tool|policy drift"):
            run.play(task, {"docker_image_id":"dummy"}, model=lambda *_:pytest.fail("unexpected request"))


def test_summary_keeps_missing_and_drops_entire_item():
    def row(item, seat, arm, score):
        return dict(game="rhs", item=item, seat=seat, stage=1, other="fixed", arm=arm, score=score, seed=11)
    rows = [row("x","a","S",7), row("x","a","A+",3), row("x","b","S",3), row("x","b","A+",1),
            row("y","a","S",0), row("y","a","A+",2), row("z","a","A+",1), row("z","a","S",None)]
    pairs = list(verify.pair_rows(rows))
    result, = verify.summary(pairs)
    assert (result["pairs"], result["valid"], result["starts"]) == (4, 3, 2)
    assert (result["wins"], result["ties"], result["losses"]) == (2, 0, 1)
    assert (result["omit_min"], result["omit_max"]) == (-2, 3)
    with pytest.raises(ValueError, match="repeated"):
        list(verify.pair_rows(rows+[rows[0]]))


def test_partner_reply_uses_next_native_move_and_stops_at_terminal():
    events = [{"kind": "hanabi_move", "player": "P1", "move": {"action_type": "REVEAL_COLOR"}},
              {"kind": "hanabi_move", "player": "P0", "move": {"action_type": "PLAY"}},
              {"kind": "hanabi_terminal"}]
    assert evidence.responded("hanabi", "P1", events, 0) == "PLAY"
    assert evidence.responded("hanabi", "P0", events, 1) is None


def test_life_exhaustion_is_a_real_zero_and_preserves_progress():
    row = dict(benchmark="hanabi", evaluated_seat="P1", parse_failed=False, primary_score=0)
    aux = dict(fireworks_total=9, life_exhausted=True, misfires=3, critical_discards=1)
    events = [dict(kind="hanabi_move", player=p, life_lost=True, critical_discard=(p=="P0"))
              for p in ("P1","P0","P1")]
    trace = dict(score_raw={"auxiliary_metrics":aux}, events=events+[dict(kind="hanabi_terminal")])
    result = verify.game_statistics(row,trace)
    assert (result["fireworks_total"], result["own_life_lost"], result["partner_life_lost"]) == (9,2,1)
    with pytest.raises(ValueError, match="team score"):
        verify.game_statistics(dict(row,primary_score=9),trace)


def test_local_effects_preserve_open_branches_and_separate_discard_direction():
    rows = [
        dict(game="ct", arm="S", changed=True, local_before=None, local_after=100),
        dict(game="ct", arm="S", changed=True, local_before=50, local_after=0),
        dict(game="ct", arm="S", changed=False, local_before=0, local_after=0),
        dict(game="hanabi", arm="A+", changed=True, local_before=0, local_after=1,
             life_before=-1, life_after=0, critical_before=1, critical_after=0),
    ]
    ct, points, life, critical = verify.local_effects(rows)
    assert (ct["changed"], ct["comparable"], ct["lower"], ct["sum_delta"]) == (2, 1, 1, -50)
    assert points["sum_delta"] == life["sum_delta"] == 1
    assert critical["sum_delta"] == -1 and critical["lower"] == 1


@pytest.mark.parametrize("seat,hit", [("seeker", False), ("hider", True)])
def test_rhs_candidate_value_uses_focal_role(seat, hit):
    actions = [{"action": {"action": i}, "expected": 1-i, "terminal": False,
                "responses": [[0, .6, 1], [1, .4, -1]]} for i in (0,1)]
    table = dict(version="v", cursor=0, rows=actions)
    cmd = dict(call=1, comparison=table, result_delivered=True, comparison_committed=0)
    audit = dict(bash_audit=[cmd], action_comparison=dict(call=1, version="v", selected=0),
                 decision_review={"draft":{"action":1}, "changed":True},
                 submitted_action={"payload": {"action": 0}})
    actual = {"round": 1, "eval_payoff": 1 if hit else -1, "seeker_action": int(seat=="hider"),
              "hider_action": int(seat=="seeker")}
    est = evidence.estimate(dict(benchmark="rhs", evaluated_seat=seat), {"audit":audit,"turn_idx":1}, [actual])
    assert est["observed"] == 1 and est["top_hit"] == hit == est["actual_hit"]
    assert est["draft_hit"] != hit
    assert est["brier"] == pytest.approx(.36)
