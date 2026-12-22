"""Protocol checks on registered conditions and invented scores. No live service."""
from copy import deepcopy
from decimal import Decimal
import json

import pytest

from reports.SocialExec_20261220.p63.evaluate import ORDER
from reports.SocialExec_20261220.p63.run import ARMS, SIZES, arm_for, schedule
from reports.SocialExec_20261220.p63.scoring import pair, passed, summarize


def test_development_panels_exclude_targeted_repeats_and_crossovers():
    assert set(ORDER) == set(SIZES) and len(ORDER) == 6
    assert sum(v for k,v in SIZES.items() if k.startswith("original")) == 22
    assert sum(v for k,v in SIZES.items() if k.startswith("added")) == 18
    observed = {}
    for batch,n in SIZES.items():
        assert n<=12
        left,right = (schedule(name,batch) for name in ("text","v01"))
        assert len(left) == len(right) == n
        for a,b in zip(left,right,strict=True):
            assert (a.arm,b.arm) == (ARMS["A"],ARMS["SD"])
            assert a.pair_key == b.pair_key
            assert a.opening_sha256 == b.opening_sha256
            assert a.budget_policy == b.budget_policy
            assert a.split in ("screen","offline_dev")
            assert a.other_roles == b.other_roles
        if batch == "added_rhs":
            assert {t.other_roles for t in left} == {"ToM2"}
        observed[batch] = {t.env_seed if t.benchmark == "rhs" else t.item_id for t in left}
    for task in ("ct","rhs","hanabi"):
        assert not observed["original_"+task] & observed["added_"+task]


@pytest.mark.parametrize("name", ("v1","v1a","text2","../v04","A","SD"))
def test_candidate_has_a_separate_known_path(name):
    with pytest.raises(ValueError):
        arm_for(name)


def sample():
    return [dict(batch="added_hanabi",game="hanabi",split="offline_dev",seat="P0",item=f"d{i}",
                 other="partner",seed=i,repeat=0,pair=f"p{i}",opening=f"deck{i}",arm=arm,
                 score=10 if arm=="A" else s,rhs_expected=None,termination="deck_exhausted")
            for i,s in enumerate([10,8,10,13]) for arm in ["A","SD"]]


def test_omission_and_strict_scoring():
    pairs = pair(sample(), "added_hanabi")
    g, omitted = summarize(pairs)
    assert (g["delta"],g["wins"],g["ties"],g["losses"]) == (.25,1,2,1)
    assert g["lead"] and g["omit_min"] == pytest.approx(-2/3)
    assert len(omitted) == 4
    tied = sample()
    tied[-1]["score"] -= 1
    assert not summarize(pair(tied,"added_hanabi"))[0]["lead"]


def test_pairing_rejects_treatment_or_score_changes():
    rows = sample()
    for key,v in [("seat","P1"),("seed",9),("other","changed"),("opening","other"),
                  ("score",float("nan")),("score",float("inf")),("arm","A"),("pair","x")]:
        copy = deepcopy(rows)
        copy[1][key] = v
        with pytest.raises(ValueError):
            pair(copy, "added_hanabi")
    for invalid in (rows[1:],rows+[rows[0]]):
        with pytest.raises(ValueError):
            pair(invalid, "added_hanabi")


def test_only_a_single_version_with_six_positive_verified_groups_passes():
    good = [dict(version="v01",policy="fixed",batch=b,pairs=n,total_delta=1,lead=True) for b,n in SIZES.items()]
    assert passed(good)
    assert not passed(good[:-1]) and not passed(good+[good[0]]) and not passed([])
    for bad in (dict(total_delta=0),dict(total_delta=-1),dict(pairs=99),dict(version="v02"),
                dict(policy="changed"),dict(lead=False)):
        assert not passed([*good[:-1], {**good[-1],**bad}])


def test_concurrent_credit_requires_same_account_actual_cost_and_full_overlap(tmp_path,monkeypatch):
    from reports.SocialExec_20261220.p63 import resume_text
    monkeypatch.setattr(resume_text,"PREFIX",tmp_path)
    monkeypatch.setattr(resume_text,"SIZES",{"job":1, "peer":1})
    job, peer = tmp_path/"job", tmp_path/"peer"
    stamp = dict(account_id="same", unit="USD",limit="1.50")
    for root in (job,peer):
        root.mkdir()
        (root/"balance.json").write_text(json.dumps(stamp),encoding="utf-8")
    (job/"progress.json").write_text(json.dumps(dict(started_at=10,updated_at=20)),encoding="utf-8")
    (job/"frozen_manifest.json").write_text(json.dumps(dict(extra=dict(max_balance_drop="1.50"))),encoding="utf-8")
    first = dict(ts=14,latency_s=2,ok=True,cost_origin="provider_reported",cost_usd=.126)
    ledger = [first, dict(first,ts=11), dict(first,ts=21), dict(first,ok=False),
              dict(first,cost_origin="estimated"),dict(first,cost_usd=None)]
    (peer/"requests.jsonl").write_text("".join(json.dumps(r)+"\n" for r in ledger),encoding="utf-8")
    assert resume_text.allowance("job") == (Decimal("1.50"),Decimal(".12"))
    (peer/"balance.json").write_text(json.dumps(dict(stamp,account_id="other")),encoding="utf-8")
    with pytest.raises(ValueError,match="Different gateway account"):
        resume_text.allowance("job")


def test_coin_comparisons_are_paired_and_share_no_environment_inputs():
    from reports.SocialExec_20261220.p63.stress import tapes
    streams = list(tapes())
    assert streams == list(tapes()) and len(set(streams)) == 8
    assert all(len(seq)==50 for seq in streams)
    assert all(sum(bits)==4 for bits in zip(*streams,strict=True))


def test_two_panel_history_excludes_targeted_repeats():
    from reports.SocialExec_20261220.p63.analyze import earlier
    prior = earlier()
    assert len(prior) == 80
    for b in SIZES:
        for task in schedule("text",b):
            for arm in ("A","SD"):
                label, opening, _ = prior[task.pair_key,arm]
                assert label == ("P61" if b=="original_hanabi" else "P62")
                assert task.opening_sha256 == opening
