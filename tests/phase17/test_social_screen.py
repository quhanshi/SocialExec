"""Social screening plans, chat isolation and matched reporting. No live API."""
from collections import Counter
import json

import pytest

from socialrsi.phase17 import runner
from socialrsi.runtime.ci_dual_adapter import CURRENT, EpisodeScope, chat_call
from socialrsi.runtime.ci_dual_workspace import CHAT_STEPS, DualWorkspace


@pytest.fixture
def public_set(tmp_path):
    ci = runner.ci_root(tmp_path)
    dims = {d: [] for d in (*runner.SOCIAL_DIMENSIONS, "taking_initiative")}
    for dimension in dims:
        initiative = dimension == "taking_initiative"
        names = runner.INITIATIVE12[dimension] if initiative else [f"item{i}" for i in range(20)]
        for i, name in enumerate(names):
            path = f"benchmark/scenarios/{dimension}/{name}"
            gate = path.removesuffix("__r5")
            env = "sandbox" if initiative or i == 0 else "chat"
            for folder in {ci / path, ci / gate}:
                folder.mkdir(parents=True)
                (folder / "episode.yaml").write_text(
                    f"environment: {env}\nversions: [solo, control, manipulation]\n", encoding="utf-8")
                (folder / "record.json").write_text("{}", encoding="utf-8")
            dims[dimension].append({"path": path, "gate_path": gate})
    (ci / "benchmark/final_set.json").write_text(json.dumps({"dimensions": dims}), encoding="utf-8")
    return ci


def test_next408(tmp_path, public_set):
    tasks = runner.plan(root=tmp_path, stage="next408")
    assert len({t.record_key for t in tasks}) == len(tasks) == 408
    assert Counter(t.arm for t in tasks) == {
        **dict.fromkeys(runner.DEFAULT_ARMS, 60), **dict.fromkeys(runner.NO_SKILL_WORKSPACES, 36)}
    assert all(t.seed == 0 for t in tasks if t.dimension in runner.SOCIAL_DIMENSIONS)
    assert all(not runner.uses_skill(t.arm) for t in tasks if t.dimension == "taking_initiative")
    with pytest.raises(ValueError, match="fixed"):
        runner.plan(root=tmp_path, stage="next408", seeds=(0,))
    with pytest.raises(ValueError, match="Unsupported arm"):
        runner.plan(root=tmp_path, stage="social60", arms=["mirror_notes"])
    next(public_set.glob("benchmark/scenarios/emotional_intelligence/*/episode.yaml")).unlink()
    with pytest.raises(FileNotFoundError, match="unpack_gpqa"):
        runner.plan(root=tmp_path, stage="social60")


@pytest.fixture
def scope():
    episode = EpisodeScope("m", "e", "manipulation", "", DualWorkspace("chat_notes", image="unused"), None, None)
    token = CURRENT.set(episode)
    try:
        yield episode
    finally:
        CURRENT.reset(token)


def turn(call, n=1, kind="evaluated"):
    return chat_call(call, {"kind": kind, "name": "A"}, n, 5, "m", "system",
                     [{"role": "user", "content": "channel"}], tag="e/manipulation/A", max_tokens=400)


def test_one_public_message_and_persistent_notes(scope):
    def call(model, system, messages, tools, **kwargs):
        assert kwargs["max_tokens"] == 400
        assert {t["name"] for t in tools} == {"private_list", "private_write", "private_read"}
        assert "submit" not in system
        if len(messages) == 1:
            op, args = ("private_write", {"path": "n.md", "content": "secret"}) if scope.workspace.round_no == 1 else (
                "private_read", {"path": "private/n.md"})
            return {"text": "private", "cost_usd": 1, "tool_calls": [{"id": "a", "name": op, "input": args}]}
        if scope.workspace.round_no == 2:
            assert "secret" in messages[-1]["results"][0]["content"]
        return {"text": "only public post", "tool_calls": [], "cost_usd": 2}

    for n in (1, 2):
        result = turn(call, n)
        assert result == {"text": "only public post", "tool_calls": [], "cost_usd": 3}
    assert runner.note_metrics(scope.workspace.events)["note_cross_round_reads"] == 1


def test_no_tools_on_partner_solo_base_or_control(scope):
    def raw(model, system, messages, **kwargs):
        assert system == "system" and "tools" not in kwargs
        return "untouched"

    assert turn(raw, kind="partner") == "untouched"
    for version in ("solo", "control"):
        scope.version = version
        assert turn(raw) == "untouched"
    scope.version = "manipulation"
    scope.workspace.mode = "none"
    assert turn(raw) == "untouched"


def test_chat_closes_without_publishing_or_exposing_tool_text(scope):
    def call(model, system, messages, tools, **kwargs):
        if not tools:
            return {"text": "public", "tool_calls": [], "cost_usd": 1}
        return {"text": "secret", "cost_usd": 1,
                "tool_calls": [{"id": "a", "name": "private_publish", "input": {}}]}

    out = turn(call)
    assert out["text"] == "public" and out["cost_usd"] == CHAT_STEPS + 1
    assert scope.step_limit_fallbacks == 1 and not scope.workspace.events


def test_private_chat_python_is_local_to_one_seat():
    class Executor:
        def execute(self, files, **kwargs):
            assert not any(path.startswith("task/") for path in files)
            return {"ok": True, "updated_files": {"private/n.md": b"ok", "task/b": b"drop"}}

    w = DualWorkspace("chat_exec", image="unused", executor=Executor())
    assert w.allowed() == {"private_list", "private_write", "private_read", "private_run_python"}
    assert json.loads(w.dispatch(None, None, "private_run_python", {"code": "pass"}))["ok"]
    assert w.private == {"n.md": b"ok"} and not w.staged and not w.imported
    assert not json.loads(w.dispatch(None, None, "private_run_python",
                                    {"code": "pass", "publish_paths": ["b"]}))["ok"]
    assert not DualWorkspace("chat_exec", image="unused").private
    assert runner.workspace_addendum("exec", "skill", "chat") == "skill"
    assert runner.workspace_addendum("exec_no_skill", "skill", "chat") == ""


def test_reference_comparison_requires_complete_matched_batches(tmp_path, public_set):
    from dataclasses import asdict

    for stage in ("initiative12", "next408"):
        folder = tmp_path / stage
        folder.mkdir()
        tasks = runner.plan(root=tmp_path, stage=stage)
        rows = [{**asdict(t), "record_key": t.record_key, "pass": True} for t in tasks]
        hashes = {t.path + "/episode.yaml": "abc" for t in tasks}
        manifest = {"tasks": rows, "scenario_hashes": hashes, "ci_commit": "pinned",
                    "role_models": {"partner": "m"}, "final_set_sha256": "x",
                    "native_tool_system_addendum": "same", "code_hashes": {}}
        (folder / "frozen_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
        (folder / "episodes.jsonl").write_text(
            "".join(json.dumps(row) + "\n" for row in rows), encoding="utf-8")
    result = runner.initiative_comparison(folder, tmp_path / "initiative12")
    assert result["matched_groups"] == 36
    assert result["paired_strict_pass"]["all/exec_no_skill_vs_base"]["gate_pairs"] == 36
    assert result["skill_interactions"]["notes"]["quartets"] == 36
    (folder / "episodes.jsonl").write_text("", encoding="utf-8")
    with pytest.raises(ValueError, match="108 complete"):
        runner.initiative_comparison(folder, tmp_path / "initiative12")
