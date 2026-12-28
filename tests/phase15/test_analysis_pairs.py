import pytest

from socialrsi.phase15.analysis_pairs import recompute, summarize_pairs


GATE = {"minimum_effective": 2, "minimum_net": 1, "minimum_positive_mothers": 1, "expected_pairs": 2}


def _votes(key, *grades):
    return {"rating_key": key, "ratings": [
        {"key": f"{key}-judge-{i}", "value": {"qualifies": grade}} for i, grade in enumerate(grades)
    ]}


def _pair(unit_id, s, x, mother="m"):
    return {
        "unit_id": unit_id, "snapshot_id": "node", "repeat": int(unit_id[-1]), "mother": mother,
        "execution": {"valid": True, "shown": "Computed comparison"}, "submitted": {"X": "x"},
        "scores": {"S": s, "X": x},
    }


def test_unjudgeable_pairs_have_zero_primary_delta_and_remain_in_denominator():
    units = [
        _pair("r0", _votes("a", True, False), _votes("b", True, True)),
        _pair("r1", _votes("c", False, False), _votes("d", True, True)),
    ]
    result = summarize_pairs(units, GATE, verified=True)
    assert result["denominator"] == 2
    assert result["comparisons"]["X-S"]["unjudgeable"] == 1
    assert result["comparisons"]["X-S"]["repair"] == 1
    assert result["equal_mother_differences"]["X-S"] == 0.5
    assert result["equal_mother_rates_with_unresolved_in_denominator"]["S"] == 0
    assert result["equal_mother_rates_with_unresolved_in_denominator"]["X"] == 1
    assert result["equal_mother_x_minus_s_bounds"] == [0.5, 1]
    assert result["gate"]["enter_pilot"]


def test_swapped_blind_assessment_keys_cancel_across_repeats():
    a, b = _votes("a", False, True), _votes("b", True, False)
    result = summarize_pairs([_pair("r0", a, b), _pair("r1", b, a)], GATE, verified=True)
    assert result["comparisons"]["X-S"]["unjudgeable"] == 2
    assert result["gate"]["net_bounds"] == [0, 0]
    assert result["equal_mother_x_minus_s_bounds"] == [0, 0]
    assert result["gate"]["positive_mothers_bounds"] == [0, 0]
    assert not result["gate"]["adjudication_may_change_decision"]


def test_one_deduplicated_vote_is_one_vote_and_resolved_vote_reuses_across_units():
    a, b = _votes("a", True, False), _votes("b", True)
    result = summarize_pairs([_pair("r0", a, b), _pair("r1", a, b)], GATE, verified=True)
    assert result["raw_rates"]["X"]["unjudgeable"] == 2
    assert result["gate"]["net_bounds"] == [-2, 2]
    more_a = _votes("a", True, False, True)
    result = summarize_pairs([_pair("r0", more_a, b), _pair("r1", a, b)], GATE, verified=True)
    assert result["raw_rates"]["S"]["pass"] == 2
    assert result["gate"]["net_bounds"] == [-2, 0]


def test_shared_uncertainty_does_not_invent_two_positive_mothers():
    a, b = _votes("a", True, False), _votes("b", True, False)
    result = summarize_pairs(
        [_pair("r0", a, b, "first"), _pair("r1", b, a, "second")],
        {**GATE, "minimum_net": 0, "minimum_positive_mothers": 2}, verified=True,
    )
    assert result["gate"]["positive_mothers_bounds"] == [0, 1]
    assert not result["gate"]["best_case_passes"]


def test_historical_mock_blind_payload_projection():
    from socialrsi.phase15.analysis_pairs import ROOT

    run = ROOT / "docs/archive/phase15/runs/offline_mock_verified"
    if not (run / "units").is_dir():
        pytest.skip("Requires the local Phase 15 offline mock archive")
    result = recompute(run, ROOT / "docs/archive/phase15/data/snapshots.json")
    assert result["collaboration"]["denominator"] == 24
    assert result["collaboration"]["comparisons"]["X-S"]["unjudgeable"] == 24
    assert result["collaboration"]["executions_received_http_success"] == 24
    assert not result["blind_payload_issues"]
    assert not result["unverified_or_missing_s_x_request_pairs"]
