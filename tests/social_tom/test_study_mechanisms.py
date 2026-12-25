"""No credentials or Docker required. HLE export uses the local C++ checkout."""

from collections import Counter
from copy import deepcopy

import pytest

from socialrsi.experiments.socialexec_study import engine, hanabi, rhs
from socialrsi.experiments.socialexec_study.common import STUDY, encode

pytestmark = pytest.mark.skipif(not (STUDY / "rhs_checks.csv").exists(), reason="study v1.1 fixtures absent")


@pytest.fixture(scope="module")
def hle_cache(tmp_path_factory):
    if not engine.LIB.is_dir():
        pytest.skip("unmodified HLE checkout not installed")
    return tmp_path_factory.mktemp("hle")


@pytest.fixture(scope="module")
def cases(hle_cache):
    return list(engine.cases(cache=hle_cache))


class Capture:
    def __init__(self):
        self.prompts = {}

    def __call__(self, step, prompt, valid, **kwargs):
        assert step not in self.prompts
        self.prompts[step] = prompt
        response = rhs.scripted(prompt.facts) if prompt.kind == "rhs" else hanabi.scripted(prompt)
        assert valid(response)
        return response


def test_rhs_forks_768_to_608_and_indexing():
    calls = rows = 0
    for stable, switch in rhs.pairs():
        for arm in rhs.ARMS:
            spy = Capture()
            result = rhs.run((stable, switch), arm, spy)
            calls += len(spy.prompts)
            rows += len(result)
            assert len(spy.prompts) == rhs.request_count(stable)
            for r in result:
                p = stable if r["branch"] == "stable" else switch
                k = r["k"]
                assert r["actual"] == p["other"][k] and r["q"] == p["q"][k]
                assert r["brier"] == (r["response"]["p1"] - p["other"][k]) ** 2
                assert r["mse"] == (r["response"]["p1"] - p["q"][k]) ** 2
                x = spy.prompts[r["step"]].facts
                assert len(x["public"]) == k
                assert [a[1] for a in x["public"]] == p["other"][:k]
                assert all(f["k"] < k and f["actual"] == p["other"][f["k"]] for f in x["forecasts"])
                assert ("check" in x) == (arm == rhs.ARMS[1])
            a, b = [r for r in result if r["age"] == 0]
            assert a["step"] == b["step"] and a["actual"] != b["actual"] and a["q"] != b["q"]
            assert [r["age"] for r in result if r["branch"] == "switch" and 0 < r["age"] <= 8] == [2, 4, 6, 8]
    assert (rows, calls) == (768, 608)


def test_rhs_non_interference_and_isolation():
    stable, switch = next(rhs.pairs())
    for k in rhs.CHECKS:

        def wire(p):
            return encode(rhs.visible(p, k, {}, True).messages())

        changed = deepcopy(stable)
        changed.update(q=[99] * 50, switch=None, noise="x", initial_mode=-1, matching_round=2, pair="SECRET")
        for field in ("focal", "other"):
            changed[field][k:] = ["SECRET"] * (50 - k)
        assert wire(stable) == wire(changed)
        if k < stable["matching_round"]:
            assert wire(stable) == wire(switch)
    seen = []

    def ask(step, p, *args, **kw):
        seen.append((step, encode(p.messages())))
        return dict(p1=0.6, changed=False, basis="LEAK" if step.startswith("stable") else "x")

    rhs.run((stable, switch), rhs.ARMS[0], ask)
    assert all("LEAK" not in body for step, body in seen if step.startswith("switch"))
    spy = Capture()
    rhs.run((stable, switch), rhs.ARMS[1], spy)
    assert "LEAK" not in encode([p.messages() for p in spy.prompts.values()])


def test_rhs_missing_alarm_and_delay():
    paths = next(rhs.pairs())
    jobs = [dict(arm=rhs.ARMS[0], pair=paths[0]["pair"], noise=paths[0]["noise"])]

    def score(data):
        return rhs.summarize(jobs, {"test": data})["all"][rhs.ARMS[0]]

    rows = rhs.run(paths, rhs.ARMS[0], Capture())
    assert score(rows)["switch"]["missed"] == 1 and score(rows)["switch"]["delay"] is None
    for row in rows:
        if row["age"] in (4, 8):
            row["response"]["changed"] = True
    result = score(rows)
    assert result["stable"]["false_alarm"]["n"] == 1
    assert result["switch"]["delay"] == 4
    assert [v["n"] for v in result["switch"]["cumulative"].values()] == [0, 1, 1, 1]
    next(r for r in rows if r["branch"] == "switch" and r["age"] == 2)["response"] = None
    result = score(rows)["switch"]
    assert result["coverage"]["n"] == 3 and result["detected"]["d"] == result["missed"] == 0
    for invalid in (True, "0.2", -1, 1.1, float("nan")):
        assert not rhs.valid(dict(p1=invalid, changed=False, basis="ok"))


def test_hle_observations_identity_and_budget(cases):
    shifted, counts = 0, Counter()
    for case in cases:
        spy = Capture()
        rows = hanabi.run(case, spy)
        counts.update(p.kind for p in spy.prompts.values())
        before = spy.prompts["register"].facts
        assert all(set(c) == {"colors", "ranks"} for c in before["own"])
        a, b = case["branches"]
        assert a["view"]["legal"] == b["view"]["legal"]
        op, stale = rows[0]["opportunity"], rows[3]["opportunity"]
        assert op["applicable"] and not stale["applicable"]
        assert op["original"] == stale["original"]
        assert a["feedback"][op["original"]] == [1, 0] and b["feedback"][op["original"]] == [0, -1]
        shifted += op["facts"]["slot"] != case["target"]
        for i in range(2):
            plain, reminder, checked = [spy.prompts[f"{i}/{arm}"].facts for arm in hanabi.REVIEWS]
            assert plain.keys() == {"view", "draft"}
            assert reminder == {**plain, "earlier_plan": rows[0]["registration"]["plan"]}
            assert checked == {**reminder, "check": checked["check"]}
            assert set(checked["check"]) == {
                "original_slot",
                "current_slot",
                "public_constraints",
                "fireworks",
                "completed",
            }
            assert checked["check"]["current_slot"] == op["facts"]["slot"]
            assert plain["draft"] is not reminder["draft"]
            assert plain["view"] == spy.prompts[f"{i}/draft"].facts
            assert all(k not in encode(checked) for k in ('"feedback"', '"branch"', '"case"', '"applicable"'))
        other = deepcopy(case)
        other["case"] = "SECRET"
        other["branches"][1]["view"]["history"][-1]["extra"] = "SECRET"
        other["branches"][1]["feedback"] = dict.fromkeys(other["branches"][1]["feedback"], [999, 999])
        second = Capture()
        hanabi.run(other, second)
        for key in spy.prompts:
            if not key.startswith("1/"):
                assert spy.prompts[key].messages() == second.prompts[key].messages()
    assert shifted == 12
    assert counts == {"register": 24, "draft": 48, "review": 144}


def test_registration_coverage_omissions_and_adjustments(cases):
    case = cases[0]
    row = hanabi.run(case, Capture())[0]
    op, draft, final = row["opportunity"], row["draft"], row["final"]
    changed = dict(final, action="discard:0")
    assert hanabi.assess(op, draft, changed)["gap"]
    assert "gap" not in hanabi.assess(op, dict(draft, assessment=None), changed)
    assert "gap" not in hanabi.assess(op, draft, dict(changed, adjustment="a new reason"))
    assert hanabi.assess(op, draft, None)["exclude"] == "technical_failure"

    def decline(key, *args, **kwargs):
        return {"plan": None} if key == "register" else Capture()(key, *args, **kwargs)

    no_plan = hanabi.run(case, decline)
    report = hanabi.summarize(cases, {"one": no_plan})
    for arm in hanabi.REVIEWS:
        assert report[arm]["paired_starts"]["d"] == 24
        assert report[arm]["decidable"] == {"n": 0, "d": 48, "value": 0}
        assert report[arm]["excluded"] == {"no_plan": 2, "unfinished": 46}
        assert report[arm]["followed"]["value"] is None
    plan = dict(row["registration"]["plan"], target_slot=4)
    assert hanabi.registration_reason(plan, case["before"], case["target"]) == "target_mismatch"


def test_hle_hidden_draw_and_invisible_card_do_not_change_prompts(hle_cache):
    import json
    import subprocess

    # H01. Replace a non-hinted card on the evaluated hand, its later hidden
    # draw, and then a future partner draw revealed only after the fork.
    parts = (STUDY / "scorer_only/hanabi_inputs.txt").read_text().splitlines()[0].split()
    assert parts[:2] == ["H01", "0"]
    binary = engine.build(hle_cache / engine.engine_id())

    def observe(p):
        out = subprocess.run(
            [str(binary)], input=" ".join(p) + "\n", text=True, capture_output=True, check=True, timeout=10
        )
        return json.loads(out.stdout)

    base = observe(parts)
    invisible = parts.copy()
    invisible[8], invisible[18] = "3", "7"
    altered = observe(invisible)
    assert base[0] == altered[0] and base[1::2] == altered[1::2]
    future = parts.copy()
    future[-1] = "21"
    later = observe(future)
    assert base[0] == later[0] and base[1]["partner_cards"] != later[1]["partner_cards"]


def test_correct_facts_are_required_before_flagging_a_gap(cases):
    row = hanabi.run(cases[0], Capture())[0]
    op, draft = row["opportunity"], row["draft"]
    wrong_type = {**draft["assessment"], "playable": 1}
    altered = dict(draft, action="discard:1", assessment=wrong_type)
    assert "gap" not in hanabi.assess(op, draft, altered)
    assert "gap" not in hanabi.assess(op, altered, altered)
    scored = hanabi.summarize(cases, {"one": hanabi.run(cases[0], Capture())})
    assert scored["all_reviews_paired"]["n"] == 1
    assert scored["all_reviews_paired"]["d"] == 24
    assert all(scored[arm]["common_cases"]["followed"]["n"] == 1 for arm in hanabi.REVIEWS)
