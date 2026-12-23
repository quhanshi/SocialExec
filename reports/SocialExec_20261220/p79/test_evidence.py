"""Replay-free checks of treatment provenance and the reporting logic."""
from collections import Counter
from copy import deepcopy
from types import SimpleNamespace

import pytest

from reports.SocialExec_20261220.p79 import author, confidence, evidence, hybrid, late, panels, report
from socialrsi.agents.socialexec_compare import attach_comparison
from socialrsi.agents.social_tom.deliberation import reciprocity


@pytest.mark.parametrize("game", panels.GAMES)
def test_normal_workspace_loader_and_text_isolation(game):
    original=panels.HERE.parent/"p66"/"snapshots"/(panels.NATIVE[game]+".json")
    paths=[original]+list((panels.HERE/game/"programs").glob("v*.json"))
    for path in paths:
        if path.stem.endswith("_origin"):
            continue
        v="v0" if path==original else path.stem
        expected=panels.template(game,v)
        plan=panels.original.MODULES[game].plan(SimpleNamespace(
            arms=["SocialExec","A"],initial_workspace=path,split="smoke",limit=1))
        assert {episode.arm for episode in plan}=={"socialexec","text_base"}
        for episode in plan:
            wanted=expected if episode.arm=="socialexec" else None
            assert episode.initial_workspace==wanted
            assert "strategy.py" not in str(episode.manifest_entry())
            if wanted is None:
                assert not episode.manifest_entry().get("initial_workspace_sha256")
            else:
                assert episode.manifest_entry()["initial_workspace_sha256"]==wanted.sha256


def test_third_round_does_not_select_a_policy():
    rows=[dict(stage="A",version="v0",fresh=False,positive=True),
          dict(stage="B",version="v0",fresh=True,positive=True),
          dict(stage="C",version="v0",fresh=True,positive=False)]
    original=evidence.chosen("ct",rows)
    rows[-1]["positive"]=True
    assert original==evidence.chosen("ct",rows)
    assert original["qualified_on"]==["A","B"]
    rows[1]["positive"]=False
    with pytest.raises(ValueError):
        evidence.chosen("ct",rows)


def test_held_out_ids_are_excluded_once_per_group():
    for game in panels.GAMES:
        status=report.holdout(game)
        left=status["remaining_count"]
        previously=panels.read(panels.original.HERE/"holdout.json")[game]
        seen={item for batch in status["entered"].values() for item in batch}
        assert len(seen)==sum(len(batch) for batch in status["entered"].values())
        assert left==previously["remaining_count"]-len(seen)>0
        assert seen.issubset(status["exclude_from_formal_evaluation"])


def test_forecasts_and_calibration_are_separate_from_model_generation():
    root=panels.HERE/"rhs"
    base=panels.template("rhs","v0")
    code=(root/"author/v3/compare.txt").read_bytes().decode()
    assert attach_comparison(base,code)==panels.template("rhs","v3")
    for v,mode in confidence.SETTINGS.items():
        assert attach_comparison(base,confidence.extend(code,mode))==panels.template("rhs",v)
    assert attach_comparison(base,late.late(code))==panels.template("rhs","v7")
    for source in (root/"author").glob("*/input.json"):
        v=source.parent.name
        record=panels.read(source)
        prompt=author.prompt("rhs",v)
        assert record["stamp"]==panels.canonical(
            [record["model"],"low",32768,author.SYSTEM,prompt])
        assert record["parent"]==base.sha256


def test_hybrid_decisions_match_their_declared_source():
    base=panels.template("rhs","v0")
    for v,active in hybrid.SETTINGS.items():
        root=panels.HERE/"rhs"
        if not (root/"programs"/(v+".json")).exists():
            continue
        src=hybrid.comparison(active)
        assert attach_comparison(base,src)==panels.template("rhs",v)
        for path in (root/v).glob("*/trajectories.json"):
            for ep in panels.read(path):
                role=ep["pair"].split("::")[3]
                hist=[]
                counts=Counter()
                for r,info in zip(ep["reports"],ep["info"],strict=True):
                    ev=r["evidence"]
                    nominal=ev["prior"]["action"]
                    primary=ev["original"]
                    branch=ev["comparison"]["mechanism"]
                    if primary["c"]==1 and primary["q"] in (0,1):
                        assert branch=="original_confident"
                        expected=nominal
                    elif len(hist)<2:
                        if active:
                            assert branch=="elicit"
                            expected=0 if not hist else 1-hist[-1]["my_choice"]
                        else:
                            assert branch=="original_opening"
                            expected=nominal
                    elif active and reciprocity.probe(hist) is not None:
                        assert branch=="provisional"
                        expected=reciprocity.probe(hist)^int(role=="hider")
                    else:
                        assert branch=="response_pressure"
                        expected=reciprocity.pressure(hist,role)[0]
                    counts[branch]+=1
                    assert r["move"]["action"]==expected
                    assert ev["prefer_alternative"]==(expected!=nominal)
                    same=(role=="seeker")==(info["payoff"]==1)
                    hist.append(dict(my_choice=expected,opponent_choice=expected if same else 1-expected,
                                     my_payoff=info["payoff"]))
                assert sum(counts.values())==50


def test_pairs_use_native_payoffs_and_never_credit_a_tie():
    path=panels.HERE/"rhs/v3/A"
    answer=report.check_batch(path/"result.json")
    assert not answer["positive"] and answer["delta"]==0
    ep=deepcopy(panels.read(path/"trajectories.json")[0])
    task=panels.groups("rhs")["A"][0]
    report.check_episode(ep,task,"program")
    ep["info"][0]["payoff"]*=-1
    with pytest.raises(AssertionError):
        report.check_episode(ep,task,"program")
