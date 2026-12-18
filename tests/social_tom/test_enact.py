"""Tests for EnactToM Level 1 dependency probe, resilient catalog, visibility, and WSL guard."""
from __future__ import annotations

import copy
import json

import pytest

from socialrsi.adapters.benchmarks.enact import (
    HIDDEN_TASK_FIELDS,
    EnactRuntimeMissingError,
    EnactToMAdapter,
    build_seat_visible_context,
    load_enact_splits,
    load_standard_catalog,
    probe_enact_environment,
)


def test_enact_level1_probe_and_resilient_catalog() -> None:
    probe = probe_enact_environment()
    assert probe["benchmark"] == "enact"
    assert probe["level1_ready"] is True
    assert probe["code_present"] is True
    assert probe["dataset_present"] is True
    assert isinstance(probe["missing_items"], list)
    assert "recovery_command_wsl" in probe and "enacttom-habitat" in probe["recovery_command_wsl"]

    # Resilient line-by-line load must retain all 150 Standard rows without dropping heterogeneous schemas.
    all_std = load_standard_catalog(two_agent_only=False)
    assert len(all_std) == 150

    two_agent = load_standard_catalog(two_agent_only=True)
    assert len(two_agent) == 51
    assert sum(1 for t in two_agent if t.category == "cooperative") == 39
    assert sum(1 for t in two_agent if t.category == "mixed") == 12


def test_enact_disjoint_2agent_splits_and_deterministic_seat_selection() -> None:
    splits = load_enact_splits()
    by_sp: dict[str, set[str]] = {}
    for s in splits:
        by_sp.setdefault(s.split, set()).add(s.task_id)
        assert s.evaluated_seat in ("agent_0", "agent_1")
    assert len(by_sp["smoke"]) == 2
    assert len(by_sp["offline_dev"]) == 4
    assert len(by_sp["screen"]) == 4
    all_sets = list(by_sp.values())
    for i in range(len(all_sets)):
        for j in range(i + 1, len(all_sets)):
            assert all_sets[i].isdisjoint(all_sets[j])


def test_enact_strict_standard_visibility_no_leakage_and_baseline_guard() -> None:
    adapter = EnactToMAdapter()
    mixed_rec = next(r for r in load_standard_catalog(two_agent_only=True) if r.category == "mixed")
    seat = mixed_rec.evaluated_seat
    other_seats = [a for a in mixed_rec.agent_ids if a != seat]
    assert len(other_seats) == 1
    other = other_seats[0]

    rec_mut = copy.deepcopy(mixed_rec)
    raw_mut = copy.deepcopy(rec_mut.raw)
    if isinstance(raw_mut.get("agent_secrets"), dict):
        raw_mut["agent_secrets"][other] = ["LEAKED_SECRET_MUST_NEVER_APPEAR"]
    raw_mut["problem_pddl"] = "(define (problem MUTATED_SECRET_GOAL))"
    raw_mut["functional_goal_pddl"] = "(and (MUTATED_FUNCTIONAL_GOAL))"
    raw_mut["golden_trajectory"] = [{"actions": [{"agent": other, "action": "MUTATED_GOLDEN"}]}]
    raw_mut["literal_tom_probes"] = [{"expected_response": {"predicate": "MUTATED_PROBE", "holds": True}}]
    rec_mut = type(mixed_rec)(
        task_id=mixed_rec.task_id,
        title=mixed_rec.title,
        category=mixed_rec.category,
        scene_id=mixed_rec.scene_id,
        episode_id=mixed_rec.episode_id,
        task_instruction=mixed_rec.task_instruction,
        num_agents=mixed_rec.num_agents,
        agent_ids=mixed_rec.agent_ids,
        evaluated_seat=mixed_rec.evaluated_seat,
        other_seats=mixed_rec.other_seats,
        tom_level=mixed_rec.tom_level,
        mechanics=mixed_rec.mechanics,
        raw=raw_mut,
    )

    ctx1 = build_seat_visible_context(mixed_rec, seat, diagnostic_baseline=False)
    ctx2 = build_seat_visible_context(rec_mut, seat, diagnostic_baseline=False)
    assert ctx1 == ctx2
    serialized = json.dumps(ctx1, ensure_ascii=False)
    for hidden_key in HIDDEN_TASK_FIELDS:
        assert hidden_key not in ctx1
    assert "MUTATED_SECRET" not in serialized
    assert "LEAKED_SECRET" not in serialized

    # Verify adapter render_turn_prompt and SeatView invariance using mutated EnactState.
    s1_state = adapter.initialize({"item_id": mixed_rec.task_id, "level1_catalog_only": True}, seed=1)
    s2_state = copy.deepcopy(s1_state)
    object.__setattr__(s2_state, "record", rec_mut)
    assert adapter.seat_view(s1_state, seat).extra_visible == adapter.seat_view(s2_state, seat).extra_visible
    assert adapter.render_turn_prompt(s1_state, seat) == adapter.render_turn_prompt(s2_state, seat)

    # Disallow baseline oracle mode on arm A ("text_base").
    with pytest.raises(ValueError, match="text_base"):
        adapter.initialize({
            "item_id": mixed_rec.task_id,
            "level1_catalog_only": True,
            "diagnostic_baseline": True,
            "arm": "text_base",
        })


def test_enact_level2_fail_closed_or_native_scripted_turns(tmp_path) -> None:
    probe = probe_enact_environment()
    adapter = EnactToMAdapter()
    if not probe["level2_ready"]:
        with pytest.raises(EnactRuntimeMissingError) as exc_info:
            adapter.initialize({"item_id": load_enact_splits(split="smoke")[0].task_id}, seed=1)
        assert "Missing" in str(exc_info.value) or "missing" in str(exc_info.value)
        pytest.skip("EnactToM Level 2/3 Habitat assets not installed in WSL Ubuntu-22.04")
    from socialrsi.experiments import enact
    from types import SimpleNamespace

    result = enact.run_batch(SimpleNamespace(subcommand="smoke", run_dir=tmp_path, split="smoke",
                                            arms=["A"], limit=1, no_progress=True))
    assert result["summary"]["scorable"] == 1
    assert result["summary"]["run_mode"] == "offline_scripted"


def test_enact_host_contract_handles_native_order_without_cross_seat_leak(monkeypatch):
    from socialrsi.adapters.benchmarks.enact import adapter as enact_adapter
    from socialrsi.experiments import enact
    from socialrsi.experiments.social_tom_suite import play_social_tom_episode
    from socialrsi.workspace.shell import input_files
    from types import SimpleNamespace

    class Session:
        def start(self):
            pass

        def reset_task(self, **kwargs):
            assert kwargs["max_steps"] == 20
            return next(replies)

        def step(self, **kwargs):
            calls.append(kwargs)
            return next(replies)

        def close(self):
            calls.append("closed")

    monkeypatch.setattr(enact_adapter, "EnactWslSession", Session)
    episodes = enact.plan(SimpleNamespace(split="screen", arms=["A"]), run_mode="offline_scripted")
    for ep in episodes:
        a = ep.evaluated_seat
        b = "agent_1" if a == "agent_0" else "agent_0"
        calls = []
        replies = iter([
            {"kind": "decision", "seat": b, "prompt": "private_partner"},
            {"kind": "perception", "seat": b, "prompt": "tool task"},
            {"kind": "decision", "seat": a, "prompt": "private_self", "messages": [{"from": b, "text": "hi"}]},
            {"kind": "probe", "seat": a, "prompt": "terminal probe"},
            {"kind": "terminal", "turns": 1, "functional_success": False, "literal_tom_probe_score": 0.5},
        ])

        def model(m, system, messages, **kw):
            if kw.get("_role") == "partner":
                assert "private_partner" in str(messages) and "private_self" not in str(messages)
            if kw.get("_role") == "evaluated":
                assert "private_self" in str(messages) and "private_partner" not in str(messages)
            return enact.scripted_enact(m, system, messages, **kw)

        class Adapter(EnactToMAdapter):
            def execute_action(self, state, action):
                if action.seat == a:
                    files = input_files(**self.shell_projection(state, a, 1))
                    assert "private_partner" not in str(files) and "private_self" in str(files)
                return super().execute_action(state, action)

        record, trace = play_social_tom_episode(episode=ep, adapter_factory=lambda _: Adapter(), call_model=model,
                                                 partner_controller_factory=enact.EnactController)
        assert [x["kind"] for x in calls[:-1]] == ["decision", "perception", "decision", "probe"]
        assert calls[-1] == "closed"
        assert record["primary_score"] == 0.0 and record["effective_decisions"] == 1
        assert record["auxiliary_metrics"]["literal_tom_probe_score"] == 0.5
        assert record["model_calls"] == 4 and trace["events"][-1]["kind"] == "enact_terminal"
