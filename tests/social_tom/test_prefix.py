"""Offline fixed-prefix tests. Optional integration checks use the original local runs."""
from contextlib import nullcontext
from copy import deepcopy
import json
from threading import BoundedSemaphore
from types import SimpleNamespace

import pytest

from socialrsi.agents.social_tom import ALIAS_TO_METHOD
from socialrsi.experiments import ct, hanabi, rhs, social_tom_prefix as p
from socialrsi.experiments.social_tom_suite import OfflineSmokeBilling, play_social_tom_episode
from socialrsi.runtime.storage import append_jsonl_atomic, read_jsonl, save_snapshot


def scripted(payload, calls):
    def call(model, system, messages, tools=None, **kwargs):
        calls.append((system, messages, kwargs))
        return {"text": json.dumps(payload), "usage": {"input_tokens": 10, "output_tokens": 7},
                "tool_calls": [], "cost_usd": 0, "finish_reason": "stop"}
    return call


@pytest.fixture(scope="module")
def source(tmp_path_factory):
    """Generate a small real CT run, even on machines without the P1/P2 transcripts."""
    root = tmp_path_factory.mktemp("source")
    run = root / "ct" / "fixture"
    task, = ct.plan(SimpleNamespace(items=["ct_b32"], seats=["P1"], opponents=["ToM0"], arms=["A"]))
    manifest = ct.build_manifest([task])
    save_snapshot(run / "frozen_manifest.json", manifest)
    queue = {"jobs": [{"benchmark": "ct", "run_dir": str(run), "manifest_sha256": p._digest(manifest)}]}
    save_snapshot(root / "parallel" / p.QUEUES["p2"] / "queue.json", queue)
    calls = []

    def propose(*args, **kwargs):
        offer = [1, 2, 1, 0, 1] if not calls else [1, 1, 1, 0, 1]
        return scripted({"action": "propose", "offer": offer}, calls)(*args, **kwargs)

    record, trace = play_social_tom_episode(
        episode=task, adapter_factory=lambda _: ct.ColoredTrailsAdapter(),
        call_model=propose, partner_controller_factory=lambda *_: None, run_dir=run,
    )
    assert record["primary_score"] == -5
    for turn in trace["turns"]:
        turn["audit"] = {"private": "NEVER_REPLAY_OLD_BASH"}
    save_snapshot(run / record["trace"], trace)
    append_jsonl_atomic(run / "episodes.jsonl", record)
    return root


def args(source, tmp_path, *extra):
    return p.parse_args(["--runs-root", str(source), "--run-dir", str(tmp_path),
                         "--case", "p2:ct_b32:P1:ToM0:A:4", "--arms", "A", "C1", *extra])


def test_dry_run_pairs_and_source_only(source, tmp_path, monkeypatch):
    monkeypatch.setattr(p, "load_gateway_credentials_checked", lambda *_: pytest.fail("gateway touched"))
    cases = tmp_path / "cases.txt"
    cases.write_text("# Earlier decision\np2:ct_b32:P1:ToM0:A:2\n", encoding="utf-8-sig")
    result = p.run(args(source, tmp_path, "--dry-run", "--cases-file", str(cases), "--repeats", "2"))
    assert (result["api_calls"], result["paired_units"], result["decisions"]) == (0, 4, 8)
    frozen = json.loads((tmp_path / "preview_manifest.json").read_bytes())
    assert len(set(frozen["keys"])) == 8
    assert not (tmp_path / "balance.json").exists()
    assert not (tmp_path / "episodes.jsonl").exists()
    original = frozen["extra"]["cases"]["p2:ct_b32:P1:ToM0:A:2"]["original"]
    assert original["reply"]["outcome"] == "propose"
    assert not original["terminal"] and original["terminal_score"] is None
    with pytest.raises(ValueError, match="Missing focal"):
        p.load_prefix("p2:ct_b32:P1:ToM0:A:3", source, frozen["upstream"])


def test_prior_views_frozen_separately_and_only_before_focal_moves(source, tmp_path, monkeypatch):
    monkeypatch.setattr(p, "load_gateway_credentials_checked", lambda *_: pytest.fail("gateway touched"))
    flags = ("--dry-run", "--case", "p2:ct_b32:P1:ToM0:A:2")
    old = args(source, tmp_path, *flags)
    default, _, manifest = p.plan(old)
    assert manifest["protocol_version"] == "screen_prefix_v1"
    assert all(x.prior_views is None for x in default.values())
    assert all("prior_views_sha256" not in t for t in manifest["tasks"])
    opts = args(source, tmp_path, *flags, "--prior-views")
    assert p.run(opts)["api_calls"] == 0
    prefixes, tasks, updated = p.plan(opts)
    assert updated["protocol_version"] == "screen_prefix_prior_views_v1"
    assert p._digest(json.loads((tmp_path / "preview_manifest.json").read_bytes())) == p._digest(updated)
    later, first = prefixes.values()
    assert first.prior_views == ()
    view, = later.prior_views
    assert view == p._trial_projection(p.SEATS["ct"](), first.visible, "P1", 1)
    assert len(view["public_moves"]) == 1 and view["public_moves"][0]["player"] == "P0"
    assert updated["tasks"][0]["prior_views_sha256"] == p._digest([view])
    assert updated["extra"]["cases"][later.label]["prior_view_count"] == 1
    assert [t["prior_view_count"] for t in updated["tasks"]] == [1, 1, 0, 0]
    assert updated["extra"]["cases"][later.label]["visible_sha256"] == default[later.label].metadata()["visible_sha256"]
    # Mutating an earlier view after planning must fail before the sole new model call.
    view["parameters"]["board"][0][0] = 999
    with pytest.raises(ValueError, match="does not match"):
        p.sample(tasks[0], later, lambda *_: pytest.fail("model touched"), tmp_path, BoundedSemaphore(1))
    save_snapshot(tmp_path / "frozen_manifest.json", updated)
    with pytest.raises(ValueError, match="Frozen"):
        p.run(old)


@pytest.mark.skipif("S4" not in ALIAS_TO_METHOD, reason="Trial workspace unavailable")
def test_only_trials_arms_receive_reconstructed_views(source, tmp_path, monkeypatch):
    opts = args(source, tmp_path, "--dry-run", "--prior-views")
    opts.arms = ["S3", "S4", "S1", "S2"]
    recorded = []
    build = p.build_social_tom_agent

    def capture(**kw):
        agent = build(**kw)
        recorded.append(agent)
        return agent

    monkeypatch.setattr(p, "build_social_tom_agent", capture)
    calls = []
    for enabled in (True, False):
        opts.prior_views = enabled
        prefixes, tasks, _ = p.plan(opts)
        prefix, = prefixes.values()
        for task in tasks:
            result = p.sample(task, prefix, scripted({"action": "accept"}, calls), tmp_path, BoundedSemaphore(1))
            assert result["model_calls"] == 1 and result["tool_calls"] == 0
            agent = recorded[-1]
            ws = agent.workspace
            assert not ws.audit and not ws.files and agent._policy_source is None
            if task.arm_alias in ("S3", "S4"):
                data = json.loads(ws._inputs["trials.json"])
                assert len(data["moves"]) == 3 and len(data["views"]) == int(enabled)
                if enabled:
                    (before, cursor), = data["views"]
                    assert before["round"] == 1 and before["seat"] == "P1"
                    assert cursor == 1 and [m["id"] for m in data["moves"][cursor:]] == [2, 3]
            else:
                assert "trials.json" not in ws._inputs
            ws.files["policy.py"] = b"NEVER_COPY_ACROSS_ARMS"
    assert len(calls) == 8
    def inputs(a):
        return {k: v for k, v in a.workspace._inputs.items() if k != "trials.json"}

    for enabled, disabled in zip(recorded[:4], recorded[4:]):
        assert inputs(enabled) == inputs(disabled)
    wire = json.dumps(calls) + str([a.workspace._inputs for a in recorded])
    for secret in ("ct_b32", "ToM0", "NEVER_REPLAY_OLD_BASH", "NEVER_COPY_ACROSS_ARMS", "other_gain",
                   "opponent_goal", "Action 4", "prefix::", "env_seed", "elapsed_s"):
        assert secret not in wire


def test_verified_replay_and_fresh_workspace(source, tmp_path, monkeypatch):
    options = args(source, tmp_path, "--dry-run")
    options.arms.extend(["S0", "S1", "S2"])
    prefixes, tasks, _ = p.plan(options)
    prefix, = prefixes.values()
    assert prefix.original["other_gain"] == 0 and prefix.original["terminal_score"] == -5
    corrupted = deepcopy(prefix.history)
    corrupted[2]["offer_for_actor"][0] += 1
    with pytest.raises(ValueError, match="event mismatch at turn 3"):
        with p.replay(prefix.source, corrupted):
            pytest.fail("accepted a different opponent response")
    agents = []
    make_agent = p.build_social_tom_agent

    def capture(**kw):
        agent = make_agent(**kw)
        agents.append(agent)
        return agent

    monkeypatch.setattr(p, "build_social_tom_agent", capture)
    calls = []
    model = scripted({"action": "propose", "offer": [1, 0, 1, 0, 1]}, calls)
    for task in tasks:
        res = p.sample(task, prefix, model, tmp_path, BoundedSemaphore(1))
        assert res["outcome"]["reply"]["outcome"] == "accept"
        assert res["outcome"]["terminal_score"] == 595
        assert (res["outcome"]["focal_gain"], res["outcome"]["other_gain"]) == (600, 50)
        assert res["model_calls"] == 1 and res["input_tokens"] == 10
    assert len(calls) == 5 and all(c[1] == calls[0][1] for c in calls)
    wire = json.dumps(calls)
    for agent in agents:
        if hasattr(agent, "workspace"):
            ws = agent.workspace
            assert ws.round == 2 and len(json.loads(ws._inputs["history.json"])) == 3
            assert ws.files == {}
            wire += "".join(v.decode() for v in ws._inputs.values())
    for secret in ("ct_b32", "ToM0", "NEVER_REPLAY_OLD_BASH", "other_gain", "env_seed",
                   "opponent_goal", "Action 4", "prefix::"):
        assert secret not in wire
    assert "Action 1" in wire and "Action 3" in wire
    bad = p.sample(tasks[0], prefix, scripted({"action": "invalid"}, []), tmp_path, BoundedSemaphore(1))
    assert bad["parse_failed"] and bad["repair_attempted"] and bad["outcome"] is None


def test_metered_path_with_fake_transport_and_resume(source, tmp_path, monkeypatch):
    with pytest.raises(SystemExit):
        args(source, tmp_path, "--live")
    calls = []
    model = scripted({"action": "accept"}, calls)
    monkeypatch.setattr(p, "ToolChat", lambda _: nullcontext(model))
    monkeypatch.setattr(p, "load_gateway_credentials_checked", lambda tasks: (None, tasks))
    monkeypatch.setattr(p, "load_billing", lambda *a, **kw: OfflineSmokeBilling())
    monkeypatch.setattr("socialrsi.experiments.social_tom_suite._docker_image_id", lambda _: "test")
    options = args(source, tmp_path, "--live", "--repeats", "2", "--max-balance-drop", "1",
                   "--concurrency", "2", "--no-progress")
    assert p.run(options)["completed_now"] == 4
    assert p.run(options)["completed_now"] == 0 and len(calls) == 4
    rows = list(read_jsonl(tmp_path / "episodes.jsonl"))
    assert len({r["pair_key"] for r in rows}) == 2
    assert all(r["outcome"]["reply"] is None and r["outcome"]["terminal_score"] == -4 for r in rows)
    options.repeats = 3
    with pytest.raises(ValueError, match="Frozen"):
        p.run(options)


@pytest.mark.parametrize("case,action,expected", [
    ("p2:ct_b32:P1:ToM0:C1:4", {"action": "propose", "offer": [1, 0, 1, 0, 1]},
     {"terminal_score": 595, "deal_reached": True}),
    ("p2:ct_b45:P1:ToM0:F4:2", {"action": "accept"}, {"terminal_score": 598, "reply": None}),
    ("p1:hanabi_d06:P0:hle_simple:C:11", {"action_type": "DISCARD", "card_index": 0},
     {"life_delta": 0, "partner_miss": False, "terminal_score": None}),
    ("p2:rhs_s03:seeker:WSLS:C1:40", {"action": 0}, {"payoff": -1, "switched": False, "p_win": 0}),
    ("p2:rhs_s03:hider:ToM2:C:3", {"action": 1}, {"payoff": 1, "p_win": pytest.approx(.87414177)}),
])
def test_native_examples(case, action, expected, tmp_path, monkeypatch):
    bench = case.split(":")[1].split("_")[0]
    if not (p.ROOT / "runs" / "parallel" / p.QUEUES[case[:2]] / "queue.json").exists():
        pytest.skip("Original P1/P2 runs unavailable")
    if bench == "hanabi" and not hanabi.hle_image_id():
        pytest.skip("HLE Docker unavailable")
    if bench == "rhs" and not rhs.tomsup_env_ready()[0]:
        pytest.skip("tomsup unavailable")
    trial = "S3" in ALIAS_TO_METHOD
    options = p.parse_args(["--dry-run", "--prior-views", "--run-dir", str(tmp_path), "--case", case,
                            "--arms", "S3" if trial else "A"])
    prefixes, (task,), _ = p.plan(options)
    prefix = prefixes[case]
    calls = []
    agents = []
    build = p.build_social_tom_agent

    def capture(**kw):
        agents.append(build(**kw))
        return agents[-1]

    monkeypatch.setattr(p, "build_social_tom_agent", capture)
    result = p.sample(task, prefix, scripted(action, calls), tmp_path, BoundedSemaphore(1))
    assert all(result["outcome"][k] == v for k, v in expected.items())
    if bench == "hanabi":
        assert prefix.original["partner_miss"] and result["outcome"]["reply"]["move"]["color"] == "Y"
    if bench == "rhs":
        assert result["outcome"]["opponent_choice"] == prefix.original["opponent_choice"]
    seat = task.evaluated_seat
    public = p.SEATS[bench]()
    with p.replay(prefix.source, prefix.history) as (adapter, state):
        # The archive parser authenticates HLE indices. Check the model against the real live seat.
        assert adapter.seat_view(state, seat) == prefix.visible.view
        live = hanabi.HanabiAdapter() if bench == "hanabi" else adapter
        assert live.render_turn_prompt(state, seat) == public.render_turn_prompt(prefix.visible, seat)
        assert (live.shell_projection(state, seat, prefix.visible.decision)
                == public.shell_projection(prefix.visible, seat, 1))
    assert len(prefix.prior_views) == prefix.visible.decision - 1
    for i, previous in enumerate(prefix.prior_views):
        assert previous["context"]["round"] == i + 1
        assert previous["context"]["seat"] == seat
        if bench == "rhs":
            assert len(previous["parameters"]["round_history"]) == i
    wire = json.dumps(calls) + str(vars(prefix.visible)) + json.dumps(prefix.prior_views)
    if trial:
        ws = agents[0].workspace
        assert ws._inputs == _native_workspace_inputs(prefix)
        wire += str(ws._inputs)
    for secret in (task.other_roles, task.item_id, "env_seed", "offline_truth", "true_hands", "q_truth", "b_truth",
                   "elapsed_s", "input_sha256", "trace_sha256", "record_key"):
        assert secret not in wire


def _native_workspace_inputs(prefix):
    """Build a separate full-game workspace directly on live engine states, with no prefix adapter."""
    from socialrsi.workspace.shell import ShellWorkspace

    source = prefix.source
    seat = source["evaluated_seat"]
    ws = ShellWorkspace(episode="control", seat=seat, compact=True, with_trials=True)
    adapter = p.ADAPTERS[source["benchmark"]]()
    live = hanabi.HanabiAdapter() if source["benchmark"] == "hanabi" else adapter
    state = adapter.initialize(source, seed=source["env_seed"])
    step = 0
    try:
        for event in [*prefix.history, None]:
            if adapter.current_actor(state) == seat:
                step += 1
                ws.begin_turn(**live.shell_projection(state, seat, step),
                              public_moves=live.workspace_moves(state, seat))
                if event is None:
                    return ws._inputs
                adapter.execute_action(state, p._recorded_action(adapter, state, seat, event))
            else:
                adapter.advance_non_evaluated(state, None)
    finally:
        if hasattr(adapter, "close_state"):
            adapter.close_state(state)
