import pytest

from reports.SocialExec_20261220.p34.maintenance.binding import Ledger
from reports.SocialExec_20261220.p34.maintenance.replay import best_fit, replay


def test_bind_named_primary_without_inference_or_overwrite():
    log = Ledger()
    values = {"a":1,"b":1}
    rec = log.commit(1, "v1", values, use="b", expected=1)
    values["b"] = 0
    assert rec.name=="b" and rec.value==rec.candidates["b"]==1
    with pytest.raises(ValueError, match="overwritten"):
        log.commit(1, "v1", values, use="a")
    log.reveal(1, 0)
    assert log.review(2,"v1",values)["primary_name"]=="b"
    with pytest.raises(ValueError, match="overwritten"):
        log.commit(1, "v1", values, use="a")


def test_mismatch_cannot_be_silently_registered():
    log = Ledger()
    with pytest.raises(ValueError,match="missing"):
        log.commit(1,"v1",{"a":0},use="b")
    with pytest.raises(ValueError,match="conflicts"):
        log.commit(1,"v1",{"a":0},use="a",expected=1)
    with pytest.raises(ValueError,match="example"):
        log.commit(1,"v1",{"a":1,"b":1},use="a",expected=1,probes=[({"a":0,"b":1},1)])
    assert log.commit(1,"v1",{"a":1,"b":1},use="b",probes=[({"a":0,"b":1},1)]).value==1


def test_observe_before_review_and_exclude_missing_or_other_version():
    log = Ledger()
    log.commit(1,"v1",{"a":0,"b":1},use="a")
    with pytest.raises(ValueError):
        log.review(2,"v1",{"a":0})
    with pytest.raises(ValueError):
        log.reveal(2,0)
    log.reveal(1,0)
    assert log.review(2,"v1",{"a":1}) is None
    log.commit(2,"v1",{"a":0,"b":None},use="a")
    log.reveal(2,1)
    log.commit(3,"v1",{"a":0,"b":1},use="a")
    log.reveal(3,1)
    assert log.review(4,"v2",{"b":0}) is None
    assert log.review(4,"v1",{"b":0})["candidates"]["b"]==dict(n=2,saved=1,harmed=1,value=0)
    assert log.review(5,"v1",{"b":0}) is None


def test_skip_ambiguous_fit_and_replay_frozen_cases():
    assert best_fit({"a":(1,2,4),"b":(0,1,2)}) is None
    rows, reviews, errors = replay()
    assert len(reviews)==5 and all(r["primary_name"] is None for r in reviews)
    assert errors=={"no_registration":1,"matches_wrong_primary":6}
    assert sum(r["matching_names"]>1 for r in rows)==15
    assert [sum(r[k] for r in rows if r["after_miss"]) for k in ("main_hit","action_hit","fit_hit")]==[3,3,2]
    assert [sum(r[k] for r in rows) for k in ("main_hit","action_hit","fit_hit")]==[12,15,15]
