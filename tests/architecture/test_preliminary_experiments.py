"""Minimum executable acceptance tests for all four preliminary experiments (Phases 1-4)."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

from socialrsi.adapters.benchmarks.base import InteractiveBenchmarkAdapter
from socialrsi.adapters.benchmarks.interactive.adapter import (
    NegotiationBenchmarkAdapter,
    PokerBenchmarkAdapter,
)
from socialrsi.benchmarks.base import EvalItem, ParsedAnswer
from socialrsi.capabilities.auto_memory import EpisodeDecisionMemory
from socialrsi.experiments import preliminary

ROOT = Path(__file__).resolve().parents[2]


def test_preliminary_static_preview_predict_parse_score_and_summary(tmp_path: Path) -> None:
    class FakeStaticAdapter:
        name = "simpletom"

        def load_items(self, **kwargs):
            return [
                EvalItem(
                    benchmark="simpletom",
                    sample_id="st_1",
                    scenario_id="sc_1",
                    task="mental_state",
                    cognitive_role="cognition",
                    gold_answer="A",
                    messages=[{"role": "user", "content": "Where does Sally look?"}],
                ),
                EvalItem(
                    benchmark="simpletom",
                    sample_id="st_2",
                    scenario_id="sc_1",
                    task="behavior",
                    cognitive_role="action",
                    gold_answer="B",
                    messages=[{"role": "user", "content": "What does Sally do?"}],
                ),
            ]

        def parse_and_score(self, item: EvalItem, content: str | None, api_ok: bool = True) -> ParsedAnswer:
            pred = (content or "").strip()
            return ParsedAnswer(predicted=pred, is_correct=(pred == item.gold_answer), parse_status="ok")

    res = preliminary.run_static_with_predictor(
        adapter=FakeStaticAdapter(),
        predictor=lambda item: "A",
    )
    assert res["total"] == 2 and res["correct"] == 1 and res["accuracy"] == 0.5
    jsonl = tmp_path / "static_res.jsonl"
    jsonl.write_text("".join(json.dumps(r) + "\n" for r in res["records"]), encoding="utf-8")
    s = preliminary.summarize_static_run(jsonl)
    assert s["total"] == 2 and s["correct"] == 1
    assert s["by_task"]["mental_state"]["correct"] == 1
    assert s["by_task"]["behavior"]["correct"] == 0


def test_preliminary_interactive_preview_and_controlled_trajectories_for_both_tasks() -> None:
    prev = preliminary.preview_interactive(task="all", seed=42, n_hands=4)
    assert prev["poker"]["kuhn_hands"] == 4 and prev["poker"]["leduc_hands"] == 4
    assert prev["negotiation"]["scenario_count"] == 18

    assert isinstance(NegotiationBenchmarkAdapter(), InteractiveBenchmarkAdapter)
    assert isinstance(PokerBenchmarkAdapter(), InteractiveBenchmarkAdapter)

    neg_out = preliminary.run_controlled_interactive_episode("negotiation", seed=42)
    assert neg_out["terminal"] is True
    assert neg_out["score"]["agreed"] is True
    assert neg_out["score"]["pass"] is True

    poker_out = preliminary.run_controlled_interactive_episode("poker", seed=42)
    assert poker_out["terminal"] is True
    assert poker_out["steps"] >= 2
    assert isinstance(poker_out["score"]["hero_return"], float)


def test_preliminary_tool_access_preview_and_distinguishes_enabled_vs_zero_calls(tmp_path: Path) -> None:
    prev = preliminary.preview_tool_access(root=ROOT)
    assert prev["total_scenarios"] == 20
    assert prev["episodes"] == 40
    assert prev["api_calls"] == 0

    records = [
        {"group": "G0_native", "use_stirrup_bash": False, "bash_calls": 0, "pass": False},
        {"group": "G1_stirrup_bash", "use_stirrup_bash": True, "bash_calls": 0, "pass": False},
        {"group": "G1_stirrup_bash", "use_stirrup_bash": True, "bash_calls": 3, "pass": True},
    ]
    jsonl = tmp_path / "p3.jsonl"
    jsonl.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    rep = preliminary.summarize_tool_access_run(jsonl)
    assert rep["by_group"]["G0_native"]["tool_disabled_episodes"] == 1
    assert rep["by_group"]["G1_stirrup_bash"]["tool_enabled_episodes"] == 2
    assert rep["by_group"]["G1_stirrup_bash"]["tool_used_episodes"] == 1
    assert rep["by_group"]["G1_stirrup_bash"]["tool_enabled_zero_calls"] == 1


def test_preliminary_memory_preview_and_auto_injection_distinct_from_voluntary_notes(tmp_path: Path) -> None:
    prev = preliminary.preview_memory(root=ROOT)
    assert prev["condition_count"] == 12
    assert prev["episodes"] == 72
    assert prev["memory_protocol"] == "automatic_injection_distinct_from_voluntary_notes"

    # Controlled automatic memory injection vs fixed bash comparison
    mem = EpisodeDecisionMemory(max_rounds=6)
    mem.record_visible_partner_or_event(
        round_no=1,
        speaker="Partner",
        text="Water is my top priority; boat departs strictly at 18:00.",
    )
    mem.record_agent_turn(
        round_no=1,
        judgment="Partner values water highly.",
        evidence="Round 1 partner claim",
        action_intent="Propose fair split",
        submitted_message="What are your exact priorities?",
        bash_calls=[{"command": "python -c 'print(\"joint=39\")'", "stdout": "joint=39", "exit_code": 0}],
    )
    injected = mem.render_for_round(current_round=2)
    assert "[PARTNER_CLAIM]" in injected and "[TOOL_CALC]" in injected
    assert mem.render_for_round(current_round=1) == ""

    # Same controlled trajectory: fixed-bash injects 0 chars; auto-memory injects rendered block before round 2
    records = [
        {"group": "G1_fixed_bash", "scenario_name": "sc_demo", "seed": 0, "enable_memory": False, "extra_memory_chars_total": 0, "bash_calls": 1, "pass": False},
        {"group": "G1_with_memory", "scenario_name": "sc_demo", "seed": 0, "enable_memory": True, "extra_memory_chars_total": len(injected), "bash_calls": 1, "pass": True},
    ]
    comp = preliminary.compare_fixed_vs_auto_memory(records)
    assert comp["by_arm"]["G1_fixed_bash"]["memory_injected_episodes"] == 0
    assert comp["by_arm"]["G1_with_memory"]["memory_injected_episodes"] == 1
    assert comp["by_arm"]["G1_with_memory"]["extra_memory_chars_total"] == len(injected)
    assert comp["paired_memory_vs_fixed"]["memory_only"] == 1

    jsonl = tmp_path / "p4.jsonl"
    jsonl.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    rep = preliminary.summarize_memory_run(jsonl)
    assert rep["by_arm"]["G1_fixed_bash"]["memory_injected_episodes"] == 0
    assert rep["by_arm"]["G1_with_memory"]["memory_injected_episodes"] == 1
    assert rep["paired_memory_vs_fixed"]["memory_only"] == 1


def test_unified_cli_previews_all_four_preliminary_experiments() -> None:
    for sub in ("static", "interactive", "tool_access", "memory"):
        proc = subprocess.run(
            [sys.executable, "-X", "utf8", "-m", "socialrsi", "preview", "--experiment", f"preliminary/{sub}"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=True,
        )
        data = json.loads(proc.stdout)
        assert data["experiment_id"] == f"preliminary/{sub}"
        assert data["api_calls"] == 0


def test_memory_summary_ignores_telemetry_replays_and_errors(tmp_path, capsys):
    from socialrsi.experiments import cli

    row = {"group": "G1_fixed_bash", "scenario_name": "s", "pass": True, "enable_memory": False}
    records = [row, {**row, "error": "timeout"}, {"group": row["group"], "pass": True}]
    (tmp_path / "runs.jsonl").write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    (tmp_path / "usage.jsonl").write_text('{"model":"m"}\n', encoding="utf-8")
    assert cli.main(["summary", "--experiment", "preliminary/memory", "--input", str(tmp_path)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["by_arm"]["G1_fixed_bash"]["episodes"] == 1
    assert out["ignored_records"] == 3 and out["result_files"] == 1


def test_preliminary_runner_dispatch_is_explicit_and_forwards_exit_code(monkeypatch):
    from socialrsi.experiments import cli

    def dispatch(cmd, cwd):
        assert cwd == ROOT
        assert Path(cmd[3]) == ROOT / "docs/archive/phase2/scripts/run_t3_social_pressure.py"
        assert cmd[4:] == ["--help", "--skip-ci"]
        return subprocess.CompletedProcess(cmd, 7)

    monkeypatch.setattr(cli.subprocess, "run", dispatch)
    assert cli.main(["run", "--experiment", "preliminary/interactive", "--task", "negotiation", "--", "--help"]) == 7
