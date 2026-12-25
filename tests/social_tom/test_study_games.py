"""Native task binding, public records, comparison statistics and isolated policies."""

from copy import deepcopy
import json

import pytest

from socialrsi.experiments.socialexec_study import decision, design, journal
from socialrsi.experiments.socialexec_study.common import STUDY
from socialrsi.experiments.socialexec_study.guest import PolicySandbox
from socialrsi.experiments.socialexec_study.statistics import clustered, summarize
from socialrsi.workspace.initial import FILES
from socialrsi.workspace.shell_backend import ShellExecResult, ShellFiles


@pytest.fixture(scope="module")
def pilot():
    if not (STUDY / "pilot.csv").is_file():
        pytest.skip("v1.1 manifests absent")
    return design.jobs("pilot")


def test_binding_pilot_screen_and_immutable_protocol(pilot, tmp_path):
    screen = design.jobs("screen")
    assert len(pilot) == 48 and sum(j.arm != "Program" for j in pilot) == 36
    assert len(screen) == 420 and len({j.data.pair_key for j in screen}) == 60
    old = journal.manifest("pilot", [], {"mode": "live", "images": {"a": "1"}}, pilot)
    new = journal.manifest("screen", [], old["protocol"], screen)
    journal.compatible(old, new, extend=True)
    assert len(new["jobs"].keys() - old["jobs"].keys()) == 372
    with pytest.raises(ValueError):
        journal.compatible(old, new)
    for changed in ("mode", "images", "tokens", "code_sha256", "budget_usd", "reviews", "model"):
        with pytest.raises(ValueError):
            journal.compatible(old, {**new, "protocol": {**old["protocol"], changed: "new"}}, extend=True)
    for changed in ("seat", "program_sha256", "program_file", "partner", "protocol", "opening"):
        other = deepcopy(new)
        other["jobs"]["D01/Program"][changed] = "other"
        with pytest.raises(ValueError):
            journal.compatible(old, other, extend=True)
    selected, initial = design.programs()
    assert selected["rhs"]["path"].endswith("/p03.json")
    assert all(j.data.split == "screen" and j.data.repeat == 0 for j in pilot)
    for j in pilot:
        t = j.data
        if j.arm == "Text":
            assert t.initial_workspace is None
        else:
            assert t.initial_workspace.sha256 == selected[t.benchmark]["sha256"]
            assert set(t.initial_workspace.checkout(t.benchmark)) == set(FILES)
    copy = initial["rhs"].checkout("rhs")
    copy["memory.json"] = b"LEAK"
    assert "memory.json" not in initial["rhs"].checkout("rhs")
    changed = tmp_path / "selected.json"
    for attr in ("file_sha256", "sha256"):
        tamper = deepcopy(selected)
        tamper["rhs"][attr] = "x" * 64
        changed.write_text(json.dumps(tamper), encoding="utf-8")
        with pytest.raises(ValueError):
            design.programs(changed)


def test_predecision_record_and_budget_parity(pilot):
    from types import SimpleNamespace

    class FakeSpace:
        tools = []

        def bash(self, cmd):
            self.tools.append(dict(command=cmd, receipt="private"))

    def decide(arm):
        t = next(j.data for j in pilot if j.arm == arm and j.spec["benchmark"] == "rhs")
        ws = FakeSpace()
        ws.tools = [dict(scheduled=True, command="python auto.py", receipt="auto")]
        visible = dict(role="seeker", round_no=2, history=[])
        rows = [
            dict(
                turn=1,
                move={"action": 0},
                actual=1,
                prediction={"probability": 0.25, "basis": "why"},
                plan={
                    "goal": "try",
                    "basis": "evidence",
                    "trigger": {"field": "round_no", "equals": 2},
                    "acceptable": [{"action": 0}],
                    "deadline": 1,
                },
            )
        ]
        prompts = []

        def ask(key, prompt, valid, **kwargs):
            prompts.append(prompt)
            if len(prompts) <= 2:
                assert valid({"bash": "ls"})
                return {"bash": "ls"}
            assert not valid({"bash": "ls"})
            answer = dict(move={"action": int(len(prompts) == 4)}, basis="choice")
            assert valid(answer)
            return answer

        game = SimpleNamespace(render_turn_prompt=lambda *_: ("Play.", []))
        draft, final, calls = decision.decide(
            t, game, None, visible, [], ws, {"move": {"action": 0}}, rows, ask
        )
        assert draft["move"] != final["move"] and calls == 4 and len(ws.tools) == 3
        assert sum(p.kind == "game_review" for p in prompts) == 1
        return prompts

    for plain, checked in zip(decide("SelfReview"), decide("BothChecks"), strict=True):
        assert plain.instruction == checked.instruction
        deltas = checked.facts.pop("checks")
        assert checked.messages() == plain.messages()
        assert deltas["prediction_errors"]["last_four"]["brier"] == 0.5625
        assert deltas["plan_progress"][0]["matched"] is True
        assert not any(
            name in str(plain.messages())
            for name in ("ToM2", "WSLS", "rhs_s03", "q_truth", "other_roles", "env_seed", "BothChecks")
        )


def test_observation_bound_feedback_and_hand_identity():
    assert decision.new_feedback("ct", [{"action": "accept"}]) is None
    assert decision.new_feedback("ct", [{"action": "propose"}, {"action": "withdraw"}]) == 0
    assert decision.new_feedback("ct", [{"action": "propose"}, {"action": "accept"}]) == 1
    assert decision.new_feedback("hanabi", [{"move": {}}]) is None
    assert decision.new_feedback("rhs", [{"opponent_choice": 1}]) == 1
    plan = dict(
        goal="play",
        basis="known",
        acceptable=[dict(action_type="PLAY", card_index=2)],
        deadline=1,
        trigger="safe",
    )
    p = decision.progress(plan, [dict(move=dict(action_type="DISCARD", card_index=0))], {}, 1)
    assert p["current_references"] == [dict(action_type="PLAY", card_index=1)]
    assert plan["acceptable"][0]["card_index"] == 2


def test_equal_opening_weight_missing_pairs_and_sensitivity():
    sample = [("a", 0), ("a", 4), ("b", -1)]
    stats = clustered(sample)
    assert stats["mean"] == 0.5 and stats["win_draw_loss"] == [1, 0, 1]
    assert stats["leave_one_out"] == {"a": -1, "b": 2}
    assert stats["bootstrap95"] == [-1, 2]
    assert clustered([("a", 1)])["bootstrap95"] is None
    jobs, results = [], {}
    for i, (unit, score) in enumerate(sample):
        for arm in design.PILOT:
            jobs.append(dict(benchmark="ct", condition=str(i), pair_key=f"k{i}", base_unit=unit, arm=arm))
            if arm != "Text" or i != 0:
                results[f"{i}/{arm}"] = dict(
                    score=score if arm == "BothChecks" else 0,
                    turns=[],
                    revisions=[],
                    policy_runs=[],
                    termination="native",
                )
    report = summarize(jobs, results)["ct"]
    assert report["paired"]["BothChecks-Program"]["mean"] == 0.5
    assert report["paired"]["BothChecks-Program"]["four_arm_common"]["mean"] == 1.5
    assert report["paired"]["BothChecks-Text"]["unpaired"] == ["k0"]
    assert report["arms"]["Text"]["coverage"]["n"] == 2


def test_policy_boundaries_and_shadow_does_not_write_back():
    calls = []

    class FakeBackend:
        def run(self, command, files, inputs, library):
            after = ShellFiles(files)
            text = ""
            if command.endswith("edit"):
                after["strategy.py"] = b"new"
            else:
                calls.append((files["strategy.py"], files.get("memory.json")))
                assert "scratch.py" not in files
                after["memory.json"] = files["strategy.py"]
                text = json.dumps(dict(move=dict(action=int(files["strategy.py"] == b"new"))))
            return ShellExecResult(command, text, "", 0, False, False, 0), after

    initial = ShellFiles({k: b"original" for k in FILES})
    for arm in ("ReadOnly", "Program", "SelfReview", "BothChecks"):
        files = ShellFiles(initial)
        files.update({"memory.json": b"old state", "scratch.py": b"shadow"})
        guest = PolicySandbox(FakeBackend(), initial, arm, lambda k, s, f: f())
        guest.turn = 1
        status, edited = guest.run("edit", files, {}, {})
        if arm in ("ReadOnly", "Program"):
            assert edited == files and status.exit_code == 1
            continue
        assert edited["strategy.py"] == b"new" and len(guest.revisions) == 1
        guest.turn = 2
        _, saved = guest.run("python auto.py", edited, {}, {})
        assert calls[-2:] == [(b"new", b"old state"), (b"original", b"old state")]
        assert saved["memory.json"] == b"new" and saved["scratch.py"] == b"shadow"
        assert guest.runs[-1]["changed_suggestion"] and edited["memory.json"] == b"old state"


def test_external_uses_matching_development_openings_without_route_metadata(pilot):
    from socialrsi.experiments.socialexec_study.external import NativePrompt, stable_messages

    jobs = design.jobs("external")
    assert len(jobs) == 52
    assert {j.arm for j in jobs} == set(design.ALIASES) - {"CodeActMemory"}
    for j in jobs:
        t = next(p for p in pilot if p.arm == "Text" and p.scenario == j.scenario)
        assert t.data.opening_sha256 == j.data.opening_sha256 and t.data.pair_key == j.data.pair_key
        assert j.arm in ("ToM-Guide", "HypotheticalMinds", "CodeAct", *design.SPECIAL[j.data.benchmark])
        assert not j.data.initial_workspace
    log = [{"role": "user", "content": 'Python result {"stdout":"1","python_exec_s":1.23} Continue.'}]
    p = NativePrompt("rules", stable_messages(log), "SECRET", None)
    assert "SECRET" not in json.dumps(p.messages()) and "python_exec_s" not in json.dumps(p.messages())
    assert "python_exec_s" in log[0]["content"]


def test_technical_failure_is_not_a_loss_and_keeps_coverage_denominator():
    jobs = [dict(benchmark="ct", base_unit="one", pair_key="key", condition="X", arm=a) for a in design.PILOT]
    results = {
        "X/Text": {"score": None, "failure": "invalid_decision"},
        "X/BothChecks": dict(score=3, turns=[], policy_runs=[], revisions=[], termination="end"),
    }
    table = summarize(jobs, results)["ct"]
    assert table["arms"]["Text"]["technical_failure"]["value"] == 1
    assert table["arms"]["Text"]["mean"] is None and table["arms"]["Text"]["coverage"]["d"] == 1
    assert table["arms"]["SelfReview"]["unfinished"] == ["X/SelfReview"]
    assert table["paired"]["BothChecks-Text"]["conditions"] == 0
    assert table["paired"]["BothChecks-Text"]["win_draw_loss"] == [0, 0, 0]


def test_review_forks_use_frozen_program_and_count_unchanged_as_zero(pilot, monkeypatch):
    from socialrsi.experiments.socialexec_study import replay

    j = next(j for j in pilot if j.scenario == "D01" and j.arm == "SelfReview")
    a, b = dict(action="withdraw"), dict(action="propose", offer=[1, 0, 1, 2, 3])
    rows = [
        dict(turn=1, draft=dict(move=a), move=b, final=dict(move=b)),
        dict(turn=2, draft=dict(move=a), move=a, final=dict(move=a)),
    ]
    original = deepcopy(rows)
    seen = []

    def branch(t, h, i, m, image, cache):
        assert t.arm == "Program" and t.initial_workspace.sha256 == j.data.initial_workspace.sha256
        seen.append((i, m))
        return {"score": -2 if m == b else 3}

    monkeypatch.setattr(replay, "continuation", branch)
    data = replay.compare(
        j,
        dict(opening=j.data.opening_sha256, turns=rows),
        j.data.initial_workspace,
        "test",
        lambda key, stamp, compute: compute(),
    )
    assert rows == original and seen == [(0, a), (0, b)]
    stats = replay.describe(data)
    assert stats["changes"]["value"] == 0.5 and stats["mean_all_opportunities"] == -2.5
    assert stats["mean_if_changed"] == -5 and stats["worsened"] == 1
    assert replay.describe([data[1]])["mean_if_changed"] is None


def test_join_separate_external_budget_and_reject_mismatched_pair_or_mode(pilot, tmp_path):
    from socialrsi.experiments.socialexec_study import report

    jobs = design.jobs("external", ["D01"])
    settings = {"mode": "scripted", "budget_usd": "3"}
    a, b = tmp_path / "pilot", tmp_path / "controls"
    with journal.Journal(a, create=True) as db:
        db.bind(journal.manifest("pilot", [], settings, pilot))
        for j in pilot:
            if j.spec["benchmark"] == "ct":
                db.finish(
                    j.record_key, dict(score=1, turns=[], policy_runs=[], revisions=[], termination="end")
                )
    with journal.Journal(b, create=True) as db:
        spec = journal.manifest("external", ["D01"], settings, jobs)
        db.bind(spec)
        for j in jobs:
            db.finish(j.record_key, dict(score=0, turns=[], policy_runs=[], revisions=[], termination="end"))
    output = report.compare_external(a, b)
    assert output["paired"]["ct"]["BothChecks-KR"] == 1 and output["paired"]["ct"]["BothChecks-Text"] == 4
    r = json.loads((a / "compare_controls.json").read_text(encoding="utf-8"))
    assert set(r["batches"]) == {"pilot", "controls"}
    p = r["tables"]["ct"]["paired"]
    assert p["BothChecks-KR"]["mean"] == 1 and p["BothChecks-KR"]["bootstrap95"] is None
    assert p["BothChecks-Program"]["all_arm_common"]["conditions"] == 1
    for field in ("mode", "opening"):
        changed = deepcopy(spec)
        if field == "mode":
            changed["protocol"]["mode"] = "live"
        else:
            changed["jobs"]["D01/KR"]["opening"] = "other"
        with journal.Journal(b) as db:
            db.set("manifest", changed)
        with pytest.raises(ValueError):
            report.compare_external(a, b)
