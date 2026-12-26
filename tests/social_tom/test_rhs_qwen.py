"""Exercise the exported JSONL and the actual SDK serialization without network I/O."""

import json

import httpx
from openai import OpenAI
import pytest

from socialrsi.experiments.rhs_qwen import completion_kwargs, request_row, write_requests


@pytest.mark.parametrize("kind,limit", [("D", 8192), ("M", 8192), ("R", 4096), ("T", 4096)])
def test_json_mode_on_disk_and_on_wire(kind, limit, tmp_path):
    row = request_row(kind + "T001", "Return JSON only.", {"role": "seeker", "h": [[1, 0]]})
    path = tmp_path / "requests.jsonl"
    write_requests([row], path)
    saved = json.loads(path.read_bytes())
    assert saved == row
    assert saved["response_format"] == {"type": "json_object"}
    assert saved["max_tokens"] == limit and saved["temperature"] == 0
    assert json.loads(saved["messages"][1]["content"]) == {"role": "seeker", "h": [[1, 0]]}

    sent = []

    def capture(request):
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"choices": [{"message": {"role": "assistant", "content": "{}"}}]})

    body = completion_kwargs({**saved, "local_note": "private"}, model="Qwen4-35B-A3B", reasoning_effort="medium")
    with OpenAI(
        base_url="https://test.invalid/v1",
        api_key="offline",
        http_client=httpx.Client(transport=httpx.MockTransport(capture)),
    ) as client:
        client.chat.completions.create(**body)
    assert sent == [{
        "model": "Qwen4-35B-A3B",
        "messages": row["messages"],
        "max_tokens": limit,
        "temperature": 0,
        "reasoning_effort": "medium",
        "response_format": {"type": "json_object"},
    }]


def test_legacy_packet_upgrade_preserves_inputs_and_protects_original(tmp_path):
    old = {
        "id": "DT003", "model": "qwen4-35b-a3b", "temperature": 0, "max_tokens": 8192,
        "messages": [{"role": "system", "content": "请只返回 JSON"}], "reasoning_effort": "medium",
    }
    upgraded = {**old, "response_format": {"type": "json_object"}}
    path = tmp_path / "new.jsonl"
    write_requests([old], path)
    assert json.loads(path.read_bytes()) == upgraded
    assert completion_kwargs(old) == completion_kwargs(upgraded)
    assert "response_format" not in old
    with pytest.raises(FileExistsError):
        write_requests([old], path)


@pytest.mark.parametrize("bad", [None, {"type": "text"}])
def test_conflicting_format_cannot_disable_json_mode(bad):
    row = request_row("TT003", "JSON only", {})
    with pytest.raises(ValueError, match="json_object"):
        completion_kwargs({**row, "response_format": bad})
