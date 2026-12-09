"""Tests for benchmark loaders and pairing integrity."""

from __future__ import annotations

from collections import Counter

from socialrsi.benchmarks.avalon import AvalonAdapter
from socialrsi.benchmarks.simpletom import SimpleToMAdapter
from socialrsi.benchmarks.tombench import DEFAULT_ACTION_BELIEF_TASKS, ToMBenchAdapter


def test_simpletom_full_pairing_and_balance():
    adapter = SimpleToMAdapter()
    items = adapter.load_items(prompt_mode="baseline")
    assert len(items) == 3441

    by_task = Counter(it.task for it in items)
    assert dict(by_task) == {"mental_state": 1147, "behavior": 1147, "judgment": 1147}

    scenarios_per_task = {
        t: {it.scenario_id for it in items if it.task == t}
        for t in ("mental_state", "behavior", "judgment")
    }
    assert scenarios_per_task["mental_state"] == scenarios_per_task["behavior"] == scenarios_per_task["judgment"]


def test_simpletom_oracle_reminder_no_target_leakage():
    adapter = SimpleToMAdapter()
    items = adapter.load_items(prompt_mode="oracle_reminder", tasks=["behavior", "judgment"], limit=5, seed=42)
    assert len(items) == 10
    for it in items:
        user_msg = it.messages[1]["content"]
        assert "Is " in user_msg and "aware" in user_msg
        assert "Answer: (" in user_msg
        assert it.metadata["reminder_status"] == "oracle_gold"
        # Behavior/judgment question appears AFTER the mental-state reminder block
        ms_pos = user_msg.index("Answer: (")
        target_pos = user_msg.rindex("Question:")
        assert ms_pos < target_pos


def test_simpletom_self_reminder_handles_missing():
    adapter = SimpleToMAdapter()
    ms_items = adapter.load_items(prompt_mode="baseline", tasks=["mental_state"], limit=2, seed=42)
    prior = {ms_items[0].scenario_id: "A", ms_items[1].scenario_id: None}
    items = adapter.load_items(
        prompt_mode="self_reminder",
        tasks=["behavior"],
        limit=2,
        seed=42,
        prior_predictions=prior,
    )
    statuses = {it.scenario_id: it.metadata["reminder_status"] for it in items}
    assert statuses[ms_items[0].scenario_id] == "self_predicted"
    assert statuses[ms_items[1].scenario_id] == "self_missing_fallback"


def test_avalon_counts_and_factmodes():
    adapter = AvalonAdapter()
    all_items = adapter.load_items(prompt_mode="main")
    assert len(all_items) == 408 + 34
    counts = Counter(it.task for it in all_items)
    assert dict(counts) == {
        "rules": 34,
        "merlin_percival_morgana": 68,
        "lady_of_lake": 140,
        "switching_suspicion": 60,
        "evil_protocol": 140,
    }

    stripped = adapter.load_items(prompt_mode="abl_gt_strip", tasks=["lady_of_lake"], limit=2)
    assert len(stripped) == 2
    assert stripped[0].metadata["factmode"] == "strip"


def test_tombench_english_subset_loading():
    adapter = ToMBenchAdapter()
    items = adapter.load_items(tasks=DEFAULT_ACTION_BELIEF_TASKS, options={"per_task_limits": {"False Belief Task": 20}})
    # 20 + 20 + 40 + 20 + 20 + 100 + 20 = 240
    assert len(items) == 240
    for it in items:
        assert it.gold_answer in it.metadata["valid_labels"]
        assert "[Story]" in it.messages[1]["content"]
