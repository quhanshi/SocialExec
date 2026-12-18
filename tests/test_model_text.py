import json

import pytest

from socialrsi.adapters.models.sanitization import (
    sanitize_dsml_text, sanitize_model_response, validate_tool_arguments,
)
from socialrsi.runtime.legacy_http import parse_first_tool_call


@pytest.mark.parametrize(("text", "expected"), [
    ('done <｜DSML｜invoke name="x">ignored', "done"),
    ('answer<｜｜DSML｜｜ calls>\nleak', "answer"),
    ('done<｜DSML｜ tool_call', "done"),
    ('</｜DSML｜ invoke>valid reply</｜DSML｜ calls>', "valid reply"),
    ('if x < 10:\n    invoke(x)\n', 'if x < 10:\n    invoke(x)\n'),
    ('  &amp; </parameter> ', '  &amp; </parameter> '),
    ('<|DSML|invoke>', '<|DSML|invoke>'),
])
def test_only_fullwidth_dsml_removed(text, expected):
    assert sanitize_dsml_text(text) == expected


def test_preserve_literal_code_in_both_clients():
    command = "python - <<'PY'\ndef invoke(x): return x\nprint(invoke('&amp; <｜DSML｜invoke>'))\nPY\n"
    args = {"command": command, "values": [{"literal": "</parameter> "}]}
    raw = json.dumps(args)
    assert validate_tool_arguments(raw) == args
    fn = {"name": "bash", "arguments": raw}
    msg = {"tool_calls": [{"function": fn}]}
    assert parse_first_tool_call({"choices": [{"message": msg}]})[1] == args
    response = sanitize_model_response({"text": "ok<｜DSML｜invoke>", "tool_calls": [{"input": args}]})
    assert response == {"text": "ok", "tool_calls": [{"input": args}]}


@pytest.mark.parametrize("bad", ["[]", "invalid", 1, ["x"]])
def test_non_object_rejected(bad):
    with pytest.raises(ValueError):
        validate_tool_arguments(bad)
