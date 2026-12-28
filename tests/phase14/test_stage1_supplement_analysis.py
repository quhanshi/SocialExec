from copy import deepcopy
from pathlib import Path

import pytest

from docs.archive.phase14.scripts import analyze_stage1_supplement as report


@pytest.fixture
def historical():
    path = report.ROOT / "docs/archive/phase14" / "runs" / report.HISTORICAL_RUN
    manifest = report._read_json(path / "frozen_manifest.json")
    episodes = report._read_jsonl(path / "episodes.jsonl")
    usage = report._read_jsonl(path / "ci_usage.jsonl")
    return manifest, episodes, usage


def test_five_arm_summary_uses_exact_pairs_and_distinguishes_review_paths(monkeypatch, historical):
    manifest, episodes, historical_usage = historical
    supplement_manifest_path = report.ROOT / "docs/archive/phase14" / "data" / "stage1_text22.json"
    supplement = report._read_json(supplement_manifest_path)
    historical_index = report._index_episodes(
        episodes, report.HISTORICAL_RUN, manifest,
        report._validate_manifest_pairing(manifest, supplement), report.ARMS[1:],
    )
    checkers = report._validate_checkers(report.ROOT, report._validate_manifest_pairing(manifest, supplement), historical_index)

    # Reuse complete historical records to exercise the new-reader schema in memory only.
    newer_episodes, newer_usage = [], []
    transcript_sources = {}
    for row in episodes:
        if row["arm"] != "B_notes":
            continue
        new = deepcopy(row)
        new["run_id"] = report.SUPPLEMENT_RUN
        new["record_key"] = row["record_key"].replace("::B_notes::", "::G0_text::")
        new["arm"] = "G0_text"
        new["stage_group"] = "stage1_text22"
        new["checker_sha256"] = checkers[row["condition_id"]]["sha256"]
        new["transcript_path"] = row["transcript_path"].replace("/p14_r3/", f"/{report.SUPPLEMENT_RUN}/")
        transcript_sources[report.repo_path(report.ROOT, new["transcript_path"])] = report.repo_path(
            report.ROOT, row["transcript_path"]
        )
        for turn in new["turns_trace"]:
            turn.update(text_review_calls=1, text_review_prompt_tokens=12, text_review_completion_tokens=7,
                        text_review_reasoning_tokens=5)
        newer_episodes.append(new)
    new_keys = {episode["record_key"] for episode in newer_episodes}
    for row in historical_usage:
        key = row["record_key"].replace("::B_notes::", "::G0_text::")
        if key in new_keys:
            newer_usage.append({**row, "run_id": report.SUPPLEMENT_RUN, "record_key": key, "arm": "G0_text"})

    read_json, read_jsonl = report._read_json, report._read_jsonl

    def mock_json(path: Path):
        if path.parent.name == report.SUPPLEMENT_RUN and path.name == "frozen_manifest.json":
            return supplement
        return read_json(transcript_sources.get(path, path))

    def mock_jsonl(path: Path):
        if path.parent.name == report.SUPPLEMENT_RUN:
            return newer_episodes if path.name == "episodes.jsonl" else newer_usage
        return read_jsonl(path)

    monkeypatch.setattr(report, "_read_json", mock_json)
    monkeypatch.setattr(report, "_read_jsonl", mock_jsonl)
    result = report.analyze()
    transfer = result["strata"]["transfer"]
    assert result["native_checker_recomputed"] == 110
    assert result["ci_role_aliases"] == {"partner": "p14-partner", "judge": "p14-judge"}
    assert [transfer["arms"][arm]["wins"] for arm in report.ARMS] == [11, 11, 8, 6, 8]
    assert [transfer["arms"][arm]["mother_equal_pass_rate_exact"] for arm in report.ARMS] == ["11/12", "11/12", "2/3", "1/2", "2/3"]
    assert transfer["contrasts"][-1]["counts"] == {"fix": 1, "regression": 1, "both_pass": 7, "both_fail": 3}
    assert transfer["contrasts"][-1]["raw_delta_exact"] == transfer["contrasts"][-1]["mother_equal_delta_exact"] == "0"
    text = transfer["arms"]["G0_text"]["text_review"]
    assert text["opportunities"] == text["calls"] > 0
    assert text["reasoning_tokens"] == text["calls"] * 5
    assert transfer["arms"]["F_full"]["text_review"] is None
    assert transfer["arms"]["F_full"]["check_draft"]["calls"] > 0
    assert transfer["arms"]["F_full"]["usage"]["judge"]["reasoning_tokens"] is None
    markdown = report.render_markdown(result)
    assert "| F − D | 1 | 1 | 7 | 3 | 0 | 0 |" in markdown
    assert "| G0_text | 11 | 1 | 91.67%（`11/12`） |" in markdown
    assert "`p14-partner`" in markdown and "`p14-judge`" in markdown
    assert "草稿生成调用" in markdown and "后续 `submit_message` 请求" in markdown

    newer_episodes[0]["checker_sha256"] = "changed"
    with pytest.raises(ValueError, match="Frozen checker mismatch"):
        report.analyze()


def test_episode_reader_rejects_duplicate_missing_or_mismatched_row(historical):
    manifest, rows, _ = historical
    stages = ("smoke16", "remaining72")
    conditions = report._conditions(manifest, stages, report.ARMS[1:])
    with pytest.raises(ValueError, match="duplicate episode"):
        report._index_episodes(rows + rows[:1], report.HISTORICAL_RUN, manifest, conditions, report.ARMS[1:])
    with pytest.raises(ValueError, match="Missing episodes"):
        report._index_episodes(rows[1:], report.HISTORICAL_RUN, manifest, conditions, report.ARMS[1:])
    edited = [{**rows[0], "reasoning_effort": "high"}, *rows[1:]]
    with pytest.raises(ValueError, match="setting mismatch"):
        report._index_episodes(edited, report.HISTORICAL_RUN, manifest, conditions, report.ARMS[1:])
