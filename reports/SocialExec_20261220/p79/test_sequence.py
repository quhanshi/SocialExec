"""Fast protocol checks. No model, Docker or live opening required."""
from collections import Counter

import pytest

from reports.SocialExec_20261220.p79 import panels, trial


@pytest.mark.parametrize("game",panels.GAMES)
def test_distinct_equal_panels(game):
    existing = panels.read(panels.HERE/"design.json")["schedule"][game]
    grouped = panels.groups(game)
    seen_ids, seen_seeds, seen_hashes = set(),set(),set()
    expected = Counter((t.evaluated_seat,t.other_roles) for t in grouped["A"])
    assert {"A","B","C","B2"} <= grouped.keys()
    for slot,group in grouped.items():
        assert [t.manifest_entry() for t in group]==existing[slot]
        assert len(group)==panels.SIZE[game]
        assert expected == Counter((t.evaluated_seat,t.other_roles) for t in group)
        assert seen_ids.isdisjoint(t.item_id for t in group)
        assert seen_seeds.isdisjoint(t.env_seed for t in group)
        assert seen_hashes.isdisjoint(t.opening_sha256 for t in group)
        seen_ids.update(t.item_id for t in group)
        seen_seeds.update(t.env_seed for t in group)
        seen_hashes.update(t.opening_sha256 for t in group)


def test_require_strict_improvement_and_complete_pairs():
    a=dict(pair="a",valid=True,delta=1)
    b=dict(pair="b",valid=True,delta=-1)
    assert not panels.positive([a,b],"rhs")
    assert not panels.positive([a],"rhs")
    assert not panels.positive([a,a],"rhs")
    assert not panels.positive([a,dict(b,valid=False,delta=10)],"rhs")
    assert panels.positive([a,dict(b,delta=0)],"rhs")


def install_result(home,v,stage,win=True,fresh=True):
    directory=home/"rhs"/v/stage
    rows=[dict(pair="a",delta=1 if win else -1,valid=True),dict(pair="b",delta=0,valid=True)]
    panels.frozen(directory/"pairs.json",rows)
    panels.frozen(directory/"result.json",dict(game="rhs",version=v,stage=stage,
        program="sha"+v,rows=panels.canonical(rows),positive=win,fresh=fresh))
    if fresh and stage!="A":
        panels.frozen(home/"rhs"/"text"/stage/"entered.json",dict(version=v,program="sha"+v))


def test_reused_second_group_cannot_trigger_reference(tmp_path,monkeypatch):
    monkeypatch.setattr(trial,"HERE",tmp_path)
    def go(v,s):
        trial.authorize("rhs",v,s,"sha"+v)
    with pytest.raises(RuntimeError):
        go("v0","B")
    install_result(tmp_path,"v0","A",fresh=False)
    go("v0","B")
    install_result(tmp_path,"v0","B",win=False)
    for stage in ("B2","C"):
        with pytest.raises(RuntimeError):
            go("v0",stage)
    install_result(tmp_path,"v1","A",fresh=False)
    go("v1","B")
    install_result(tmp_path,"v1","B",fresh=False)
    with pytest.raises(RuntimeError):
        go("v1","C")
    go("v1","B2")
    install_result(tmp_path,"v1","B2")
    go("v1","C")
    for v,stage in (("v2","A"),("v1","B3"),("v0","C")):
        with pytest.raises(RuntimeError):
            go(v,stage)
    panels.frozen(tmp_path/"rhs"/"stopped.json",dict(version="v1"))
    for stage in ("A","B","C"):
        with pytest.raises(RuntimeError):
            go("v1",stage)


def test_changed_version_is_rejected_even_on_positive_a(tmp_path,monkeypatch):
    monkeypatch.setattr(trial,"HERE",tmp_path)
    install_result(tmp_path,"v0","A",fresh=False)
    with pytest.raises(AssertionError):
        trial.authorize("rhs","v0","B","other")
