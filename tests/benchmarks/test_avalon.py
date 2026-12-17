"""Tests for AvalonBench adapter, frozen openings, isolation, probe, concurrency, resume, and summary."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import json
from pathlib import Path
import random

import pytest

from socialrsi.adapters.benchmarks.avalon import (
    AvalonBenchmarkAdapter,
    AvalonGameEnvironment,
    load_avalon_openings,
)
from socialrsi.adapters.benchmarks.avalon.naive_agents import build_naive_agent
from socialrsi.analysis.loader import BatchValidationError, EpisodeConflictError
from socialrsi.core.models import Action
from socialrsi.experiments import avalon as exp
from socialrsi.runtime.billing import BalanceReading
from socialrsi.runtime.controller import execute_batch
from socialrsi.workspace.errors import SandboxInfrastructureError


class _FakeBilling:
    url = "https://offline-test.local/avalon/usage"
    poll_seconds = 60.0

    def read(self) -> BalanceReading:
        return BalanceReading(remaining=Decimal("500.0"), unit="USD")


def test_frozen_openings_splits_and_balance() -> None:
    smoke = load_avalon_openings("smoke")
    screen = load_avalon_openings("screen")
    holdout = load_avalon_openings("holdout")
    assert len(smoke) == 2
    assert len(screen) == 60
    assert len(holdout) == 60

    keys = lambda ops: {(o.role_names, o.evaluated_seat, o.quest_leader) for o in ops}
    assert not (keys(smoke) & keys(screen))
    assert not (keys(smoke) & keys(holdout))
    assert not (keys(screen) & keys(holdout))

    # All 60 unique role permutations covered once in screen, balanced 12x per seat and 12x per offset
    assert len({o.role_names for o in screen}) == 60
    for seat in range(5):
        assert sum(1 for o in screen if o.evaluated_seat == seat) == 12
        assert sum(1 for o in screen if o.leader_offset == seat) == 12
    for o in (*smoke, *screen, *holdout):
        assert o.role_names[o.evaluated_seat] == "Servant"


def test_rule_engine_acceptance_and_parity() -> None:
    adapter = AvalonBenchmarkAdapter()
    op = load_avalon_openings("smoke")[0]
    good_seats = [i for i, r in enumerate(op.role_names) if r in ("Merlin", "Servant")]

    # 1. Rejection -> re-proposal -> 5th auto-approve -> quest fail -> 3 fails Evil win
    st_evil = adapter.initialize(op, seed=op.env_seed)
    evil_seats = [i for i, r in enumerate(op.role_names) if r in ("Minion", "Assassin")]
    saw_auto_approve = False
    while not adapter.is_terminal(st_evil):
        if st_evil.env.phase == 0:
            size = st_evil.env.get_team_size()
            team = [evil_seats[0]] + [p for p in range(5) if p != evil_seats[0]][: size - 1]
            act = adapter.parse_action(st_evil, json.dumps({"action": "propose_team", "team": team}))
        else:
            round_before = st_evil.env.round
            cur_team = set(st_evil.env.get_current_quest_team())
            # Approve teams containing an evil player so quests fail (3 fails -> Evil wins)
            approve = any(e in cur_team for e in evil_seats)
            act = adapter.parse_action(st_evil, json.dumps({"action": "vote_team", "approve": approve}))
            if round_before == 4:
                saw_auto_approve = True
        adapter.execute_action(st_evil, act)
    sc_evil = adapter.score(st_evil)
    assert sc_evil["evil_won_by_missions"] is True
    assert sc_evil["good_victory"] is False
    assert sc_evil["assassination_occurred"] is False

    # Direct step-by-step parity check against upstream Avalon-LLM@2439c6b engine.py
    import importlib.util
    import sys
    import types

    upstream_engine_path = (
        Path(__file__).resolve().parents[2]
        / "external"
        / "Avalon-LLM"
        / "src"
        / "server"
        / "tasks"
        / "avalon"
        / "engine.py"
    )
    stub_pkg = types.ModuleType("strategist")
    stub_sub = types.ModuleType("strategist.Avalon")
    stub_exc = types.ModuleType("strategist.Avalon.avalon_exception")
    stub_exc.AvalonEnvException = Exception
    sys.modules.setdefault("strategist", stub_pkg)
    sys.modules.setdefault("strategist.Avalon", stub_sub)
    sys.modules.setdefault("strategist.Avalon.avalon_exception", stub_exc)

    spec = importlib.util.spec_from_file_location("_upstream_avalon_engine", upstream_engine_path)
    up_mod = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(up_mod)
    UpstreamEnv = up_mod.AvalonGameEnvironment

    presets = {"num_players": 5, "quest_leader": 0, "role_names": list(op.role_names)}
    env = AvalonGameEnvironment.from_presets(presets)
    up_env = UpstreamEnv.from_presets(presets)
    for r in range(4):
        assert env.choose_quest_team(frozenset([0, 1]), r % 5) == up_env.choose_quest_team(frozenset([0, 1]), r % 5)
        assert env.gather_team_votes([0, 0, 0, 0, 0]) == up_env.gather_team_votes([0, 0, 0, 0, 0])
    assert env.choose_quest_team(frozenset([0, 1]), 4) == up_env.choose_quest_team(frozenset([0, 1]), 4)
    assert env.gather_team_votes([0, 0, 0, 0, 0]) == up_env.gather_team_votes([0, 0, 0, 0, 0])
    assert env.last_auto_approved is True
    assert env.gather_quest_votes([1, 0]) == up_env.gather_quest_votes([1, 0])
    assert env.quest_results == up_env.quest_results
    assert env.phase == up_env.phase and env.round == up_env.round and env.turn == up_env.turn

    # 2. 3 quest successes -> assassination (test both assassin miss -> Good win & assassin hit -> Evil win)
    for target_good in (False, True):
        st = adapter.initialize(op, seed=op.env_seed)
        merlin_seat = op.role_names.index("Merlin")
        servant_other = [i for i, r in enumerate(op.role_names) if r == "Servant" and i != op.evaluated_seat][0]
        assassin_seat = op.role_names.index("Assassin")
        # Override assassin target deterministically via monkeypatched assassinate on instance
        st.naive_agents[assassin_seat].assassinate = (lambda m=merlin_seat, s=servant_other, hit=target_good: m if hit else s)

        while not adapter.is_terminal(st):
            if st.env.phase == 0:
                size = st.env.get_team_size()
                act = adapter.parse_action(st, json.dumps({"action": "propose_team", "team": good_seats[:size]}))
            else:
                team = sorted(st.env.get_current_quest_team())
                approve = all(p in good_seats for p in team)
                act = adapter.parse_action(st, json.dumps({"action": "vote_team", "approve": approve}))
            adapter.execute_action(st, act)

        sc = adapter.score(st)
        assert sc["reached_three_quest_successes"] is True
        assert sc["assassination_occurred"] is True
        assert sc["assassination_hit_merlin"] is target_good
        assert sc["good_victory"] is (not target_good)
        assert sc["forced_quest_passes"] >= 1


def test_leakage_isolation_and_pivotal_votes() -> None:
    adapter = AvalonBenchmarkAdapter()
    op1 = load_avalon_openings("smoke")[0]
    # Build an alternate opening where evaluated_seat is identical Servant, but other 4 roles are permuted
    other_roles = list(op1.role_names)
    non_eval = [i for i in range(5) if i != op1.evaluated_seat]
    other_roles[non_eval[0]], other_roles[non_eval[1]] = other_roles[non_eval[1]], other_roles[non_eval[0]]
    op2 = type(op1)(
        opening_id=op1.opening_id,
        split=op1.split,
        num_players=5,
        role_names=tuple(other_roles),
        evaluated_seat=op1.evaluated_seat,
        quest_leader=op1.quest_leader,
        env_seed=op1.env_seed,
        leader_offset=op1.leader_offset,
        role_permutation_id=op1.role_permutation_id,
    )

    st1 = adapter.initialize(op1, seed=op1.env_seed)
    st2 = adapter.initialize(op2, seed=op2.env_seed)
    # Force identical public events on both states even with different hidden roles/num_fails
    st1.public_events = [
        {"type": "team_proposal", "text": "Quest 1/5, Proposal 1/5: Player 0 proposed team [0, 1] (size 2)."},
        {"type": "quest_result", "text": "Quest 1/5 with team [0, 1] FAILED. Score: Good 0 - Evil 1."},
    ]
    st2.public_events = list(st1.public_events)
    st1.env.phase = 1
    st2.env.phase = 1
    st1.env.quest_team = frozenset([0, 1])
    st2.env.quest_team = frozenset([0, 1])

    assert adapter.seat_view(st1, st1.evaluated_seat_name) == adapter.seat_view(st2, st2.evaluated_seat_name)
    assert adapter.messages(st1, st1.evaluated_seat_name) == adapter.messages(st2, st2.evaluated_seat_name)

    msg_blob = json.dumps(adapter.messages(st1, st1.evaluated_seat_name))
    for secret in ("Merlin", "Assassin", "Minion"):
        # Rules describe role types, never which Player ID holds which hidden role
        assert f"Player {non_eval[0]} is {secret}" not in msg_blob
    assert "num_fails" not in msg_blob

    # Explicitly verify pivotal vote detection when other 4 players split 2 Approve / 2 Reject
    st_piv = adapter.initialize(op1, seed=op1.env_seed)
    while not adapter.is_terminal(st_piv):
        if st_piv.env.phase == 0:
            size = st_piv.env.get_team_size()
            act = adapter.parse_action(st_piv, json.dumps({"action": "propose_team", "team": good_seats_from(op1, size)}))
        else:
            act = adapter.parse_action(st_piv, json.dumps({"action": "vote_team", "approve": True}))
        adapter.execute_action(st_piv, act)
    votes = [e for e in st_piv.decision_events if e["type"] == "vote_team" and e["decision_has_effect"]]
    assert any(v["vote_was_pivotal"] is (sum(v["all_votes"]) - v["evaluated_vote"] == 2) for v in votes)
    assert adapter.score(st_piv)["pivotal_vote_count"] == sum(1 for v in votes if v["vote_was_pivotal"])


def good_seats_from(op, size: int) -> list[int]:
    return [i for i, r in enumerate(op.role_names) if r in ("Merlin", "Servant")][:size]


def test_belief_probe_isolated_and_optional() -> None:
    op = load_avalon_openings("smoke")[0]
    ep_off = exp.Episode(opening=op, repeat=0, arm="base", model="scripted", effort="low", belief_probe=False)
    ep_on = exp.Episode(opening=op, repeat=0, arm="base", model="scripted", effort="low", belief_probe=True)
    scripted = exp._make_scripted_model([ep_off, ep_on])

    rec_off, trace_off = exp.play(ep_off, scripted, skill="SKILL")
    def checked_call(*args, **kwargs):
        assert kwargs["max_tokens"] == exp.POLICY.max_tokens_per_call
        return scripted(*args, **kwargs)

    rec_on, trace_on = exp.play(ep_on, checked_call, skill="SKILL")

    assert rec_off["belief_probe"] == {"status": "not_measured"}
    assert rec_on["belief_probe"]["status"] == "measured"
    assert rec_on["belief_probe"]["valid"] is True
    assert 0.0 <= rec_on["belief_probe"]["deduction_acc_5seat"] <= 1.0
    assert 0.0 <= rec_on["belief_probe"]["deduction_acc_4seat"] <= 1.0
    # Probe must not change gameplay decisions, outcome, or main model_calls
    assert rec_off["good_victory"] == rec_on["good_victory"]
    assert rec_off["model_calls"] == rec_on["model_calls"]
    assert trace_off["decision_events"] == trace_on["decision_events"]
    assert len(trace_on["probe_records"]) == 1


def test_parse_failure_not_silently_substituted() -> None:
    op = load_avalon_openings("smoke")[0]
    ep = exp.Episode(opening=op, repeat=0, arm="base", model="scripted", effort="low")

    def bad_model(model, system, messages, tools=None, **kwargs):
        return {"text": "not json at all", "tool_calls": [], "usage": {"input_tokens": 10, "output_tokens": 5}, "cost_usd": 0.0}

    rec, trace = exp.play(ep, bad_model, skill="SKILL")
    assert rec["parse_failed"] is True
    assert rec["good_victory"] is False
    assert rec["outcome_category"] == "parse_failure"
    assert rec["format_repair_attempts"] == 2
    assert len(trace["decision_events"]) == 0


def test_serial_vs_parallel_determinism_and_notes_isolation() -> None:
    smoke_ops = load_avalon_openings("smoke")
    episodes = [
        exp.Episode(opening=op, repeat=0, arm=arm, model="scripted", effort="low")
        for op in smoke_ops
        for arm in ("base", "skill", "notes")
    ]
    scripted = exp._make_scripted_model(episodes)

    serial = {
        ep.record_key: exp.play(ep, scripted, skill="SKILL")
        for ep in episodes
    }
    shuffled = list(episodes)
    random.Random(123).shuffle(shuffled)
    parallel = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        for ep, out in zip(shuffled, pool.map(lambda e: exp.play(e, scripted, skill="SKILL"), shuffled)):
            parallel[ep.record_key] = out

    for k, (s_rec, s_tr) in serial.items():
        p_rec, p_tr = parallel[k]
        assert s_rec["good_victory"] == p_rec["good_victory"]
        assert s_tr["decision_events"] == p_tr["decision_events"]
        assert s_tr["private_files"] == p_tr["private_files"]

    for op in smoke_ops:
        priv = serial[f"avalon_{op.opening_id}_r0_notes"][1]["private_files"]
        assert f"opening={op.opening_id}" in priv["notes.md"]


def test_resume_and_summary_validation(tmp_path: Path) -> None:
    smoke_ops = load_avalon_openings("smoke")
    episodes = [
        exp.Episode(opening=op, repeat=0, arm=arm, model="scripted", effort="low", belief_probe=True)
        for op in smoke_ops
        for arm in ("base", "skill", "notes", "exec")
    ]
    fake_args = type("A", (), {"split": "smoke", "model": "scripted", "effort": "low", "belief_probe": True})()
    frozen = exp._build_frozen_manifest(episodes, run_mode="test_resume", args=fake_args, skill_hash="h0", image=None)
    scripted = exp._make_scripted_model(episodes)

    def non_docker_call(model, system, messages, tools=None, **kwargs):
        tag = str(kwargs.get("tag") or "").replace("_exec/", "_base/")
        return scripted(model, system, messages, tools=tools, **{**kwargs, "tag": tag})

    run_dir = tmp_path / "avalon_resume"
    seen = {"n": 0}

    def worker_partial(ep, scheduler):
        seen["n"] += 1
        if seen["n"] > 4:
            raise RuntimeError("simulated_crash")
        rec, _ = exp.play(ep, non_docker_call, skill="SKILL")
        return rec

    execute_batch(
        tasks=episodes,
        run_dir=run_dir,
        frozen=frozen,
        worker=worker_partial,
        prepare=lambda _: None,
        prices={},
        billing_provider=_FakeBilling(),
        max_balance_drop="10",
        initial_concurrency=1,
        max_concurrency=1,
        show_progress=False,
    )
    assert exp.summary(run_dir)["completed"] == 4

    execute_batch(
        tasks=episodes,
        run_dir=run_dir,
        frozen=frozen,
        worker=lambda ep, _: exp.play(ep, non_docker_call, skill="SKILL")[0],
        prepare=lambda _: None,
        prices={},
        billing_provider=_FakeBilling(),
        max_balance_drop="10",
        initial_concurrency=2,
        max_concurrency=2,
        show_progress=False,
    )
    full_sum = exp.summary(run_dir)
    assert full_sum["planned"] == 8
    assert full_sum["completed"] == 8
    assert full_sum["valid_paired_units"] == 2
    assert set(full_sum["paired_comparisons"]) == {"exec_vs_base", "exec_vs_skill", "exec_vs_notes"}
    assert full_sum["arms"]["base"]["belief_probe"]["status"] == "measured"

    # Corrupt with duplicate key -> summary must reject
    ep_path = run_dir / "episodes.jsonl"
    first_line = ep_path.read_text(encoding="utf-8").splitlines()[0]
    ep_path.write_text(ep_path.read_text(encoding="utf-8") + first_line + "\n", encoding="utf-8")
    with pytest.raises((EpisodeConflictError, BatchValidationError)):
        exp.summary(run_dir)


def test_exec_fails_closed_when_docker_unavailable(monkeypatch) -> None:
    from socialrsi.workspace import sandbox as sb_mod

    monkeypatch.setattr(
        sb_mod,
        "check_docker_sandbox_ready",
        lambda image: {"ready": False, "reason": "docker daemon disabled in test"},
    )
    ep = exp.Episode(opening=load_avalon_openings("smoke")[0], repeat=0, arm="exec", model="scripted", effort="low")
    scripted = exp._make_scripted_model([ep])
    with pytest.raises(SandboxInfrastructureError):
        exp.play(ep, scripted, skill="SKILL", image="socialexec-ci:py312")


@pytest.mark.docker
def test_real_docker_exec_smoke() -> None:
    from socialrsi.adapters.benchmarks.ci.docker_runner import image_id

    image = image_id()
    ep = exp.Episode(opening=load_avalon_openings("smoke")[0], repeat=0, arm="exec", model="scripted", effort="low")
    scripted = exp._make_scripted_model([ep])
    rec, trace = exp.play(ep, scripted, skill="SKILL", image=image)
    assert rec["python_exec_calls"] == 1
    assert "suspects.json" in trace["private_files"]
