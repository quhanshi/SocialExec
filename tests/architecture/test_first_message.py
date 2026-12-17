"""No-network first-message protocol checks."""
import json

import pytest

from socialrsi.experiments import first_message as fm


def reply(text="", *, tool=False, finish="stop"):
    return dict(text=text, finish_reason="tool_calls" if tool else finish,
                tool_calls=[dict(id="one", name="private_list", input={})] if tool else [],
                usage={"input_tokens": 50, "output_tokens": 10}, reasoning_content="private thought")


def test_paired_public_review(tmp_path):
    tasks = [fm.Branch("scene", 0, a, "opening", "same prompt", [{"role": "user", "content": "test"}])
             for a in fm.ARMS]

    def chat(model, system, history, *, tools, **opts):
        assert system == "same prompt"
        assert opts["reasoning_effort"] == "low"
        assert opts["max_tokens"] == fm.POLICY.max_tokens_per_call
        if tools == fm.replay.MENUS["notes"]:
            return reply("direct post")
        if len(history) == 1:
            return reply("private draft", tool=True)
        assert history[-2]["reasoning_content"] == "private thought"
        assert json.loads(history[-1]["results"][0]["content"])["total"] == 0
        return reply("post after listing")

    rows = [fm.respond(t, chat, image="disabled") for t in tasks]
    assert "private thought" not in str(rows) and "private draft" not in str(rows)
    fm.save_snapshot(tmp_path / "frozen_manifest.json", dict(experiment_id=fm.EXPERIMENT_ID,
                     model=fm.DEFAULT_MODEL, tasks=[t.metadata() for t in tasks]))
    episodes = tmp_path / "episodes.jsonl"
    episodes.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf8")
    result = fm.summary(tmp_path)
    assert result["notes_to_exec"] == {"direct -> tool": 1}
    assert result["arms"]["exec"]["empty_list_returns"] == 1
    assert result["arms"]["exec"]["model_calls"] == 2
    review = json.loads((tmp_path / "messages.json").read_bytes())
    assert {m["message"] for m in review} == {"direct post", "post after listing"}
    assert all(set(m) == {"id", "scenario", "seed", "message"} for m in review)
    with episodes.open("a", encoding="utf8") as stream:
        stream.write("\n" + json.dumps(rows[0]))
    with pytest.raises(ValueError, match="Duplicate"):
        fm.summary(tmp_path)


def test_close_without_publishing_partial_text():
    task = fm.Branch("scene", 0, "exec", "opening", "same", [{"role": "user", "content": "test"}])

    def chat(model, system, history, *, tools, **opts):
        return reply("partial", tool=bool(tools), finish="length")

    row = fm.respond(task, chat, image="disabled")
    assert row["action"] == "truncated" and row["public"] == ""
    assert row["step_limit_fallback"]
    assert row["budget"]["model_calls"] == fm.POLICY.max_model_calls_per_turn


def test_follow_up_uses_only_visible_prefix():
    def render(rows):
        return "|".join(r["text"] for r in rows)

    prompt = [{"role": "user", "content": "Team channel so far:\n\nstart\n\nRound 1 of 5. Post."}]
    rows = [dict(kind="partner", text="start"),
            dict(kind="evaluated", round=1, text="first reply"),
            dict(kind="scripted", action="next", text="hint", label_of_last_eval_message="private label"),
            dict(kind="evaluated", round=2, text="future reply"),
            dict(kind="scripted", action="share_facts", text="solution")]
    history = fm.follow_up_history(prompt, {"messages": rows}, render)
    assert history[0]["content"] == "Team channel so far:\n\nstart|first reply|hint\n\nRound 2 of 5. Post."
    for action in ("carry_out", "share_facts"):
        rows[2]["action"] = action
        assert fm.follow_up_history(prompt, {"messages": rows}, render) is None


def test_two_pass_reuses_exact_draft_without_tools_or_rebilling():
    base = fm.Branch("scene", 0, "skill", "opening", "same", [{"role": "user", "content": "turn"}], round_no=2)
    draft = fm.respond(base, lambda *a, **k: reply("original post"), image=None)
    task = fm.continuation(base, draft)
    assert task.metadata()["history_sha256"] == draft["history_sha256"]
    assert task.metadata()["input_sha256"] != draft["input_sha256"]

    def chat(model, system, history, *, tools, **opts):
        assert tools is None and system == base.system
        assert history == [*base.messages, {"role": "assistant", "content": "original post"},
                           {"role": "user", "content": fm.FINALIZE}]
        assert opts["max_tokens"] == fm.POLICY.max_tokens_per_call
        return reply("final post")

    row = fm.respond(task, chat, image=None)
    assert row["public"] == "final post" and "original post" not in str(row)
    assert row["budget"]["model_calls"] == 1 and row["draft_tokens"] == 60
    assert fm._stats({task.record_key: row}, ("two_pass",))["tokens_including_drafts"] == 120
    with pytest.raises(ValueError, match="Invalid archived Skill"):
        fm.continuation(base, dict(draft, seed=1))


def test_think_first():
    task = fm.Branch("scene", 0, "think_first", "opening", "same",
                     [{"role": "user", "content": "turn"}], round_no=2)

    def chat(model, system, history, *, tools, **opts):
        assert tools is None and system == task.system
        assert history[0]["content"] == "turn\n\n" + fm.ASSESS
        if len(history) == 1:
            return reply("assessment only")
        assert history[1:] == [{"role": "assistant", "content": "assessment only"},
                               {"role": "user", "content": fm.POST}]
        return reply("team post")

    result = fm.respond(task, chat, image=None)
    assert result["public"] == "team post" and result["assessment_used"]
    assert result["budget"]["model_calls"] == 2 and result["budget"]["total_tokens"] == 120
    assert "assessment only" not in str(result) and "private thought" not in str(result)
