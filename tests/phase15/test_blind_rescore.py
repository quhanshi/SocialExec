from pathlib import Path

import pytest

from socialrsi.phase15.blind_rescore import assess_batch, validate_prior_payload
from socialrsi.phase15.replay_runtime import fingerprint, save_json
from socialrsi.phase15.sources import SourceMismatch


def test_technical_rescore_trigger_uses_attempt_status(tmp_path: Path):
    unit = {"unit_id": "test", "experiment": "collaboration", "submitted": {"S": "ask", "X": "clarify"},
            "scores": {"S": {"ratings": [{"value": {"qualifies": None}, "key": "ambiguous"}, {"value": None, "key": "length"}]},
                       "X": {"ratings": [{"value": None, "key": "cap"}, {"value": {"qualifies": False}, "key": "rated"}]}}}
    save_json(tmp_path / "requests/length/001.json", {"kind": "parse_error", "finish_reason": "length"})
    save_json(tmp_path / "requests/cap/001.json", {"kind": "budget"})
    assert assess_batch(tmp_path, [unit]) == [{"unit": "test", "arm": "S", "slot": 1, "request_key": "length",
                                               "kinds": ["parse_error"], "finish_reasons": ["length"]}]


def test_rescore_verifies_original_payload_and_slot(tmp_path: Path):
    payload = {"model": "fixture", "max_tokens": 3500}
    request = fingerprint([["blind", "collaboration", 0], payload])
    save_json(tmp_path / "requests" / request / "001.json", {"payload": payload})
    validate_prior_payload(tmp_path, "collaboration", 0, payload)
    with pytest.raises(SourceMismatch):
        validate_prior_payload(tmp_path, "collaboration", 1, payload)
    with pytest.raises(SourceMismatch):
        validate_prior_payload(tmp_path, "collaboration", 0, {**payload, "model": "other"})
