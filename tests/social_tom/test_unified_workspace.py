"""Offline SocialExec protocol tests. Only the Docker guest executes shell commands."""
from dataclasses import replace
import hashlib
import json
from types import SimpleNamespace

import pytest

from socialrsi.adapters.benchmarks.rhs import RepeatedHideSeekAdapter
from socialrsi.agents.social_tom import (
    METHOD_SOCIALEXEC, SOCIAL_TOM_BUDGET_POLICY, build_social_tom_agent, resolve_method_id,
)
from socialrsi.experiments import ct, hanabi, rhs, social_tom_suite
from socialrsi.workspace import unified
from socialrsi.workspace.errors import WorkspaceValidationError
from socialrsi.workspace.shell import ShellWorkspace
from socialrsi.workspace.shell_backend import ShellExecResult


@pytest.mark.parametrize("experiment", (ct, hanabi, rhs))
def test_canonical_entry_preserves_defaults_and_freezes_only_one_tool(experiment, monkeypatch):
    monkeypatch.setattr(social_tom_suite, "_docker_image_id", lambda _: "offline")
    monkeypatch.setattr(hanabi, "hle_image_id", lambda _: "offline")
    args = SimpleNamespace(split="smoke", limit=1, roles=["seeker"], seats=["P0"],
                           opponents=["WSLS" if experiment is rhs else "ToM0"], partners=["hle_simple"])
    assert METHOD_SOCIALEXEC not in {ep.arm for ep in experiment.plan(args)}
    args.arms = ["A", "C1", "C2", "S4", "SocialExec"]
    tasks = experiment.plan(args)
    assert len({ep.pair_key for ep in tasks}) == 1
    manifest = experiment.build_manifest(tasks)
    workspaces = manifest["shell_workspaces"]
    assert workspaces[resolve_method_id("C1")] == workspaces[resolve_method_id("C2")]
    assert "policy_tool" in workspaces[resolve_method_id("S4")]
    current = workspaces[METHOD_SOCIALEXEC]
    assert current["protocol"] == unified.PROTOCOL and "policy_tool" not in current
    assert current["tool"]["name"] == "bash"
    assert set(current["tool"]["input_schema"]["properties"]) == {"command"}
    assert "src/socialrsi/workspace/unified.py" in manifest["hashes"]
    assert {"w/pool.py", "w/decision.py", "w/_trials.py", "w/_records.py"} <= current["library_sha256"].keys()
    original = workspaces[resolve_method_id("S4")]["library_sha256"]
    assert current["library_sha256"]["w/_records.py"] == original["w/__init__.py"]
    assert current["library_sha256"]["w/_trials.py"] == original["w/trials.py"]
    with pytest.raises(ValueError):
        resolve_method_id("SocialExec", benchmark="craft")


def decide(agent, n):
    state = SimpleNamespace(round_no=n, evaluated_role="seeker", cumulative_payoff=n - 1,
                            opponent_name="secret", events=[{"hidden": 3}],
                            history=[dict(round=i, eval_choice=0, opp_choice=0, eval_payoff=1,
                                          q_truth=.51, b_truth=.34) for i in range(1, n)])
    return agent.decide_turn(adapter=RepeatedHideSeekAdapter(), state=state, seat_name="seeker",
                             turn_idx=n, tag_prefix="test")


def player(*commands, backend=None, budget=SOCIAL_TOM_BUDGET_POLICY):
    calls = []
    queue = iter(commands)

    def model(model, system, messages, tools, **kwargs):
        assert not tools or [t["name"] for t in tools] == ["bash"]
        calls.append((system, messages, tools))
        cmd = next(queue)
        args = cmd if isinstance(cmd, dict) else {"command": cmd}
        return dict(text="" if cmd else '{"action":0}', usage={"input_tokens": 8, "output_tokens": 2},
                    reasoning_content="private reasoning", finish_reason="tool_calls" if cmd else "stop",
                    tool_calls=[dict(id=str(len(calls)), name="bash", input=args)] if cmd else [])

    agent = build_social_tom_agent(method_id="SocialExec", benchmark="rhs", episode_key="test", seat_name="seeker",
                                   call_model=model, model="scripted", budget_policy=budget)
    if backend:
        agent.workspace.backend = backend
    return agent, calls


SCRIPT = """# Inspect the latest replies
from w import c, moves, new_moves, trials, note, notes
from w.pool import allocations, marginals
from w.decision import evaluate, regret
assert moves == c['round_history']
assert new_moves == moves[-1:]
assert len(trials) == len(moves) == c['round'] - 1
for i, (before, replies) in enumerate(trials):
    assert replies == moves[i:i+1] and before['round_history'] == moves[:i]
assert list(allocations([1])) == [(0,), (1,)]
assert marginals({'x': 1}, [['x']]) == [{'x': 1.0}]
assert regret(evaluate([1], {'x': 1}, lambda a,x: a+x)) == [(1,0)]
if not trials:
    note(hypothesis='switch', fact='opening', question='again?')
else:
    assert notes['hypothesis'] == 'switch'
    note(fact='second', question='')
print('fresh', c['round'])
print('{"action":1}')
"""
INSTALL = "cat >auto.py <<'PY'\n" + SCRIPT + "PY\npython auto.py"
STOP = "mv auto.py manual.py"


class Guest:
    def __init__(self):
        self.executed = []
        self.failure = {}

    def run(self, command, files, inputs, library):
        self.executed.append(command)
        if self.failure.get("reject"):
            raise WorkspaceValidationError("invalid snapshot")
        assert all(k not in str(inputs) for k in ("q_truth", "b_truth", "secret", "hidden"))
        n = json.loads(inputs["context.json"])["round"]
        if command == INSTALL:
            files["auto.py"] = SCRIPT.encode()
            files[".notes.json"] = b'{"hypothesis":"switch","fact":"opening","question":"again?"}'
        if command == STOP:
            files["manual.py"] = files.pop("auto.py")
        if command == unified.RUN_CHECK:
            files[".notes.json"] = b'{"hypothesis":"switch","fact":"second"}'
        result = ShellExecResult(command, f'fresh {n}\n{{"action":1}}\n', "", 0, False, False, .02)
        return replace(result, **self.failure), files


@pytest.mark.parametrize("docker", (False, True))
def test_check_runs_with_fresh_evidence_before_inference_and_can_be_retired(docker):
    if docker and not social_tom_suite._docker_image_id("socialexec-ci:py312"):
        pytest.skip("Needs the isolated workspace image")
    agent, calls = player(INSTALL, None, None, STOP, None, "python manual.py", None,
                          backend=None if docker else Guest())
    results = [decide(agent, step) for step in range(1, 5)]
    assert [r.budget["model_calls"] for r in results] == [2, 1, 2, 2]
    assert [r.budget["tool_calls"] for r in results] == [1, 1, 2, 1]
    assert all(r.action.name == "choose_0" and not r.audit["program_submitted"] for r in results)
    assert [r.audit["bash_summary"]["scheduled_checks"] for r in results] == [0, 1, 1, 0]
    assert all(a["exit_code"] == 0 and a["result_delivered"] for a in agent.workspace.audit)
    assert len({s for s, _, _ in calls}) == 1
    assert "private reasoning" in str(calls[1]) and "private reasoning" not in str(calls[2])
    assert "Inspect the latest replies" in str(calls[2]) and "t1 ok" in str(calls[2])
    assert all(x in str(calls[2]) for x in ("switch", "opening", "again?", "fresh 2"))
    assert "fresh 1" not in str(calls[2]) and str(calls[2]).count("fresh 2") == 1
    assert "second" in str(calls[3]) and "again?" not in str(calls[3])
    assert "manual.py" in str(calls[5]) and "scheduled data" not in str(calls[5])
    assert results[-1].audit["bash_summary"]["cross_turn_script_reuse"]
    assert json.loads(agent.workspace._inputs["trials.json"])["history_fields"] == ["round_history"]
    assert all(s not in str(calls) for s in ("hidden", "secret", "q_truth", "b_truth"))


@pytest.mark.parametrize("failure", ({"exit_code": 1}, {"timed_out": True}, {"truncated": True}, {"reject": True},
                                      {"snapshot_error": "invalid"}))
def test_failure_pauses_until_explicit_retest(failure):
    backend = Guest()
    agent, calls = player(INSTALL, None, None, "python auto.py", None, None, backend=backend)
    decide(agent, 1)
    backend.failure = failure
    assert decide(agent, 2).action.name == "choose_0"
    assert "paused" in str(calls[2])
    backend.failure = {}
    assert decide(agent, 3).audit["bash_summary"]["scheduled_checks"] == 0
    assert decide(agent, 4).audit["bash_summary"]["scheduled_checks"] == 1


def test_revise_after_counterexample_only_runs_the_new_version():
    if not social_tom_suite._docker_image_id("socialexec-ci:py312"):
        pytest.skip("Needs the isolated workspace image")
    first = """cat >auto.py <<'PY'
# Check a conjecture
from w import new_moves
if any(m['opponent_choice'] != 1 for m in new_moves):
    print('counterexample')
PY"""
    revised = """cat >auto.py <<'PY'
# Count observed zeros
from w import moves
print('zeros', sum(m['opponent_choice'] == 0 for m in moves))
PY"""
    agent, calls = player(first, None, revised, None, None)
    decide(agent, 1)
    old = agent.workspace.audit[-1]["armed_sha256"]
    decide(agent, 2)
    assert "counterexample" in str(calls[2])
    assert agent.workspace.audit[-1]["armed_sha256"] != old
    assert decide(agent, 3).budget["model_calls"] == 1
    assert "zeros 2" in str(calls[-1]) and "counterexample" not in str(calls[-1])


def test_oversized_scheduled_evidence_does_not_displace_the_native_action():
    backend = Guest()
    agent, calls = player(INSTALL, None, None, backend=backend)
    decide(agent, 1)
    backend.failure = {"stdout": "X" * 4000}
    agent.budget_policy = replace(SOCIAL_TOM_BUDGET_POLICY, max_total_tokens_per_turn=2200)
    result = decide(agent, 2)
    assert result.action.name == "choose_0" and result.budget["model_calls"] == 1
    assert calls[-1][-1] is None and "XXXX" not in str(calls[-1])
    assert not result.audit["bash_audit"][0]["result_delivered"]


def test_check_respects_last_tool_and_never_calls_model_twice():
    limited = replace(SOCIAL_TOM_BUDGET_POLICY, max_tool_calls_per_turn=1)
    agent, calls = player(INSTALL, None, None, None, backend=Guest(), budget=limited)
    decide(agent, 1)
    second = decide(agent, 2)
    assert second.budget["tool_calls"] == second.budget["model_calls"] == 1
    assert calls[-1][-1] is None and "fresh 2" in str(calls[-1])
    agent.budget_policy = replace(limited, max_private_steps_per_turn=0)
    assert decide(agent, 3).budget["tool_calls"] == 0
    assert "fresh 3" not in str(calls[-1])


def test_duplicate_reads_are_turn_local_and_code_is_never_cached():
    backend = Guest()
    read, run = "cat context.json", "python custom.py"
    agent, calls = player(read, read, run, run, {"command": read, "submit": True}, None, read, None, backend=backend)
    first = decide(agent, 1)
    assert first.audit["bash_summary"]["repeated_reads_skipped"] == 1
    assert first.budget["tool_calls"] == 5 and first.action.name == "choose_0"
    assert "Same input" in str(calls[2]) and "Expected bash" in str(calls[5])
    assert decide(agent, 2).audit["bash_summary"]["repeated_reads_skipped"] == 0
    assert backend.executed == [read, run, run, read]


def test_bounded_preview_retains_decisive_tail_and_never_chops_a_short_result():
    row = dict(stdout="x"*1800, stderr="", warning="", exit_code=0, truncated=False)
    assert row["stdout"] in unified.receipt(row, "") and not row["preview_clipped"]
    row.update(stdout="first\n" + "middle\n"*500 + "last", stderr="y"*2400 + "error tail")
    for scheduled, cap in ((False, unified.PREVIEW), (True, unified.SCHEDULED_PREVIEW)):
        row["scheduled_check"] = scheduled
        preview = unified.receipt(row, "")
        assert len(preview) <= cap and row["preview_clipped"]
        assert all(x in preview for x in ("first", "last", "error tail", "_runs/last.out", "_runs/last.err"))
    files = {f"s{i}.py": b"# " + b'"'*64 for i in range(10)}
    files[".notes.json"] = json.dumps(dict.fromkeys(("fact", "hypothesis", "question"), '"'*160)).encode()
    text = unified.reminder(files, [])
    assert len(text) <= unified.MAX_REMINDER and json.loads(text)["more"] > 0


def test_mismatched_seat_or_prefix_leaves_last_input_unchanged():
    shell = ShellWorkspace(episode="test", seat="P0", unified_mode=True)
    shell.begin_turn(context={"seat": "P0", "round": 1}, history=[], events=[], public_moves=[{"id": 1}])
    previous = dict(shell._inputs)
    for seat in ("P1", "P0"):
        with pytest.raises(ValueError):
            shell.begin_turn(context={"seat": seat, "round": 2}, history=[], events=[], public_moves=[])
        assert shell._inputs == previous
    assert not unified.check_ready({"auto.py": b"different code"}, [{"armed_sha256": "stale"}])


@pytest.mark.parametrize("case,action", [
    ("p2:ct_b32:P1:ToM0:C1:4", {"action": "accept"}),
    ("p1:hanabi_d06:P0:hle_simple:C:11", {"action_type": "DISCARD", "card_index": 0}),
    ("p2:rhs_s03:seeker:WSLS:C1:40", {"action": 0}),
])
def test_guest_reconstructs_native_screen_prefix(case, action, tmp_path):
    """Compare every input and reply window with independently replayed seat data."""
    from socialrsi.experiments import social_tom_prefix as p

    if not (p.ROOT / "runs" / "parallel" / p.QUEUES[case[:2]] / "queue.json").is_file():
        pytest.skip("Requires local P1/P2 traces")
    if not social_tom_suite._docker_image_id("socialexec-ci:py312"):
        pytest.skip("Requires the isolated workspace image")
    bench = case.split(":")[1].split("_")[0]
    if not p.BENCHMARKS[bench].check_deps()["ready"]:
        pytest.skip(f"Requires local {bench} dependencies")
    args = p.parse_args(["--dry-run", "--prior-views", "--run-dir", str(tmp_path),
                         "--case", case, "--arms", "SocialExec"])
    prefixes, (task,), manifest = p.plan(args)
    prefix, seat, adapter = prefixes[case], task.evaluated_seat, p.SEATS[bench]()
    current = p._trial_projection(adapter, prefix.visible, seat, prefix.visible.decision)
    moves = current["public_moves"]
    prior = prefix.prior_views
    windows = []
    for i, old in enumerate(prior):
        start = len(old["public_moves"])
        end = len(prior[i + 1]["public_moves"]) if i + 1 < len(prior) else len(moves)
        windows.append([{**old["parameters"], **old["context"]}, moves[start:end]])
    expected = [{**current["parameters"], **current["context"]}, moves, windows[-1][1], windows]
    fingerprint = hashlib.sha256(json.dumps(expected, sort_keys=True).encode()).hexdigest()
    seen = []

    def model(model, system, messages, tools, **kwargs):
        seen.append(messages)
        assert fingerprint in str(messages)
        return dict(text=json.dumps(action), usage={"input_tokens": 1, "output_tokens": 1})

    agent = build_social_tom_agent(method_id=task.arm, benchmark=bench, episode_key="test", seat_name=seat,
                                   call_model=model, model="scripted", docker_image=manifest["docker_image_id"])
    historical = ShellWorkspace(episode="s4", seat=seat, compact=True, with_trials=True)
    for view in prior:
        agent.workspace.begin_turn(**view)
        historical.begin_turn(**view)
    historical.begin_turn(**current)
    source = """import hashlib, json
from w import c, moves, new_moves, trials
print(hashlib.sha256(json.dumps([c, moves, new_moves, trials], sort_keys=True).encode()).hexdigest())
"""
    agent.workspace.dispatch("bash", {"command": "cat >auto.py <<'PY'\n" + source + "PY"})
    result = agent.decide_turn(adapter=adapter, state=prefix.visible, seat_name=seat,
                               turn_idx=prefix.visible.decision, tag_prefix="offline")
    assert len(seen) == 1 and result.action and result.audit["bash_summary"]["scheduled_checks"] == 1
    for secret in (task.other_roles, task.item_id, "env_seed", "true_hands", "q_truth", "b_truth"):
        assert secret not in str(seen) + str(agent.workspace._inputs)
    before = len(historical._inputs["trials.json"])
    after = len(agent.workspace._inputs["trials.json"])
    print(f"{case} | {len(prior)} past decisions | trials.json bytes {before} -> {after}")
    if bench == "rhs":
        assert after < before // 3
