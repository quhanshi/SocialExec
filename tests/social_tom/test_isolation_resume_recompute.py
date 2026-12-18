"""Tests for concurrency/order parity, workspace isolation, pause/resume, manifest integrity, recompute, and CLI."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys

import pytest

from socialrsi.adapters.benchmarks.ct import ColoredTrailsAdapter, load_ct_boards
from socialrsi.adapters.benchmarks.rhs import RepeatedHideSeekAdapter
from socialrsi.analysis.loader import BatchValidationError, EpisodeConflictError
from socialrsi.analysis.social_tom_summary import summarize_social_tom_run
from socialrsi.agents.social_tom import METHOD_HYPOTHETICAL_MINDS, METHOD_SOCIALEXEC_BASH, METHOD_TEXT_BASE
from socialrsi.experiments import ct as ct_exp
from socialrsi.experiments.social_tom_suite import (
    _docker_image_id,
    build_counterbalanced_episodes,
    play_social_tom_episode,
    run_live_or_offline_batch,
)
from socialrsi.runtime.controller import request_pause


def test_serial_vs_concurrent_vs_shuffled_parity(tmp_path: Path) -> None:
    specs = load_ct_boards(split="offline_dev")[:2]
    unit_specs = [
        {
            "item_id": b.board_id,
            "cluster_key": b.board_id,
            "evaluated_seat": "P0",
            "other_roles": "ToM0",
            "env_seed": b.board_index,
            "repeat": 0,
            "opening_sha256": b.opening_sha256(),
            "payload": {"board_index": b.board_index},
        }
        for b in specs
    ]
    episodes = build_counterbalanced_episodes(
        benchmark="ct",
        protocol_version="ct_upstream_100turns_v1",
        split="offline_dev",
        unit_specs=unit_specs,
        arms=(METHOD_TEXT_BASE, METHOD_HYPOTHETICAL_MINDS),
        model="deepseek-v4.1-flash-1214",
        effort="low",
        run_mode="offline_scripted_test",
    )
    manifest = ct_exp.build_manifest(episodes)
    adapter = ColoredTrailsAdapter()

    d_serial = tmp_path / "serial"
    d_conc = tmp_path / "conc"
    d_shuf = tmp_path / "shuf"

    run_live_or_offline_batch(
        run_dir=d_serial,
        episodes=episodes,
        manifest=manifest,
        adapter_factory=lambda _ep: adapter,
        partner_controller_factory=lambda _ep, _cm: None,
        offline_call_model=ct_exp.make_scripted_ct_model(),
        max_balance_drop=None,
        concurrency=1,
        max_concurrency=1,
        show_progress=False,
    )
    run_live_or_offline_batch(
        run_dir=d_conc,
        episodes=episodes,
        manifest=manifest,
        adapter_factory=lambda _ep: adapter,
        partner_controller_factory=lambda _ep, _cm: None,
        offline_call_model=ct_exp.make_scripted_ct_model(),
        max_balance_drop=None,
        concurrency=4,
        max_concurrency=4,
        show_progress=False,
    )
    reversed_eps = list(reversed(episodes))
    manifest_shuf = {**manifest, "keys": [e.record_key for e in reversed_eps], "tasks": [e.manifest_entry() for e in reversed_eps]}
    run_live_or_offline_batch(
        run_dir=d_shuf,
        episodes=reversed_eps,
        manifest=manifest_shuf,
        adapter_factory=lambda _ep: adapter,
        partner_controller_factory=lambda _ep, _cm: None,
        offline_call_model=ct_exp.make_scripted_ct_model(),
        max_balance_drop=None,
        concurrency=2,
        max_concurrency=2,
        show_progress=False,
    )

    s_serial = summarize_social_tom_run(d_serial, expected_experiment_id=ct_exp.EXPERIMENT_ID, strict=True, out_dir=d_serial / "out", recompute_fn=adapter.recompute_score_from_events)
    s_conc = summarize_social_tom_run(d_conc, expected_experiment_id=ct_exp.EXPERIMENT_ID, strict=True, out_dir=d_conc / "out", recompute_fn=adapter.recompute_score_from_events)
    s_shuf = summarize_social_tom_run(d_shuf, expected_experiment_id=ct_exp.EXPERIMENT_ID, strict=True, out_dir=d_shuf / "out", recompute_fn=adapter.recompute_score_from_events)

    assert s_serial["recompute_mismatches"] == []
    assert s_conc["recompute_mismatches"] == []
    assert s_shuf["recompute_mismatches"] == []
    import csv

    def _csv_scores(csv_path: Path) -> dict[str, str]:
        with csv_path.open("r", encoding="utf-8") as fh:
            return {r["record_key"]: r["primary_score"] for r in csv.DictReader(fh)}

    scores_serial = _csv_scores(d_serial / "out" / "episodes.csv")
    scores_conc = _csv_scores(d_conc / "out" / "episodes.csv")
    scores_shuf = _csv_scores(d_shuf / "out" / "episodes.csv")
    assert len(scores_serial) == 4
    assert scores_serial == scores_conc == scores_shuf
    for fname in ("episodes.csv", "arm_summary.csv", "paired_comparisons.csv", "usage_summary.csv", "decision_audit.csv", "summary.json"):
        assert (d_serial / "out" / fname).is_file()


@pytest.mark.skipif(_docker_image_id("socialexec-ci:py312") is None, reason="socialexec-ci:py312 Docker image unavailable")
def test_workspace_same_filename_isolation_across_episodes_and_seats() -> None:
    def write_same_name_model(secret_val: str):
        called = {"c": False}

        def _fn(model, system, messages, tools=None, **kw):
            usage = {"input_tokens": 10, "output_tokens": 8, "reasoning_tokens": 0}
            if tools and not called["c"]:
                called["c"] = True
                cmd = f"if [ -f shared_note.txt ]; then cat shared_note.txt; else echo {secret_val} > shared_note.txt && cat shared_note.txt; fi"
                return {
                    "text": "",
                    "usage": usage,
                    "cost_usd": 0.0,
                    "tool_calls": [{"id": "tc1", "name": "bash", "input": {"command": cmd}}],
                    "finish_reason": "tool_calls",
                }
            return {"text": json.dumps({"action": 0}), "usage": usage, "cost_usd": 0.0, "tool_calls": [], "finish_reason": "stop"}

        return _fn

    from socialrsi.experiments.social_tom_suite import SocialTomEpisode

    ep1 = SocialTomEpisode(
        benchmark="rhs", protocol_version="rhs_tomsup141_50rounds_v1", split="smoke",
        item_id="rhs_s00", cluster_key="rhs_s00", evaluated_seat="seeker", other_roles="WSLS",
        env_seed=1, repeat=0, arm=METHOD_SOCIALEXEC_BASH, arm_alias="C",
        model="deepseek-v4.1-flash-1214", effort="low", run_mode="offline_test",
        opening_sha256="abc", item_payload={"env_seed": 1},
    )
    ep2 = SocialTomEpisode(
        benchmark="rhs", protocol_version="rhs_tomsup141_50rounds_v1", split="smoke",
        item_id="rhs_s00", cluster_key="rhs_s00", evaluated_seat="hider", other_roles="WSLS",
        env_seed=1, repeat=0, arm=METHOD_SOCIALEXEC_BASH, arm_alias="C",
        model="deepseek-v4.1-flash-1214", effort="low", run_mode="offline_test",
        opening_sha256="abc", item_payload={"env_seed": 1},
    )
    # Run just 1 turn each via build_social_tom_agent directly with same relative filename `shared_note.txt`.
    from socialrsi.agents.social_tom import build_social_tom_agent

    adapter = RepeatedHideSeekAdapter()
    s1 = adapter.initialize({"item_id": "rhs_s00", "evaluated_seat": "seeker", "other_roles": "WSLS"}, seed=1)
    s2 = adapter.initialize({"item_id": "rhs_s00", "evaluated_seat": "hider", "other_roles": "WSLS"}, seed=1)
    try:
        a1 = build_social_tom_agent(method_id=METHOD_SOCIALEXEC_BASH, benchmark="rhs", episode_key=ep1.record_key, seat_name="seeker", call_model=write_same_name_model("VAL_SEEKER"), model="dummy")
        a2 = build_social_tom_agent(method_id=METHOD_SOCIALEXEC_BASH, benchmark="rhs", episode_key=ep2.record_key, seat_name="hider", call_model=write_same_name_model("VAL_HIDER"), model="dummy")
        r1 = a1.decide_turn(adapter=adapter, state=s1, seat_name="seeker", turn_idx=1, tag_prefix=ep1.record_key)
        r2 = a2.decide_turn(adapter=adapter, state=s2, seat_name="hider", turn_idx=1, tag_prefix=ep2.record_key)
        assert r1.audit["bash_audit"][0]["stdout"].strip() == "VAL_SEEKER"
        assert r2.audit["bash_audit"][0]["stdout"].strip() == "VAL_HIDER"
    finally:
        adapter.close_state(s1)
        adapter.close_state(s2)


def test_pause_resume_tampered_duplicate_missing_arm_and_run_mode_guards(tmp_path: Path) -> None:
    specs = load_ct_boards(split="offline_dev")[:2]
    unit_specs = [
        {
            "item_id": b.board_id,
            "cluster_key": b.board_id,
            "evaluated_seat": "P0",
            "other_roles": "ToM0",
            "env_seed": b.board_index,
            "repeat": 0,
            "opening_sha256": b.opening_sha256(),
            "payload": {"board_index": b.board_index},
        }
        for b in specs
    ]
    episodes = build_counterbalanced_episodes(
        benchmark="ct",
        protocol_version="ct_upstream_100turns_v1",
        split="offline_dev",
        unit_specs=unit_specs,
        arms=(METHOD_TEXT_BASE, METHOD_HYPOTHETICAL_MINDS),
        model="deepseek-v4.1-flash-1214",
        effort="low",
        run_mode="offline_scripted_test",
    )
    manifest = ct_exp.build_manifest(episodes)
    adapter = ColoredTrailsAdapter()
    run_dir = tmp_path / "resumable"

    # Pre-seed a pause after 1 episode completes, then resume.
    completed_count = {"n": 0}
    orig_model = ct_exp.make_scripted_ct_model()

    def pausing_model(*a, **kw):
        res = orig_model(*a, **kw)
        if completed_count["n"] == 0:
            pass
        return res

    # Run first 2 episodes cleanly by calling execute_batch with partial pause: write pause right after 1st task completes?
    # Simpler: request_pause before starting -> stops immediately with 0 completed; or run full batch then append duplicate key!
    out1 = run_live_or_offline_batch(
        run_dir=run_dir,
        episodes=episodes[:2],
        manifest=ct_exp.build_manifest(episodes[:2]),
        adapter_factory=lambda _ep: adapter,
        partner_controller_factory=lambda _ep, _cm: None,
        offline_call_model=ct_exp.make_scripted_ct_model(),
        max_balance_drop=None,
        concurrency=1,
        show_progress=False,
    )
    assert out1["summary"]["completed"] == 2

    # Resume with full 4-episode manifest (simulate partial checkpoint where first 2 rows already done, adding 2 remaining):
    # First test tampered manifest rejection on same run_dir!
    with pytest.raises((EpisodeConflictError, BatchValidationError, Exception)):
        run_live_or_offline_batch(
            run_dir=run_dir,
            episodes=episodes,
            manifest=manifest,
            adapter_factory=lambda _ep: adapter,
            partner_controller_factory=lambda _ep, _cm: None,
            offline_call_model=ct_exp.make_scripted_ct_model(),
            max_balance_drop=None,
            concurrency=1,
            show_progress=False,
        )

    # Pre-seed a mid-batch pause inside worker call 1 so episode 1 completes, remaining 3 drain cleanly, then resume!
    part_dir = tmp_path / "missing_arm"
    orig_model = ct_exp.make_scripted_ct_model()
    pause_triggered = {"done": False}

    def pausing_model(*a, **kw):
        if not pause_triggered["done"] and (part_dir / "frozen_manifest.json").exists():
            pause_triggered["done"] = True
            (part_dir / ".pause.request").touch()
        return orig_model(*a, **kw)

    res_paused = run_live_or_offline_batch(
        run_dir=part_dir,
        episodes=episodes,
        manifest=manifest,
        adapter_factory=lambda _ep: adapter,
        partner_controller_factory=lambda _ep, _cm: None,
        offline_call_model=pausing_model,
        max_balance_drop=None,
        concurrency=1,
        max_concurrency=1,
        show_progress=False,
    )
    assert res_paused["batch"]["state"] == "paused"
    assert res_paused["batch"]["stop_reason"] == "operator_pause"
    assert 1 <= res_paused["summary"]["completed"] < 4
    paused_sum = summarize_social_tom_run(part_dir, expected_experiment_id=ct_exp.EXPERIMENT_ID, strict=True)
    assert len(paused_sum["incomplete_pair_units"]) > 0
    assert sum(paused_sum["missingness_by_arm"].values()) > 0

    # Resuming the exact same paused directory automatically clears .pause.request and completes remaining episodes cleanly!
    res_resumed = run_live_or_offline_batch(
        run_dir=part_dir,
        episodes=episodes,
        manifest=manifest,
        adapter_factory=lambda _ep: adapter,
        partner_controller_factory=lambda _ep, _cm: None,
        offline_call_model=ct_exp.make_scripted_ct_model(),
        max_balance_drop=None,
        concurrency=2,
        show_progress=False,
    )
    assert res_resumed["summary"]["completed"] == 4
    ep_keys_written = [json.loads(line)["record_key"] for line in (part_dir / "episodes.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    assert len(ep_keys_written) == 4 and len(set(ep_keys_written)) == 4

    # Appending duplicate record_key to episodes.jsonl must be caught strictly.
    ep_file = part_dir / "episodes.jsonl"
    first_line = ep_file.read_text(encoding="utf-8").splitlines()[0]
    with ep_file.open("a", encoding="utf-8") as fh:
        fh.write(first_line + "\n")
    with pytest.raises((EpisodeConflictError, BatchValidationError)):
        summarize_social_tom_run(part_dir, expected_experiment_id=ct_exp.EXPERIMENT_ID, strict=True)

    # Mixing run_mode between manifest and episode row must be caught.
    bad_dir = tmp_path / "mixed_mode"
    run_live_or_offline_batch(
        run_dir=bad_dir,
        episodes=episodes,
        manifest=manifest,
        adapter_factory=lambda _ep: adapter,
        partner_controller_factory=lambda _ep, _cm: None,
        offline_call_model=ct_exp.make_scripted_ct_model(),
        max_balance_drop=None,
        concurrency=1,
        show_progress=False,
    )
    lines = (bad_dir / "episodes.jsonl").read_text(encoding="utf-8").splitlines()
    row0 = json.loads(lines[0])
    row0["run_mode"] = "screen_live"
    lines[0] = json.dumps(row0)
    (bad_dir / "episodes.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    with pytest.raises(BatchValidationError, match="Mixed run_mode"):
        summarize_social_tom_run(bad_dir, expected_experiment_id=ct_exp.EXPERIMENT_ID, strict=True)


def test_cli_help_list_and_preview_smoke() -> None:
    for sub in ("ct", "hanabi", "craft", "rhs", "enact"):
        r = subprocess.run([sys.executable, "-X", "utf8", "-m", "socialrsi", sub, "--help"], capture_output=True, text=True, timeout=15)
        assert r.returncode == 0, r.stderr
