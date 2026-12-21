"""Small offline traces only. No guest script is run."""
import hashlib
import json

import pytest

from socialrsi.analysis.loader import BatchValidationError
from socialrsi.analysis.social_tom_work import audit_run, audit_turns


def bash(command, **kwargs):
    return {"command": command, "exit_code": 0, **kwargs}


def turn(*entries, calls=(), **kwargs):
    return {"call_records": calls, "audit": {"bash_audit": entries, **kwargs}}


def test_doc_repeats_require_earlier_turn_and_same_path():
    first, second, third = audit_turns([
        turn(bash("cd /work && cat ./task.md | head -20"), bash("cat task.md"),
             bash("cat lib/README.md", exit_code=1), bash("echo lib/guide.md")),
        turn(bash("cat lib/README.md /work/context.json"), bash("head /work/task.md 2>/dev/null"),
             bash("cat task.md; python -c 'print(10)'")),
        turn(bash("cd /work/lib && cat README.md guide.md")),
    ])
    assert first["doc_only_calls"] == 2 and first["repeat_doc_turns"] == 0
    assert second["doc_mixed_calls"] == 2 and second["repeat_doc_mixed_calls"] == 1
    assert second["repeat_doc_only_calls"] == 1 and second["repeat_docs"] == "/work/task.md"
    assert third["repeat_docs"] == "/work/lib/README.md"
    assert third["repeat_doc_only_calls"] == 1
    assert second["unknown_task_doc_turns"] == third["repeat_library_doc_turns"] == 1


def test_repeat_library_and_task_content_can_overlap():
    def read(digest):
        return turn(bash("cat task.md lib/pool.md lib/game.md", input_sha256={"task.md": digest}))

    first, changed, skipped, same, missing, after = audit_turns([
        read("a"), read("b"), turn(), read("b"), read(None), read("b"),
    ])
    assert first["repeat_doc_turns"] == skipped["repeat_doc_turns"] == 0
    assert changed["repeat_library_doc_turns"] == changed["changed_task_doc_turns"] == 1
    assert changed["same_task_doc_turns"] == 0
    assert same["same_task_doc_turns"] == 1 and same["changed_task_doc_turns"] == 0
    assert missing["unknown_task_doc_turns"] == after["unknown_task_doc_turns"] == 1


def test_python_doc_reads_and_helper_calls_are_separate_from_mentions():
    row, = audit_turns([turn(
        bash("""python -c 'from pathlib import Path; print(Path("task.md").read_text())'"""),
        bash("""python -c 'print("lib/README.md")'"""),
        bash("""python -c 'from w import compare as check; print(check(a, b))'"""),
    )])
    assert row["docs"] == "/work/task.md" and row["doc_mixed_calls"] == 1
    assert row["w_helper_calls"] == 1 and not row["pool_helper_calls"]


@pytest.mark.parametrize("source", [
    "from w.pool import marginals as m; print(m({}, []))",
    "from w import pool as p; print(p.allocations([1]))",
    "import w.pool; print(w.pool.allocations([2]))",
    "from w.pool import *; print(allocations([2]))",
    "import w.pool as p\ndef choose(): return p.allocations([])\nchoose()",
])
def test_call_site_not_just_import(source):
    row, = audit_turns([turn(bash("python3 - <<'PY'\n" + source + "\nPY", submission="accepted"))])
    assert row["pool_import_calls"] == row["pool_helper_calls"] == row["w_helper_calls"] == 1
    assert row["pool_call_on_submission"] == 1


def test_aliases_inert_or_failed_calls_and_data_access():
    row, = audit_turns([turn(
        bash("python -c 'from w import context as c; print(c.get(1))'"),
        bash("python -c 'import w.pool as p\ndef never(): return p.allocations([])'"),
        bash("python -c 'from w.pool import marginals; print(marginals([],[]))'", exit_code=1),
        bash("echo 'from w.pool import allocations; allocations([])'"),
    )])
    assert row["w_import_calls"] == 2 and row["w_reference_calls"] == 1
    assert row["pool_import_calls"] == 1 and row["pool_helper_calls"] == row["w_helper_calls"] == 0


def test_require_digest_and_invocation_for_script_evidence():
    body = "from w.pool import allocations\nprint(allocations([4]))\n"
    changed = {"check.py": hashlib.sha256(body.encode()).hexdigest(), "note.txt": "abc"}
    first, second, third, fourth = audit_turns([
        turn(bash("cat >check.py <<'EOF'\n" + body + "EOF", changed=changed)),
        turn(bash("python check.py"), workspace_hint="Your private work from earlier decisions (may be stale)"),
        turn(bash("python check.py", changed={"check.py": "unknown"}, deleted=["note.txt"])),
        turn(bash("python check.py")),
    ])
    assert not first["pool_import_calls"] and not first["script_reuse_turns"]
    assert second["note_available_turns"] == second["work_reminder_turns"] == 1
    assert second["script_reuse_turns"] == second["pool_helper_calls"] == 1
    assert not third["script_reuse_turns"] and not third["pool_helper_calls"]
    assert fourth["unresolved_script_calls"] == 1 and not fourth["note_available_turns"]


def test_literal_and_prior_computation_and_after_first_usage():
    calls = [{"input_tokens": 3, "output_tokens": 5}, {"input_tokens": 7, "output_tokens": 8},
             {"input_tokens": 9, "output_tokens": 13, "reasoning_tokens": 10}]
    row, = audit_turns([turn(
        bash("python -c 'print(sum([1, 2]))'", submission="rejected"),
        bash("echo '{}'", submission="accepted", stdout="{}"), calls=calls,
    )])
    assert row["literal_after_computation"] == row["literal_submissions"] == row["program_rejections"] == 1
    assert row["after_first_model_calls"] == 2 and row["after_first_input_tokens"] == 16
    assert row["after_first_output_tokens"] == 21 and row["after_first_reasoning_tokens"] == 10


def test_complete_pairs_and_focal_usage_guard(tmp_path, monkeypatch):
    tasks, episodes = [], []
    arms = {"socialexec_execute": "F", "socialexec_pool": "F4"}
    for pair in ("p1", "p2", "p3"):
        for arm, alias in arms.items():
            key = pair + alias
            task = dict(record_key=key, arm=arm, arm_alias=alias, pair_key=pair, cluster_key=pair,
                        benchmark="ct", protocol_version="test", split="test", smoke_probe_bash=False,
                        run_mode="test", item_id=pair, evaluated_seat="P0", other_roles="P1", env_seed=1,
                        repeat=0, model="test", reasoning_effort="low", opening_sha256="test")
            tasks.append(task)
            if pair == "p3" and alias == "F4":
                continue
            failed = key == "p2F"
            score = 10 if pair == "p1" else 100
            trace = {**task, "turns": [turn(calls=[{"input_tokens": 2}])],
                     "metadata": {"evaluated_initial_utility": 0},
                     "events": [{"kind": "ct_action", "action_idx": 1},
                                {"kind": "ct_terminal", "parse_failed": failed,
                                 "evaluated_final_utility": score + 1, "actions_count": 1}]}
            path = tmp_path / f"{key}.json"
            path.write_text(json.dumps(trace))
            episodes.append({**task, "trace": path.name, "primary_score": score,
                             "parse_failed": failed, "focal_input_tokens": 2})
    manifest = dict(benchmark="ct", arms=list(arms), tasks=tasks, run_mode="test",
                    keys=[task["record_key"] for task in tasks])
    (tmp_path / "frozen_manifest.json").write_text(json.dumps(manifest))
    rows = tmp_path / "episodes.jsonl"
    rows.write_text("\n".join(map(json.dumps, episodes)))
    # A worker can append another game after scoring, before turn audits start.
    # It belongs to the next snapshot. No unvalidated row should be picked up.
    from socialrsi.analysis import social_tom_work as work
    original = work._summarize_snapshot
    live_file = tmp_path / "episodes.jsonl"
    before = live_file.read_bytes()
    def append_after_snapshot(*args, **kwargs):
        snapshot = original(*args, **kwargs)
        with live_file.open("ab") as f:
            f.write(b'\n{"record_key":"later","trace":"new.json"}\n')
        return snapshot
    with monkeypatch.context() as m:
        m.setattr(work, "_summarize_snapshot", append_after_snapshot)
        result = audit_run(tmp_path)
    assert len(result["scores"]) == len(episodes)
    live_file.write_bytes(before)
    assert len(result["turns"]) == 5
    assert sum(s["complete_pair"] for s in result["scores"]) == 2
    for arm in result["arms"]:
        assert arm["complete_pairs"] == 1 and arm["planned_pairs"] == 3
        assert arm["paired_score_mean"] == 10
    path = tmp_path / episodes[0]["trace"]
    trace = json.loads(path.read_text())
    # A zero-action stub with a matching net score isn't a played game.
    incomplete = {**trace, "events": [dict(trace["events"][-1], actions_count=0,
                                           evaluated_final_utility=episodes[0]["primary_score"])]}
    path.write_text(json.dumps(incomplete))
    with pytest.raises(BatchValidationError, match="recomputation mismatch"):
        audit_run(tmp_path)
    trace["turns"].append(turn(bash("python policy.py", policy_event="replay", submission="accepted",
                                    stdout='{"action":"withdraw"}'), program_submitted=True))
    path.write_text(json.dumps(trace))
    arm = next(a for a in audit_run(tmp_path)["arms"] if a["arm"] == episodes[0]["arm"])
    assert arm["turns"] == 4 and arm["voluntary_turns"] == 3
    assert arm["policy_replay_attempts"] == arm["policy_auto_accepted"] == arm["policy_auto_unresolved"] == 1
    assert arm["model_calls"] == 3 and arm["program_submissions"] == arm["bash_calls"] == 0
    episodes[0]["focal_input_tokens"] = 999
    rows.write_text("\n".join(map(json.dumps, episodes)))
    with pytest.raises(BatchValidationError, match="Focal input_tokens"):
        audit_run(tmp_path)


def script_entry(body, name="choice.py", *, run=False, **kwargs):
    source = body.rstrip() + "\n"
    command = f"cat >{name} <<'EOF'\n{source}EOF" + (f"\npython {name}" if run else "")
    return bash(command, changed={name: hashlib.sha256(source.encode()).hexdigest()}, **kwargs)


def test_script_read_execution_and_receipt_are_separate():
    body = "from w.game import c\nprint(max(c['scores']))\n"
    first, read, executed, partial, updated, gone = audit_turns([
        turn(script_entry(body), bash("cat choice.py", stdout=body)),
        turn(bash("cd /work/private && sed -n '1,100p' choice.py", stdout=body),
             bash("nl -ba choice.py"), bash("python choice.py", exit_code=1)),
        turn(bash("cd /work && python ./choice.py", result_delivered=True, stdout="3")),
        turn(bash("""python -c 'exec(open("choice.py").read().split("print")[0])'""")),
        turn(bash("cat choice.py", changed={"choice.py": "different"}), bash("python choice.py")),
        turn(bash("rm choice.py", deleted=["choice.py"]), bash("cat choice.py")),
    ])
    assert not first["script_read_turns"] and not first["script_available_turns"]
    assert read["script_read_only_turns"] == read["verified_script_read_turns"] == 1
    assert read["scripts_read"] == "choice.py" and not read["script_reuse_turns"]
    assert executed["verified_script_reuse_turns"] == executed["script_output_delivered_turns"] == 1
    assert executed["visible_transform_calls"] == 1 and not executed["script_read_turns"]
    assert partial["script_fragment_turns"] == 1 and not partial["script_read_only_turns"]
    assert not updated["script_read_turns"] and not updated["verified_script_reuse_turns"]
    assert updated["unresolved_script_calls"] == 1 and not gone["script_read_turns"]


def test_reads_require_prior_paths_and_success_not_mentions_or_writes():
    first, second, third = audit_turns([
        turn(bash("touch note.txt choice.py", changed={"note.txt": "a", "choice.py": "b"})),
        turn(bash("echo choice.py"), bash("grep choice.py context.json"),
             bash("cat > choice.py"), bash("cat note.txt", exit_code=1),
             bash("""python -c 'open("note.txt", "w").write("hello")'"""),
             bash("""python -c 'print(open("choice.py").read() if False else "")'""")),
        turn(bash("""python -c 'from pathlib import Path; print(Path("note.txt").read_text())'"""),
             bash("""python -c 'print(open("choice.py").read())'""")),
    ])
    assert first["note_write_calls"] == second["note_available_turns"] == 1
    assert second["note_read_turns"] == second["script_read_turns"] == 0
    assert third["note_read_turns"] == third["script_read_only_turns"] == 1
    assert not third["verified_script_read_turns"]


def test_recover_unresolved_script_only_from_matching_full_output():
    body = "import json\nprint(json.dumps({'action': 0}))\n"
    digest = hashlib.sha256(body.encode()).hexdigest()
    submit = bash("python choice.py", submission="accepted", stdout='{"action":0}')
    _, untrusted, recovered, reused = audit_turns([
        turn(bash("sed -i 's/1/0/' choice.py", changed={"choice.py": digest})),
        turn(bash("cat choice.py", stdout=body[:-1]), submit),
        turn(bash("cat choice.py", stdout=body), submit),
        turn(submit),
    ])
    assert untrusted["unresolved_actions"] == 1
    assert recovered["fixed_actions"] == reused["fixed_actions"] == 1
    assert recovered["submission_kind"] == "script" and not recovered["computed_actions"]


@pytest.mark.parametrize("source,expected", [
    ("from w.game import c; print(c['scores'])", "display"),
    ("from w import context as c; d=c.get('players'); print(json.dumps(d))", "display"),
    ("from w import context as c; print(sum(c['scores']))", "transform"),
    ("from w.game import moves as m; v=m[-1]; print(v['action']==1)", "comparison"),
    ("import w; print(max(w.context['chips']))", "transform"),
    ("import w.game; print(max(w.game.c['chips']))", "transform"),
    ("from w.game import c; c={'chips':[1]}; print(max(c['chips']))", None),
    ("import json; d=json.load(open('context.json')); print(sorted(d['scores']))", "transform"),
    ("from w.game import c; print(c); print(sum([1,2]))", "other"),
    ("from w.game import c; print('c')", None),
    ("from w.game import c; print(c if False else 0)", None),
    ("from w.game import c\ndef dormant(): return max(c['scores'])", None),
])
def test_visible_data_operations_require_a_link(source, expected):
    row, = audit_turns([turn(bash(f"python - <<'PY'\n{source}\nPY"))])
    assert row["visible_input_calls"] == int(expected is not None)
    for kind in ("transform", "comparison", "display", "other"):
        assert row[f"visible_{kind}_calls"] == int(kind == expected)


@pytest.mark.parametrize("code,output,origin", [
    ("a={'action': 'accept', 'reasoning': str(max(scores))}", {"action": "accept", "reasoning": "9"}, "fixed"),
    ("a={'action': 'withdraw', 'offer': max(opts)}", {"action": "withdraw", "offer": [1]}, "fixed"),
    ("x=max(scores); a={'action': 1}", {"action": 1}, "fixed"),
    ("a={'action': max(scores)}", {"action": 1}, "computed"),
    ("a={'action': get_action()}", {"action": 1}, "unresolved"),
    ("a={'action': 1}; a['action']=pick()", {"action": 1}, "unresolved"),
    ("a={'action': 0}", {"action": 1}, "unresolved"),
])
def test_origin_tracks_move_fields_not_code_elsewhere(code, output, origin):
    command = f"python - <<'PY'\nimport json\n{code}\nprint(json.dumps(a))\nPY"
    row, = audit_turns([turn(bash(command, submission="accepted", stdout=json.dumps(output)))])
    assert row["action_origin"] == origin and row[origin + "_actions"] == 1


def test_ranked_loop_script_submission():
    source = """import json
best=None
for alloc in candidates:
    score = f(alloc)
    if best is None or score > best:
        best=score
        chosen=(alloc,score)
offer, score=chosen
print(json.dumps({'action': 'propose', 'offer': list(offer), 'reasoning': str(score)}))
"""
    row, = audit_turns([turn(script_entry(
        source, run=True, submission="accepted", stdout='{"action":"propose","offer":[1],"reasoning":"20"}',
    ))])
    assert row["script_submissions"] == row["computed_actions"] == 1


@pytest.mark.parametrize("rule,origin", [
    ("return {'action': 1}", "fixed"),
    ("return {'action': 1 - c['last']}", "computed"),
    ("if c['round'] == 3:\n        return None\n    return {'action': c['round'] % 2}", "computed"),
    ("if c['last'] == 0:\n        return {'action': 1}\n    return None", "unresolved"),
])
def test_policy_attempts_and_actions_exclude_replay_from_voluntary_use(rule, origin):
    source = ("import json\nfrom w import context as c\n\ndef choose(c):\n    " + rule
              + "\n\nprint(json.dumps(choose(c), allow_nan=False))\n")
    accepted = {"submission": "accepted", "stdout": '{"action":1}'}
    install = script_entry(source, name="policy.py", run=True, policy_event="install", **accepted)
    replay = bash("python policy.py", policy_event="replay", **accepted)
    first, automatic, ask, error, abstain = audit_turns([
        turn(install, calls=[{"input_tokens": 10}], program_submitted=True),
        turn(replay, program_submitted=True),
        turn({**replay, "submission": "abstain", "stdout": "null"}, bash("cat context.json")),
        turn({**replay, "submission": "rejected", "exit_code": 1}, {**install, "submission": "rejected"}),
        turn({**install, "submission": "abstain", "stdout": "null"}),
    ])
    assert first["policy_install_attempts"] == first["policy_install_accepted"] == first["program_submissions"] == 1
    assert first["action_origin"] == automatic["policy_auto_action_origin"] == origin
    assert automatic["policy_auto_accepted"] == automatic["policy_replay_attempts"] == 1
    assert automatic["bash_calls"] == automatic["script_reuse_turns"] == automatic["program_submissions"] == 0
    assert automatic["model_calls"] == 0 and not automatic["action_origin"]
    assert ask["policy_abstentions"] == ask["policy_replay_abstentions"] == ask["bash_calls"] == 1
    assert ask["policy_auto_failures"] == ask["program_rejections"] == 0
    assert error["policy_auto_failures"] == error["policy_install_rejections"] == error["program_rejections"] == 1
    assert abstain["policy_install_abstentions"] == abstain["policy_abstentions"] == 1
    assert abstain["policy_install_rejections"] == abstain["policy_auto_failures"] == 0


def test_fragment_and_subprocess_do_not_inflate_legacy_reruns():
    _, partial, nested, inert = audit_turns([
        turn(script_entry("print(2)")),
        turn(bash("""python -c 'src=open("choice.py").read(); src=src[:3]; exec(src)'""")),
        turn(bash("""python -c 'import subprocess; subprocess.check_output(["python3","choice.py"])'""")),
        turn(bash("""python -c 'src=open("choice.py").read(); src=""; exec(src)'""")),
    ])
    assert partial["script_fragment_turns"] == nested["script_code_use_turns"] == 1
    assert not partial["script_read_only_turns"] and not nested["script_reuse_turns"]
    assert nested["extra_script_runs"] == "choice.py"
    assert not inert["script_code_use_turns"] and inert["script_read_only_turns"]


def test_script_open_paths_use_invocation_working_directory():
    _, row = audit_turns([
        turn(script_entry("print(open('context.json').read())", name="/tmp/inspect.py")),
        turn(bash("cd /tmp && python inspect.py"), bash("python /tmp/inspect.py")),
    ])
    assert row["visible_input_calls"] == row["visible_other_calls"] == 1


def test_dynamic_submission_must_not_run_source(tmp_path):
    sentinel = tmp_path / "guest-marker"
    source = f"""import json
from pathlib import Path
Path({str(sentinel)!r}).touch()
print(json.dumps(choice()))
"""
    row, = audit_turns([turn(script_entry(source, run=True, submission="accepted", stdout='{"action":1}'))])
    assert not sentinel.exists()
    assert row["unresolved_actions"] == 1 and row["script_submissions"] == 1


@pytest.mark.parametrize("source", [
    "from w.trials import c, moves, trials; print(c, moves)",
    "from w.trials import c as state; print(max(state['scores']))",
    "from w.trials import trials; print('trials[0]')",
    "from w.trials import trials\ndef skip(): return sum(len(r) for b, r in trials)",
    "from w.trials import trials; trials=[]; print(trials)",
    "from w.trials import trials\nif False: print(trials)",
])
def test_trial_module_import_does_not_imply_reference(source):
    row, = audit_turns([turn(bash("python - <<'PY'\n" + source + "\nPY"))])
    assert row["trials_import_calls"] == 1
    assert not row["trials_reference_calls"] and not row["trials_use_calls"]


@pytest.mark.parametrize("source,reads", [
    ("from w.trials import trials as t; print(t)", 0),
    ("import w.trials as t; print(len(t.trials))", 0),
    ("from w import trials as t; print(t.trials[-1])", 1),
    ("import w.trials; print(w.trials.trials[:3])", 1),
    ("from w.trials import *\nfor before, replies in trials: print(before, replies)", 1),
    ("from w.trials import trials; print(len(trials)>0); print(max([1,2]))", 0),
])
def test_trials_display_has_no_evidence_of_decision_calculation(source, reads):
    row, = audit_turns([turn(bash("python - <<'PY'\n" + source + "\nPY", round=2))])
    assert row["trials_import_calls"] == row["trials_reference_calls"] == row["trials_display_calls"] == 1
    assert row["trials_read_calls"] == reads
    assert not row["trials_use_calls"] and not row["trials_comparison_calls"]


@pytest.mark.parametrize("source,pair", [
    ("b, r = trials[-1]; print(b['action'] == r[0]['move'])", True),
    ("for b, r in trials:\n    if b['x'] < r[-1]['y']: print(b)", True),
    ("for i,(b,r) in enumerate(trials): print(r[0].get('p') != b.get('q'))", True),
    ("print(sum(1 for b,r in trials if r and b['x'] == r[0]['x']))", True),
    ("t=trials; a=t[-1]; print(a[0]['card']==a[1][-1]['card'])", True),
    ("print([r[0] for b,r in trials if b['x']==c['x']])", False),
    ("for b, r in trials: print(b['x']==2 and r[0]['x']==1)", False),
    ("def diff(x): return x[0][0]['x']<x[0][1][0]['x']\nprint(diff(trials))", True),
])
def test_trials_use_requires_record_dependency(source, pair):
    source = "from w.trials import c, moves, trials\n" + source
    row, = audit_turns([turn(bash("python - <<'PY'\n" + source + "\nPY", round=3))])
    assert row["trials_read_calls"] == row["trials_use_calls"] == row["trials_comparison_calls"] == 1
    assert row["trials_pair_comparison_calls"] == int(pair)
    assert not row["trials_display_calls"]


def test_trial_files_failed_calls_empty_first_turn_and_unrelated_comparisons():
    source = "from w.trials import trials; print(sum(len(r) for b,r in trials))"
    command = "python -c '" + source + "'"
    empty, second = audit_turns([
        turn(bash(command, round=1)),
        turn(bash("cat trials.json"), bash("echo trials.json"), bash(command, round=2),
             bash(command, exit_code=1), bash(command, timed_out=True),
             bash(command, submission="rejected"), bash(command, warning="discarded"),
             bash("python -c 'from w.trials import trials; x=trials[0]; print(1<2)'")),
    ])
    assert empty["trials_reference_calls"] == empty["trials_empty_calls"] == 1
    assert not empty["trials_use_calls"] and not empty["trials_comparison_calls"]
    assert second["trials_file_calls"] == 1 and second["trials_failed_calls"] == 4
    assert second["trials_read_calls"] == second["trials_import_calls"] == second["trials_reference_calls"] == 2
    assert second["trials_use_calls"] == 1 and second["trials_comparison_calls"] == 0


def test_policy_advice_preflight_rejections_and_trials_are_separate():
    source = """import json
from w.trials import c, moves, trials

def choose(c):
    n = sum(b['x'] == r[-1]['x'] for b, r in trials)
    return str(n)

print(json.dumps(choose(c), allow_nan=False))
"""
    advice = dict(submission="abstain", policy_advice=True, stdout='"evidence"')
    install = script_entry(source, name="policy.py", run=True, policy_event="install", round=1,
                           result_delivered=True, **advice)
    replay = bash("python policy.py", policy_event="replay", round=2, result_delivered=False, **advice)
    first, fallback, bad, manual, unknown = audit_turns([
        turn(install, policy_rejections=["requires_single_call", "invalid_source"]),
        turn(replay, bash("python -c 'from w.trials import c; print(c)'")),
        turn({**replay, "policy_advice": False, "exit_code": 1, "submission": "rejected"}),
        turn(bash("python policy.py"), policy_rejections=["workspace_rejected"]),
        turn({**replay, "changed": {"policy.py": "unverified"}}),
    ])
    assert first["policy_install_advice"] == first["policy_install_abstentions"] == first["policy_advice"] == 1
    assert first["policy_single_call_rejections"] == first["policy_invalid_source_rejections"] == 1
    assert first["policy_rejections"] == 2 and not first["policy_install_rejections"]
    assert first["trials_empty_calls"] == first["policy_advice_delivered"] == first["policy_install_advice_delivered"] == 1
    assert fallback["policy_replay_trials_pair_comparison_calls"] == fallback["policy_replay_trials_use_calls"] == 1
    assert fallback["policy_replay_advice"] == fallback["policy_replay_abstentions"] == 1
    assert not fallback["policy_advice_delivered"] and not fallback["trials_reference_calls"]
    assert fallback["trials_import_calls"] == fallback["bash_calls"] == 1
    assert bad["policy_replay_trials_failed_calls"] == bad["policy_auto_failures"] == 1
    assert not bad["policy_replay_trials_use_calls"] and not bad["trials_failed_calls"]
    assert manual["policy_workspace_rejections"] == manual["policy_rejections"] == manual["trials_use_calls"] == 1
    assert not manual["policy_replay_attempts"] and not manual["policy_auto_failures"]
    assert unknown["policy_replay_unresolved_script_calls"] == unknown["policy_replay_advice"] == 1
    assert not unknown["policy_replay_trials_reference_calls"]


def test_action_shaped_advice_stays_separate_from_accepted_policy():
    row, = audit_turns([turn(
        bash("python policy.py", policy_event="replay", submission="abstain",
             policy_advice=True, result_delivered=True, stdout=json.dumps('{"action":1}')),
        bash("python policy.py", policy_event="install", submission="accepted", stdout='{"action":0}'),
    )])
    assert row["policy_advice"] == row["policy_replay_advice_delivered"] == row["policy_replay_abstentions"] == 1
    assert row["program_submissions"] == row["policy_install_accepted"] == 1
    assert not row["policy_auto_accepted"] and not row["policy_auto_failures"]


def test_trial_aggregation_and_truth_checks_do_not_imply_pair_comparisons():
    row, = audit_turns([turn(
        bash("""python -c 'from w.trials import trials
for b,r in trials:
    if r[-1]["misfire"]: print(b)'"""),
        bash("""python -c 'from w.trials import trials
total = 0
for b,r in trials: total += b["score"]
print(total)'"""),
        bash("""python -c 'from w.trials import trials
print([b for b,r in trials if r])'"""),
    )])
    assert row["trials_use_calls"] == row["trials_read_calls"] == 3
    assert not row["trials_comparison_calls"] and not row["trials_display_calls"]
