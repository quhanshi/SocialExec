"""No live requests. Exercise the real SDK boundary and persisted run formats."""
import json
from types import SimpleNamespace

import httpx
import openai
import pytest

from socialrsi.adapters.models import tool_chat
from socialrsi.analysis.loader import BatchValidationError, EpisodeConflictError
from socialrsi.env import ModelCredentials
from socialrsi.experiments import avalon, hiddenbench, ncp_exploretom
from socialrsi.experiments.workspace_budget import MAX_TOKENS_PER_CALL, load_output_limit
from socialrsi.runtime import transport


def test_workspace_output_limit(tmp_path):
    for experiment in (avalon, hiddenbench, ncp_exploretom):
        assert experiment.POLICY.max_tokens_per_call == MAX_TOKENS_PER_CALL
    path = tmp_path / "workspace.yaml"
    path.write_text("max_tokens_per_call: 3210")
    assert load_output_limit(path) == 3210
    path.write_text("max_tokens_per_call: 0")
    with pytest.raises(ValueError, match="max_tokens_per_call"):
        load_output_limit(path)


@pytest.mark.parametrize("stream", [True, False])
def test_local_tags_never_reach_sdk(monkeypatch, stream):
    seen = []

    def respond(request):
        body = json.loads(request.content)
        seen.append(body)
        msg = {"role": "assistant", "content": "ok"}
        data = {
            "id": "test", "model": body["model"], "created": 1,
            "object": "chat.completion.chunk" if stream else "chat.completion",
            "choices": [{"index": 0, "finish_reason": "stop", "delta" if stream else "message": msg}],
            "usage": {"prompt_tokens": 4, "completion_tokens": 1, "total_tokens": 5},
        }
        if stream:
            return httpx.Response(200, headers={"content-type": "text/event-stream"},
                                  text=f"data: {json.dumps(data)}\n\ndata: [DONE]\n\n")
        return httpx.Response(200, json=data)

    def make_client(**kwargs):
        client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
        return openai.AsyncOpenAI(http_client=client, **kwargs)

    monkeypatch.setattr(tool_chat, "AsyncOpenAI", make_client)
    monkeypatch.setattr(transport, "streaming_enabled", lambda: stream)
    creds = ModelCredentials(base_url="https://mock.invalid/v1", api_key="offline", model="deepseek-test")
    with tool_chat.ToolChat(creds) as chat:
        for tag in ("ncp_sample_r0_base/s1", "avalon_sample_r0_exec/d1", "avalon_sample_r0_exec/probe"):
            out = chat(creds.model, "rules", [{"role": "user", "content": "act"}],
                       tag=tag, reasoning_effort="low", max_tokens=512)
            assert out["text"] == "ok"
            assert out["text_diagnostics"] == {"raw_chars": 2, "clean_chars": 2, "contains_dsml": False}
    assert len(seen) == 3
    for body in seen:
        assert "tag" not in body and "_role" not in body
        assert body["reasoning_effort"] == "low" and body["max_tokens"] == 512


@pytest.mark.parametrize("experiment", [avalon, ncp_exploretom])
def test_partial_results_checked_against_frozen_task(tmp_path, experiment):
    args = SimpleNamespace(split="smoke", limit=1, repeats=[0], arms=["base", "exec"],
                           model="scripted", effort="low", belief_probe=False)
    tasks = experiment.plan(args)
    frozen = experiment._build_frozen_manifest(tasks, run_mode="test", args=args, skill_hash="h", image=None)
    (tmp_path / "frozen_manifest.json").write_text(json.dumps(frozen), encoding="utf-8")
    record, _ = experiment.play(tasks[0], experiment._make_scripted_model(tasks), skill="")
    output = tmp_path / "episodes.jsonl"
    output.write_text(json.dumps(record), encoding="utf-8")
    assert experiment.summary(tmp_path)["completed"] == 1
    fields = ["pair_key", "opening_sha256", "model", "arm", "reasoning_effort", "repeat", "split"]
    fields += ["evaluated_seat", "env_seed", "opening_id"] if experiment is avalon else ["goal_id"]
    for field in fields:
        output.write_text(json.dumps({**record, field: "wrong"}), encoding="utf-8")
        with pytest.raises(BatchValidationError, match=field):
            experiment.summary(tmp_path)


def test_hiddenbench_failed_attempts_survive_resume(tmp_path):
    task = hiddenbench.Episode(hiddenbench.load_hiddenbench_tasks()[0], 0, "Person 1",
                               "base", "scripted", "low", 1, "hidden")
    key = task.record_key
    _, _, digest = hiddenbench.opening(task)
    frozen = {
        "experiment_id": hiddenbench.EXPERIMENT_ID, "profile": "hidden", "arms": {"base": 1},
        "keys": [key], "rounds_by_arm": {"base": 1},
        "openings": {f"{task.question.id}:0": {"focus": "Person 1", "sha256": digest}},
    }
    (tmp_path / "frozen_manifest.json").write_text(json.dumps(frozen), encoding="utf-8")
    output = tmp_path / "episodes.jsonl"
    failed = json.dumps({"record_key": key, "error": "timeout"}) + "\n"
    output.write_text(failed, encoding="utf-8")
    pending = hiddenbench.summary(tmp_path)
    assert pending["completed"] == 0 and pending["unresolved_error_keys"] == [key]

    def scripted(*args, **kwargs):
        text = json.dumps({"vote": task.question.possible_answers[0], "rationale": "test"})
        return {"text": text, "usage": {"input_tokens": 10, "output_tokens": 5}, "tool_calls": []}

    result, _ = hiddenbench.play(task, scripted, skill="")
    success = json.dumps(result) + "\n"
    output.write_text(failed + success, encoding="utf-8")
    report = hiddenbench.summary(tmp_path)
    assert report["completed"] == report["arms"]["base"]["episodes"] == 1
    assert report["technical_error_rows"] == 1 and report["unresolved_error_keys"] == []
    output.write_text(failed + success * 2, encoding="utf-8")
    with pytest.raises(EpisodeConflictError):
        hiddenbench.summary(tmp_path)


def test_probe_invalid_attempts_count_toward_usage_only():
    bad = {"belief_probe": {"status": "invalid_response", "input_tokens": 5, "cost_usd": 0.5}}
    good = {"belief_probe": {"status": "measured", "input_tokens": 2, "cost_usd": 0.2,
                             "deduction_acc_4seat": 0.75, "deduction_acc_5seat": 0.8}}
    invalid = avalon._extra_avalon_arm("base", [bad])["belief_probe"]
    assert invalid["status"] == "invalid_response"
    assert invalid["measured"] == 0 and invalid["invalid"] == 1
    assert invalid["acc_4seat_mean"] is None and invalid["acc_5seat_mean"] is None
    mixed = avalon._extra_avalon_arm("base", [bad, good])["belief_probe"]
    assert mixed["probe_input_tokens"] == 7 and mixed["probe_cost_usd"] == 0.7
    assert mixed["acc_4seat_mean"] == 0.75 and mixed["acc_5seat_mean"] == 0.8
