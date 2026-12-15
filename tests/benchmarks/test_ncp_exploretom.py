"""Tests for NCP-ExploreToM adapter, dataset, isolation, concurrency, resume, and summary."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
import json
from pathlib import Path
import random

import pytest

from socialrsi.adapters.benchmarks.ncp_exploretom import (
    NCPExploreToMAdapter,
    load_ncp_tasks,
)
from socialrsi.adapters.benchmarks.ncp_exploretom.upstream import load_upstream_modules
from socialrsi.analysis.loader import BatchValidationError, EpisodeConflictError
from socialrsi.core.models import Action
from socialrsi.experiments import ncp_exploretom as exp
from socialrsi.runtime.billing import BalanceReading
from socialrsi.runtime.controller import execute_batch
from socialrsi.workspace.errors import SandboxInfrastructureError


class _FakeBilling:
    url = "https://offline-test.local/ncp/usage"
    poll_seconds = 60.0

    def read(self) -> BalanceReading:
        return BalanceReading(remaining=Decimal("500.0"), unit="USD")


def test_frozen_dataset_splits_and_reference_replay() -> None:
    smoke = load_ncp_tasks("smoke")
    screen = load_ncp_tasks("screen")
    holdout = load_ncp_tasks("holdout")
    assert len(smoke) == 2
    assert len(screen) == 60
    assert len(holdout) > 0

    # Strictly disjoint goal IDs and goal signatures across splits
    smoke_sigs = {t.goal_signature for t in smoke}
    screen_sigs = {t.goal_signature for t in screen}
    holdout_sigs = {t.goal_signature for t in holdout}
    assert not (smoke_sigs & screen_sigs)
    assert not (smoke_sigs & holdout_sigs)
    assert not (screen_sigs & holdout_sigs)

    # Screen covers all 5 contexts evenly (12 each) and focuses on false-belief tasks
    ctx_counts: dict[str, int] = {}
    for t in screen:
        assert t.belief_composition != "true_belief"
        assert t.goal_length in (2, 3)
        ctx_counts[t.context_name] = ctx_counts.get(t.context_name, 0) + 1
    assert len(ctx_counts) == 5
    assert all(v == 12 for v in ctx_counts.values())

    # Replay smoke + screen reference solutions through our adapter.
    # Note: upstream solve_goal.py passes DummyContainer to move_object_room in 19/60 screen tasks,
    # whereas belief_world_tool.py rejects containers in move_object_room; verify both cleanly.
    adapter = NCPExploreToMAdapter()
    for t in smoke:
        assert t.reference_replay_ok, f"Smoke reference replay failed for {t.goal_id}"
    for t in (*smoke, *screen):
        st = adapter.initialize(t, seed=0)
        for idx, act_spec in enumerate(t.reference_solution, 1):
            act = Action(
                kind="native_tool",
                seat="controller",
                name=act_spec["action"],
                payload=dict(act_spec["args"]),
                round_no=idx,
            )
            adapter.execute_action(st, act)
        sc = adapter.score(st)
        if t.reference_replay_ok:
            assert sc["pass"] is True
            assert sc["score"] == 1.0
            assert sc["native_calls_used"] == t.solution_length
        else:
            assert sc["validation_error_calls"] >= 1
            assert sc["native_calls_used"] < t.solution_length


def test_all_legal_references_replay_through_public_actions() -> None:
    adapter = NCPExploreToMAdapter()
    tasks = load_ncp_tasks()
    assert len(tasks) == 232
    for task in tasks:
        state = adapter.initialize(task)
        original = json.dumps(task.reference_solution)
        for step in task.legal_reference_solution():
            action = adapter.parse_action(state, json.dumps(step))
            adapter.execute_action(state, action)
        assert json.dumps(task.reference_solution) == original
        score = adapter.score(state)
        assert score["pass"] and score["native_calls_used"] == task.solution_length, task.goal_id
        assert score["validation_error_calls"] == score["native_failed_calls"] == 0


def test_runtime_pin_detects_modified_source(tmp_path, monkeypatch) -> None:
    from socialrsi.adapters.benchmarks.ncp_exploretom import upstream

    lock = json.loads(upstream.RUNTIME_LOCK.read_text(encoding="utf-8"))
    for name in lock:
        dest = tmp_path / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        data = (upstream.UPSTREAM_ROOT / name).read_bytes().replace(b"\r\n", b"\n")
        dest.write_bytes(data.replace(b"\n", b"\r\n"))
    monkeypatch.setattr(upstream, "UPSTREAM_ROOT", tmp_path)
    assert upstream.verify_upstream_checkout() == upstream.UPSTREAM_COMMIT
    (tmp_path / "belief_tracker.py").write_bytes(b"# changed")
    with pytest.raises(RuntimeError, match="belief_tracker.py"):
        upstream.verify_upstream_checkout()


def test_acceptance_cases_and_upstream_parity() -> None:
    adapter = NCPExploreToMAdapter()
    screen = load_ncp_tasks("screen")
    mods = load_upstream_modules()

    # 1. Missing last subgoal -> fail
    t0 = screen[0]
    st_miss = adapter.initialize(t0, seed=0)
    assert len(t0.reference_solution) >= 2
    for idx, act_spec in enumerate(t0.reference_solution[:-1], 1):
        adapter.execute_action(
            st_miss, Action("native_tool", "controller", act_spec["action"], dict(act_spec["args"]), idx)
        )
    adapter.execute_action(st_miss, Action("finish", "controller", "finish", {}, len(t0.reference_solution)))
    sc_miss = adapter.score(st_miss)
    assert sc_miss["pass"] is False
    assert sc_miss["termination_reason"] == "model_finish"

    # 2. Satisfied then lost: finish a task, then undo a goal by moving a person out of target room
    room_task = next(
        t for t in screen if any(sg["class"] == "RoomLocationGoal" for sg in t.subgoals)
    )
    st_lost = adapter.initialize(room_task, seed=0)
    for idx, act_spec in enumerate(room_task.reference_solution, 1):
        adapter.execute_action(
            st_lost, Action("native_tool", "controller", act_spec["action"], dict(act_spec["args"]), idx)
        )
    # Find a RoomLocationGoal person/object and break it
    people = adapter._entity_names(st_lost, "person")
    rooms = adapter._entity_names(st_lost, "room")
    target_person = next(p for p in people if p != mods["LLM_CHARACTER_NAME"])
    cur_room = st_lost.raw_bt.world_state.get(target_person, st_lost.raw_bt.ROOM_LOCATION)
    if cur_room and not str(cur_room).startswith("not("):
        adapter.execute_action(
            st_lost,
            Action("native_tool", "controller", "leave_room", {"person": target_person, "location": cur_room}, 99),
        )
    else:
        adapter.execute_action(
            st_lost,
            Action("native_tool", "controller", "enter_room", {"person": target_person, "room": rooms[-1]}, 99),
        )
    # Also verify all-satisfied does NOT terminate early without finish or budget hit
    assert st_lost.counting_bt.call_count <= st_lost.max_native_calls
    sc_lost = adapter.score(st_lost)
    assert sc_lost["all_satisfied_ever"] is True

    # 3. Second-order belief desync task exists and fails if witness leaves before state change
    so_task = next(t for t in screen if t.belief_order == "has_second_order")
    st_so = adapter.initialize(so_task, seed=0)
    # Only run first step then finish -> second-order belief cannot be formed
    first = so_task.reference_solution[0]
    adapter.execute_action(st_so, Action("native_tool", "controller", first["action"], dict(first["args"]), 1))
    adapter.execute_action(st_so, Action("finish", "controller", "finish", {}, 2))
    assert adapter.score(st_so)["pass"] is False

    # 4. Bystander leaves room then object changes -> 1st order belief remains old value (parity with raw bt)
    st_p = adapter.initialize(t0, seed=0)
    raw_bt = mods["FullBeliefTracker"]()
    ctx = st_p.context
    mods["initialise_bt_for_framing"](st_p.goal, ctx, raw_bt)
    counting_raw = mods["CallCountingBeliefTracker"](raw_bt)
    room0 = ctx[mods["dummy_classes"]["DummyRoom"](0)]
    room_alt = adapter._entity_names(st_p, "room")[-1]
    bystander = next(p for p in adapter._entity_names(st_p, "person") if p != mods["LLM_CHARACTER_NAME"])
    obj = adapter._entity_names(st_p, "object")[0]

    seq = [
        ("leave_room", {"person": bystander, "location": room0}),
        ("move_object_room", {"obj": obj, "new_room": room_alt}),
    ]
    for idx, (aname, aargs) in enumerate(seq, 1):
        adapter.execute_action(st_p, Action("native_tool", "controller", aname, aargs, idx))
    counting_raw.leave_room(bystander, room0)
    counting_raw.move_object_room(mods["LLM_CHARACTER_NAME"], obj, room_alt)
    assert st_p.counting_bt.call_count == counting_raw.call_count == 2
    assert st_p.raw_bt.first_order_beliefs[bystander].get(obj, "room_location") == room0
    assert raw_bt.first_order_beliefs[bystander].get(obj, "room_location") == room0

    # 5. Invalid entity (uncounted) vs valid failed action (counted) & catch-all message cap
    st_err = adapter.initialize(t0, seed=0)
    adapter.execute_action(
        st_err, Action("native_tool", "controller", "enter_room", {"person": "NO_SUCH_PERSON", "room": room0}, 1)
    )
    assert st_err.counting_bt.call_count == 0
    assert st_err.validation_error_calls == 1
    assert "Error:" in st_err.action_log[-1]["receipt"]
    # Already in room0 -> valid entity, fails precondition, DOES increment call_count
    adapter.execute_action(
        st_err, Action("native_tool", "controller", "enter_room", {"person": bystander, "room": room0}, 2)
    )
    assert st_err.counting_bt.call_count == 1
    assert st_err.native_failed_calls == 1
    assert "Failed:" in st_err.action_log[-1]["receipt"]

    # Catch-all message cap with repeated validation errors
    while not adapter.is_terminal(st_err):
        adapter.execute_action(
            st_err, Action("native_tool", "controller", "enter_room", {"person": "BAD", "room": room0}, 9)
        )
    sc_err = adapter.score(st_err)
    assert sc_err["termination_reason"] == "max_messages_reached"
    assert sc_err["native_calls_used"] == 1


def test_leakage_isolation_between_hidden_tracker_states() -> None:
    adapter = NCPExploreToMAdapter()
    task = load_ncp_tasks("smoke")[0]
    st1 = adapter.initialize(task, seed=0)
    st2 = adapter.initialize(task, seed=0)
    # Mutate hidden internal beliefs on st2 only
    for p_state in st2.raw_bt.first_order_beliefs.values():
        p_state.update("SECRET_OBJ", "room_location", "SECRET_ROOM")
    assert adapter.seat_view(st1, "controller") == adapter.seat_view(st2, "controller")
    assert adapter.messages(st1, "controller") == adapter.messages(st2, "controller")
    msg_blob = json.dumps(adapter.messages(st1, "controller"))
    assert "reference_solution" not in msg_blob
    assert "SECRET_ROOM" not in msg_blob


def test_serial_vs_parallel_determinism_and_notes_isolation() -> None:
    smoke_tasks = load_ncp_tasks("smoke")
    episodes = [
        exp.Episode(task=smoke_tasks[i], repeat=0, arm=arm, model="scripted", effort="low")
        for i in range(2)
        for arm in ("base", "skill", "notes")
    ]
    scripted = exp._make_scripted_model(episodes)

    serial_records = {}
    for ep in episodes:
        rec, trace = exp.play(ep, scripted, skill="SKILL_TEXT")
        serial_records[ep.record_key] = (rec, trace["action_log"], trace["private_files"])

    shuffled = list(episodes)
    random.Random(99).shuffle(shuffled)
    parallel_records = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        for ep, (rec, trace) in zip(shuffled, pool.map(lambda e: exp.play(e, scripted, skill="SKILL_TEXT"), shuffled)):
            parallel_records[ep.record_key] = (rec, trace["action_log"], trace["private_files"])

    for key in serial_records:
        s_rec, s_log, s_priv = serial_records[key]
        p_rec, p_log, p_priv = parallel_records[key]
        assert s_rec["pass"] == p_rec["pass"]
        assert s_rec["native_calls_used"] == p_rec["native_calls_used"]
        assert s_log == p_log
        assert s_priv == p_priv

    # Notes isolation across episodes using same filename private/notes.md
    for i, t in enumerate(smoke_tasks):
        k = f"ncp_{t.goal_id}_r0_notes"
        priv = serial_records[k][2]
        assert f"goal={t.goal_id}" in priv["notes.md"]
        other = smoke_tasks[1 - i].goal_id
        assert other not in priv["notes.md"]
        assert serial_records[f"ncp_{t.goal_id}_r0_base"][2] == {}


def test_resume_and_summary_validation(tmp_path: Path) -> None:
    smoke_tasks = load_ncp_tasks("smoke")
    episodes = [
        exp.Episode(task=t, repeat=0, arm=arm, model="scripted", effort="low")
        for t in smoke_tasks
        for arm in ("base", "skill", "notes", "exec")
    ]
    fake_args = type("A", (), {"split": "smoke", "model": "scripted", "effort": "low"})()
    frozen = exp._build_frozen_manifest(episodes, run_mode="test_resume", args=fake_args, skill_hash="h0", image=None)
    scripted = exp._make_scripted_model(episodes)

    # Use non-docker exec behavior in pure offline unit test by replacing play's exec call with notes-like scripted call
    def non_docker_call(model, system, messages, tools=None, **kwargs):
        tag = str(kwargs.get("tag") or "").replace("_exec/", "_base/")
        return scripted(model, system, messages, tools=tools, **{**kwargs, "tag": tag})

    run_dir = tmp_path / "ncp_resume"
    counter = {"n": 0}

    def worker_partial(ep, scheduler):
        counter["n"] += 1
        if counter["n"] > 5:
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
    partial_sum = exp.summary(run_dir)
    assert partial_sum["completed"] == 5
    assert partial_sum["valid_paired_units"] < 2
    assert len(partial_sum["incomplete_pair_units"]) >= 1

    # Resume remaining 3 episodes without duplicating the first 5
    def worker_full(ep, scheduler):
        rec, _ = exp.play(ep, non_docker_call, skill="SKILL")
        return rec

    execute_batch(
        tasks=episodes,
        run_dir=run_dir,
        frozen=frozen,
        worker=worker_full,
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
    ep = exp.Episode(task=load_ncp_tasks("smoke")[0], repeat=0, arm="exec", model="scripted", effort="low")
    scripted = exp._make_scripted_model([ep])
    with pytest.raises(SandboxInfrastructureError):
        exp.play(ep, scripted, skill="SKILL", image="socialexec-ci:py312")


@pytest.mark.docker
def test_real_docker_exec_smoke(tmp_path: Path) -> None:
    from socialrsi.adapters.benchmarks.ci.docker_runner import image_id

    image = image_id()
    ep = exp.Episode(task=load_ncp_tasks("smoke")[0], repeat=0, arm="exec", model="scripted", effort="low")
    scripted = exp._make_scripted_model([ep])
    rec, trace = exp.play(ep, scripted, skill="SKILL", image=image)
    assert rec["pass"] is True
    assert rec["python_exec_calls"] == 1
    assert "plan.txt" in trace["private_files"]
