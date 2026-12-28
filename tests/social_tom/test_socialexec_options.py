"""CLI and replay identities. No simulator, cached answers or provider needed."""
import argparse
from contextlib import nullcontext
from dataclasses import FrozenInstanceError
from unittest.mock import Mock

import pytest

from socialrsi.experiments import socialexec_main as cli
from socialrsi.experiments.socialexec_main import batch, controller
from socialrsi.experiments.socialexec_main.options import Options


CASES = {"C015": {"benchmark": "ct"}}


def parse(*argv):
    parser = argparse.ArgumentParser()
    cli.add_parser(parser.add_subparsers())
    return parser.parse_args(["socialexec-main", *argv])


@pytest.mark.parametrize("argv,expected", [
    (("play", "--route", "galaxy"), 16),
    (("play", "--route", "second"), 16),
    (("play", "--route", "pair", "--arm", "scope"), 16),
    (("play", "--route", "second", "--workers", "3"), 3),
    (("play", "--route", "sybil"), 6),
    (("play", "--route", "galaxy", "--arm", "program"), 6),
    (("verify", "--route", "second"), 6),
])
def test_worker_count_by_route_and_override(monkeypatch, argv, expected):
    schedule = Mock()
    monkeypatch.setattr(batch, "schedule", schedule)
    monkeypatch.setattr(batch, "choose", lambda *_: CASES)
    cli.dispatch(parse(*argv))
    assert schedule.call_args.args[3] == expected


@pytest.mark.parametrize("value", ["0", "17"])
def test_explicit_invalid_workers_are_not_replaced_by_default(value):
    with pytest.raises(ValueError, match="workers"):
        cli.dispatch(parse("play", "--route", "second", "--workers", value))


@pytest.mark.parametrize("task,route", [("author", "galaxy"), ("probe", "second")])
def test_author_and_probe_share_the_paid_default(monkeypatch, task, route):
    from socialrsi.experiments.socialexec_main import author, native, selection
    worker = Mock()
    monkeypatch.setattr(native.plan, "check_images", lambda: None)
    monkeypatch.setattr(author, "author", worker)
    monkeypatch.setattr(selection, "probes", worker)
    cli.dispatch(parse(task, "--route", route))
    worker.assert_called_once_with(route, 16)


def extension(folder, *, method="evaluate_action"):
    files = batch.selected("ct")
    files["rules.py"] += f"\n    def {method}(self, c, move):\n        return {{}}\n"
    for name, source in files.items():
        (folder / name).write_text(source, encoding="utf8")
    return files


def test_defaults_and_independent_switches():
    assert parse("play").arm == "full"
    assert batch._variant("full", CASES) == ("full", Options(), None)
    assert batch._variant("scope", CASES) == ("scope", Options(scope=True), None)
    assert batch._variant("recheck", CASES) == ("recheck", Options(), None)
    opts = Options(shadow=True, comparison="compare_actions")
    assert not opts.review_disagreement
    with pytest.raises(FrozenInstanceError):
        opts.review_disagreement = True
    with pytest.raises(ValueError, match="shadow"):
        Options(review_disagreement=True)
    with pytest.raises(ValueError, match="comparison"):
        Options(comparison="unknown")


@pytest.mark.parametrize("argv", [
    ("status", "--shadow"), ("play", "--arm", "text", "--shadow"),
    ("verify", "--arm", "program", "--read-runtime"), ("play", "--workspace", "."),
    ("verify", "--review-disagreement"),
])
def test_invalid_switches_never_start_a_campaign(argv, monkeypatch):
    monkeypatch.setattr(batch, "schedule", Mock(side_effect=AssertionError))
    with pytest.raises(ValueError):
        cli.dispatch(parse(*argv))


def test_options_cannot_reuse_reserved_routes_or_wrong_shards(monkeypatch):
    monkeypatch.setattr(batch.plan, "check_images", Mock(side_effect=AssertionError))
    opts = Options(scope=True, shadow=True)
    with pytest.raises(RuntimeError, match="follow-up"):
        batch.schedule("scope", CASES, "pair", 1, options=opts)
    with pytest.raises(RuntimeError, match="shard"):
        batch.schedule("scope", CASES, "sybil", 1, options=opts)
    with pytest.raises(RuntimeError, match="shard"):
        batch.schedule("full", {"F001": {"benchmark": "hanabi"}}, "galaxy", 1,
                       options=Options(shadow=True))


@pytest.mark.parametrize("comparison", ["compare_actions", "branches", "expected_value"])
def test_comparison_requires_matching_extension_and_unchanged_base(tmp_path, comparison):
    opts = Options(comparison=comparison)
    with pytest.raises(ValueError, match="requires"):
        batch._variant("full", CASES, opts)
    method = "evaluate_action" if comparison == "compare_actions" else "value_branches"
    files = extension(tmp_path, method=method)
    name, selected, bound = batch._variant("full", CASES, opts, tmp_path)
    assert selected == opts and bound == files
    assert name.startswith(comparison + "-")
    (tmp_path/"rules.py").write_text(files["rules.py"] + "\n", encoding="utf8")
    assert batch._variant("full", CASES, opts, tmp_path)[0] != name
    with pytest.raises(RuntimeError, match="one task"):
        batch._variant("full", {**CASES, "R001": {"benchmark": "rhs"}}, opts, tmp_path)
    for file in ("rules.py", "tests.py"):
        (tmp_path/file).write_text("# changed\n" + files[file], encoding="utf8")
        with pytest.raises(RuntimeError, match="preserve"):
            batch._variant("full", CASES, opts, tmp_path)
        (tmp_path/file).write_text(files[file], encoding="utf8")


def test_appended_source_cannot_change_the_guard_or_register_a_bad_signature(tmp_path):
    files = extension(tmp_path)
    opts = Options(comparison="compare_actions")
    prefix = batch.selected("ct")["rules.py"]
    changed = files["rules.py"].replace(prefix, prefix + "\n        return 'altered'\n")
    (tmp_path/"rules.py").write_text(changed, encoding="utf8")
    with pytest.raises(RuntimeError, match="frozen function"):
        batch._variant("full", CASES, opts, tmp_path)
    invalid = files["rules.py"].replace("evaluate_action(self, c, move)", "evaluate_action(self, c)")
    with pytest.raises(ValueError, match="requires evaluate_action"):
        opts.validate_methods(invalid)


def test_run_and_replay_use_the_same_distinct_receipt_namespace(tmp_path, monkeypatch):
    """Changing any input must not silently resume the completed scope group."""
    monkeypatch.setattr(batch, "ROOT", tmp_path)
    monkeypatch.setattr(batch.plan, "check_images", lambda: None)
    files = extension(tmp_path)
    asked, stored = [], Mock()
    def fake_session(game, data, docs, call, *, options):
        assert options == Options(scope=True, shadow=True, review_disagreement=True,
                                  comparison="compare_actions")
        assert data == files
        return call
    def simulate(row, files, agent, *, progress):
        agent(1, 0, [])
        if progress:
            progress({"turn": 1})
        return dict(pair=row["pair_key"], score=1, turns=[{}])
    def receipts(route=None):
        return nullcontext((lambda key, *_: asked.append((route, key)), stored, None))
    monkeypatch.setattr(batch, "requests", receipts)
    monkeypatch.setattr(controller, "SocialExec", fake_session)
    monkeypatch.setattr(batch, "run", simulate)
    existing = tmp_path / "episodes/scope/C015.json"
    existing.parent.mkdir(parents=True)
    existing.write_text("old", encoding="utf8")
    args = ["--cases", "C015", "--arm", "scope", "--shadow", "--review-disagreement",
            "--comparison", "compare_actions", "--workspace", str(tmp_path)]
    cli.dispatch(parse("play", "--route", "galaxy", *args))
    cli.dispatch(parse("verify", *args))
    tag = stored.call_args.args[0]
    assert tag.startswith("scope+shadow+review_disagreement+compare_actions-")
    assert asked == [("galaxy", tag+"/r0"), (None, tag+"/r0")]
    assert (tmp_path/"episodes"/(tag+".json")).exists()
    assert (tmp_path/"progress"/(tag+".json")).exists()
    assert existing.read_text(encoding="utf8") == "old"


def test_readable_runtime_is_separate_and_content_bound(monkeypatch):
    from socialrsi.experiments.socialexec_main import runtime
    opts = Options(read_runtime=True)
    first, _, _ = batch._variant("full", CASES, opts)
    assert first.startswith("read_runtime-")
    monkeypatch.setattr(runtime, "runtime_sources", lambda: {"runtime/loop.py": "# changed\n"})
    assert batch._variant("full", CASES, opts)[0] != first
