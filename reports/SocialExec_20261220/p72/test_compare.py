"""No gateway or generated-code execution. Validate contracts and independent selection rules."""
from copy import deepcopy

import pytest

from socialrsi.agents.socialexec_compare import attach_comparison
from socialrsi.agents.socialexec_compare.agent import call_examples, delivery
from reports.SocialExec_20261220.p66.core import work
from reports.SocialExec_20261220.p72 import author as a, evaluate as ev
from reports.SocialExec_20261220.p73.run import coverage


def test_composition_is_data_and_does_not_mutate_parent():
    parent = work("rhs-r4")
    before = parent.export()
    source = "def compare(c, moves, base, evidence):\n    raise RuntimeError('guest only')\n"
    out = attach_comparison(parent, source)
    assert parent.export() == before and parent.sha256 != out.sha256
    assert source in out.export()["files"]["strategy.py"]
    assert all(out.export()["files"][k] == v for k,v in before["files"].items() if k != "strategy.py")


@pytest.mark.parametrize("source", [
    "True", "def compare(): pass", "def compare(c,moves,base,evidence=True): pass",
    "def compare(c,moves,base,evidence,*args): pass", "def compare(c,moves,other,evidence): pass",
    "@x\ndef compare(c,moves,base,evidence): pass", "raise RuntimeError()\ndef compare(c,moves,base,evidence): pass"
])
def test_unexpected_interface_is_rejected(source):
    with pytest.raises(ValueError):
        attach_comparison(work("rhs-r4"),source)


def report():
    return {"move":{"action":1}, "evidence":{"prior":{"action":0},"alternative":{"action":1},
            "prefer_alternative":True,"comparison":{"delta":2},"original":{"p":0.42}}}


def test_receipt_withholding_changes_only_the_comparison():
    original = report()
    before = deepcopy(original)
    hidden = delivery("rhs",{},original,False)
    shown = delivery("rhs",{},original,True)
    assert hidden == {k:shown[k] for k in ("move","evidence")} == {"move":{"action":0},"evidence":{"p":0.42}}
    assert shown["alternative"] == {"action":1} and shown["prefer_alternative"]
    assert shown["comparison"] == {"delta":2} and before == original


@pytest.mark.parametrize("key,bad", [("alternative",{"action":True}),("alternative",{"action":0}),
                                     ("prior",{"action":2}),("alternative",None),("comparison",[]),
                                     ("original",None),("prefer_alternative",False),("prefer_alternative",1)])
def test_invalid_or_inconsistent_comparisons_rejected_in_both_arms(key,bad):
    r = report()
    r["evidence"][key] = bad
    for show in (True, False):
        with pytest.raises(ValueError):
            delivery("rhs",{},r,show)


def test_call_examples_match_installed_helpers():
    tips = {g:call_examples(work(n).export()["files"]["signals.py"]) for g,n in a.BASE.items()}
    assert not tips["ct"]
    assert "lambda x" in tips["rhs"] and "p0, details" in tips["rhs"]
    assert "tuple keys" in tips["hanabi"] and "lambda x" in tips["hanabi"]


def test_coverage_is_score_blind_and_selection_checks_both_batches():
    rows = [dict(name="rhs-"+letter, batch=batch, available=available, steps=20, invalid=0, vs_base=delta)
            for letter,available,deltas in (("a",20,[50,-1]),("b",11,[1,1]))
            for batch,delta in zip(("original","added"),deltas)]
    assert ev.choose("rhs",rows) == "rhs-b"
    assert coverage("rhs",rows) == "rhs-a"
    for r in rows:
        r["vs_base"] = -999
    assert ev.choose("rhs",rows) == "rhs-r4"
    assert coverage("rhs",rows) == "rhs-a"
    rows[0]["invalid"] = 1
    assert coverage("rhs",rows) == "rhs-b"


def test_author_sees_no_case_data():
    for label in a.DIRECTIONS:
        msg, = a.inputs(label)
        assert msg["role"] == "user"
        assert "strategy.py" in msg["content"] and "::" not in msg["content"]
        assert not any(s in msg["content"] for s in ("P69","P71","P72","R18","holdout"))


def test_splits_and_control_alignment():
    dev, pilot = ev.dev(), ev.pilot()
    assert (len(dev),len(pilot)) == (40,15)
    assert not {x["pair"] for x in dev}.intersection(x["pair"] for x in pilot)
    assert all(r["prior"] and r["base"] is not None and r["text"] is not None for r in dev+pilot)
