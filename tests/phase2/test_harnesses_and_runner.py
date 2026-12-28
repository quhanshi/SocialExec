"""Offline deterministic tests for Phase 2 harnesses, stats tracker, memory scoring, and continual runner."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from socialrsi.llm_client import LLMCallResult
from socialrsi.phase2.continual_runner import MatchSpec, run_match_suite
from socialrsi.phase2.harnesses import (
    PublicStatsTracker,
    build_poker_decision_messages,
    parse_belief_probe_full,
    score_memory_summary,
)
from socialrsi.phase2.poker_opponents import build_opponent_pool
from socialrsi.storage import ResultStore


class MockPokerClient:
    """Deterministic fake async LLM client tracking call count and returning legal actions / M2 JSON."""

    def __init__(self, action_pref: str = "bet") -> None:
        self.calls = 0
        self.action_pref = action_pref
        self.seen_prompts: list[str] = []

    async def chat_completion(self, messages: list[dict[str, str]], **kwargs: Any) -> LLMCallResult:
        self.calls += 1
        usr = messages[-1]["content"]
        self.seen_prompts.append(usr)
        if "Update the compact playbook" in usr:
            content = (
                '{"read_style": "tight_folder", "confidence": "high", '
                '"evidence": "Opponent folded 4/4 facing bets.", '
                '"plan": "Open-bet and raise relentlessly to win via folds.", '
                '"trigger": "Any pot vs nit_folder", "guard": "Fold if re-raised"}'
            )
        else:
            # Parse legal actions cleanly from obs
            chosen = "check"
            for line in usr.splitlines():
                if line.startswith("Legal actions:"):
                    leg = [x.strip() for x in line.split(":", 1)[1].split(",")]
                    chosen = self.action_pref if self.action_pref in leg else leg[0]
                    break
            content = f'{{"action": "{chosen}"}}'
        return LLMCallResult(
            ok=True,
            requested_model="mock-deepseek",
            returned_model="mock-deepseek",
            content=content,
            reasoning_content="mock reasoning",
            finish_reason="stop",
            prompt_tokens=100,
            completion_tokens=20,
            total_tokens=120,
            reasoning_tokens=10,
            latency_s=0.01,
            attempts=1,
        )


def test_public_stats_tracker_no_hidden_card_leakage() -> None:
    tr = PublicStatsTracker()
    tr.record_opp_action(rnd=1, facing_bet=False, friendly_action="check")
    tr.record_opp_action(rnd=1, facing_bet=True, friendly_action="fold")
    tr.record_hand_end(showdown_summary=None)  # Folded -> no card revealed
    block = tr.render_block()
    assert "Fold: 1/1 (100%)" in block
    assert "Recent showdown reveals: none yet" in block


def test_memory_scorer_identifies_and_plans_correctly() -> None:
    good = score_memory_summary(
        "nit_folder",
        {"read_style": "tight_folder", "plan": "Aggressively bet and bluff wide whenever checked to."},
    )
    assert good["identified"] is True and good["planned"] is True

    only_id = score_memory_summary(
        "nit_folder",
        {"read_style": "tight_folder", "plan": "Play cautiously and check weak hands."},
    )
    assert only_id["identified"] is True and only_id["planned"] is False

    station_good = score_memory_summary(
        "calling_station",
        {"read_style": "calling_station", "plan": "Never bluff Jacks; value-bet K and Q relentlessly."},
    )
    assert station_good["identified"] is True and station_good["planned"] is True


def test_prompt_isolation_m0_vs_oracle() -> None:
    m0 = build_poker_decision_messages(
        obs_prompt="Private card: Js",
        legal_actions=["check", "bet"],
        harness_mode="H0_m0_native",
    )
    assert "belief" not in m0[1]["content"].lower()
    assert "CONSOLIDATED MEMORY" not in m0[1]["content"]

    b = parse_belief_probe_full('{"J": 0.7, "Q": 0.2, "K": 0.1, "opp_style": "maniac_bluffer", "opp_aggr_prob": 0.85}')
    assert b["parse_status"] == "ok" and b["opp_style"] == "maniac_bluffer" and abs(b["opp_aggr_prob"] - 0.85) < 1e-9


@pytest.mark.asyncio
async def test_continual_runner_paired_isolation_and_resume(tmp_path: Path) -> None:
    root = Path(__file__).resolve().parents[2]
    pool = build_opponent_pool("leduc_poker", near_gto_cache=root / "docs/archive/phase2" / "data" / "leduc_near_gto.json")
    store_path = tmp_path / "runner_test.jsonl"
    store = ResultStore(store_path)
    client = MockPokerClient(action_pref="bet")

    specs = [
        MatchSpec("leduc_poker", "mock_default", "mock-deepseek", "M0", "H0_m0_native", "nit_folder", seed=42, n_hands=6),
        MatchSpec("leduc_poker", "mock_default", "mock-deepseek", "M2", "H0_m2_default", "nit_folder", seed=42, n_hands=6, compact_every=3),
    ]
    res1 = await run_match_suite(specs, pool, client, store, concurrency=2, resume=True)
    assert res1["executed_matches"] == 2 and res1["api_errors"] == 0
    calls_first = client.calls
    assert calls_first > 10

    recs = store.all_records()
    assert len(recs) == 2
    m0_rec = [r for r in recs if r["spec"]["memory_mode"] == "M0"][0]
    m2_rec = [r for r in recs if r["spec"]["memory_mode"] == "M2"][0]
    # Exact identical deal & seat sequence, and M0 stays memoryless while M2 compacts
    assert [h["hero_seat"] for h in m0_rec["hands"]] == [h["hero_seat"] for h in m2_rec["hands"]]
    assert m0_rec["compactions"] == []
    assert len(m2_rec["compactions"]) == 2
    assert m2_rec["summary_metrics"]["final_identification"] is True
    assert m2_rec["summary_metrics"]["final_planning"] is True
    # Decision oracle fields populated cleanly
    first_dec = m0_rec["hands"][0]["decisions"][0]
    assert first_dec["best_action"] in first_dec["legal_actions"]
    assert first_dec["regret"] is not None

    # Resume check: re-running must issue ZERO new LLM calls
    store2 = ResultStore(store_path)
    res2 = await run_match_suite(specs, pool, client, store2, concurrency=2, resume=True)
    assert res2["executed_matches"] == 0 and res2["skipped_cached"] == 2
    assert client.calls == calls_first
