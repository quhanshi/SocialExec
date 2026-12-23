"""Reproduce selection from committed files, without local execution of any model source."""
import ast
from decimal import Decimal

from reports.SocialExec_20261220.p66.core import table
from reports.SocialExec_20261220.p80 import audit, author, feedback, learning, mend, repair, revision
from reports.SocialExec_20261220.p80.progress import changes, totals
from reports.SocialExec_20261220.p80.protocol import PRIOR, VALIDATION, specs
from reports.SocialExec_20261220.p80.report import lineage_rhs, report
from reports.SocialExec_20261220.p80 import repair_check
from reports.SocialExec_20261220.p80 import calibrate, discovery, empirical, forecast, opening, population
from reports.SocialExec_20261220.p80.observations import observations

HERE=author.HERE


def test_source_and_filters():
    assert audit.runtime_check()
    jobs={"first":author.entries(),"revision":revision.entries(),"repair":repair.entries()}
    if (HERE/"waves/learning/plan.json").is_file():
        jobs["learning"]=learning.entries()
    if (HERE/"waves/feedback/plan.json").is_file():
        jobs["feedback"]=feedback.entries()
    if (HERE/"waves/mend/plan.json").is_file():
        jobs["mend"]=mend.entries()
    if (HERE/"waves/discovery/plan.json").is_file():
        jobs["discovery"]=discovery.entries()
    if (HERE/"waves/empirical/plan.json").is_file():
        jobs["empirical"]=empirical.entries()
    if (HERE/"waves/opening/plan.json").is_file():
        jobs["opening"]=opening.entries()
    if (HERE/"waves/calibrate/plan.json").is_file():
        jobs["calibrate"]=calibrate.entries()
    assert set(jobs)=={path.parent.name for path in (HERE/"waves").glob("*/plan.json")}
    for wave,candidates in jobs.items():
        folder=HERE/"waves"/wave
        assert author.read(folder/"plan.json")["jobs"]==candidates
        for n,info in candidates.items():
            body=author.prompt(info)[0]["content"].lower()
            assert not any(marker in body for marker in author.BLOCK)
            assert not any(t.item_id in body for s in ("A",*VALIDATION,"C") for _,t in specs(s))
            if "forecast_source" in info:
                assert calibrate.predictor_review(info["forecast_source"]) in info["direction"]
            if info.get("feedback_source")=="pooled":
                assert empirical.evidence() in info["direction"]
            elif "feedback_source" in info:
                assert feedback.public_review(info["feedback_source"]) in info["direction"]
            if "source" in info:
                old=author.read(HERE/"authors"/info["source"]/"response.json")
                if wave in ("repair","mend"):
                    assert old["text"] in info["direction"]
                else:
                    assert author.files_prompt(audit.load_program(info["source"]).export()["files"]) in info["direction"]
                if wave=="feedback":
                    assert feedback.public_review(info["source"]) in info["direction"]
        if (folder/"ranking.json").exists():
            assert audit.wave_report(wave)["total"]==len(candidates)
    assert [r["name"] for r in lineage_rhs("i04")][:3]==["i04","h04","rhs-r4"]


def test_ancestor_and_screening():
    for game in ("ct","hanabi"):
        entry,chain,rows=audit.carried(game)
        assert entry["sha256"]==chain[0]["sha256"]
        assert rows[0]["positive"] and rows[1]["positive"] and rows[2]["reference_only"]
        assert (author.ROOT/entry["path"]).is_file()
    assert audit.ancestry("rhs-r4")[-1]["name"]=="rhs-initial"
    for wave in ("first","revision"):
        assert audit.check_trace(wave,"B")["winner"] is None
    group=list(changes())
    record,=[r for r in totals(group) if r["name"]=="h06"]
    assert (record["win"],record["tie"],record["loss"],record["mean_delta"])==(5,7,0,2)
    assert record["actions_changed"]==37 and record["games_changed"]==5
    assert audit.check_result("h08","A")["score"]==26


def test_booked_caps():
    summary=audit.costs(False)
    assert all(Decimal(x["booked"])<=3 for x in summary["batches"])
    assert Decimal(summary["total"]["usd"])<=Decimal(summary["total"]["booked"])


def test_repair_preserved_decision_and_passed_original_intent():
    parent,program=repair_check.verify()
    record=author.read(HERE/"repair_check.json")
    assert record["parent"]==parent.sha256 and record["program"]==program.sha256
    assert record["command"]==author.canonical(repair_check.PROBE)
    assert record["guest"]==author.read(HERE/"development.json")["image"]
    observed=record["observation"]
    assert observed["trials"]==200 and observed["dict_eq_zero"]==0
    assert observed["action_eq_zero"]==185 and observed["reported_q"]==0.928


def test_development_observations_are_seat_only():
    for artifact in (HERE/"observations").glob("*.json"):
        if artifact.stem in ("public","transitions") or artifact.stem.endswith("-hits"):
            continue
        public=observations(artifact.stem)
        assert len(public)==12 and len([r for r in public if r["role"]=="seeker"])==6
        assert table(artifact.with_suffix(".csv"))==[{k:str(v) for k,v in r.items()} for r in public]
        for r in public:
            assert set(r)=={"role","own","observed","net"}
            assert len(r["own"])==len(r["observed"])==50
            assert set(r["own"]+r["observed"])<={"0","1"}
            assert sum(1 if (m==o)==(r["role"]=="seeker") else -1
                       for m,o in zip(r["own"],r["observed"],strict=True))==r["net"]


def test_public_author_feedback_cannot_select_from_actual_match_ids():
    record=feedback.public_review("i06")
    assert len(record.splitlines())==12
    assert all(marker not in record.lower() for marker in author.BLOCK)
    assert all(marker not in record.lower() for marker in ("wsls","tom2","::","seed","s06","s08"))


def test_predictor_feedback_keeps_sample_size_visible():
    for name in ("n10","m01"):
        high=forecast.summary(name)["seeker/high"]
        assert high["wsls_opp"]==[8,8,90,90]
        samples=[(x["own"],x["observed"]) for x in observations(name)
                 if x["role"]=="seeker" and x["net"]>25]
        assert len(samples)==2 and len(set(samples))==1


def test_pooled_counts_use_only_prior_screen_histories():
    population.validation()
    assert len(population.unique())==221
    agg=population.aggregate()
    assert agg==author.read(population.ROOT/"transitions.json") and agg["joined"]==7738
    rows=empirical.groups()
    assert len(rows)==80 and all(s+d>=12 and s>=cs and d>=cd for _,_,_,s,d,cs,cd in rows)
    assert sum(cs+cd for _,_,b,s,d,cs,cd in rows if len(b)==2)==6424
    assert all(t["split"]=="screen" for t,_,_ in population.unique())
    assert not any(k in empirical.evidence().lower() for k in ("wsls","tom2","seed","::","r18"))


def test_n10_embedded_statistics_and_actual_use():
    src=audit.load_program("n10").export()["files"]["signals.py"]
    node,=[t.value for t in ast.parse(src).body if isinstance(t,ast.Assign)
           and isinstance(t.targets[0],ast.Name) and t.targets[0].id=="REL2_PRIOR"]
    groups=population.aggregate()["groups"]
    assert len(node.keys)==8
    for key,pair in zip(node.keys,node.values,strict=True):
        bits="".join(map(str,ast.literal_eval(key)))
        counts=[sum(r[k] for r in groups if r["own"]+r["other"]==bits) for k in ("same","different")]
        for expr,value in zip(pair.elts,counts,strict=True):
            assert isinstance(expr.op,ast.Div)
            assert (expr.left.value,expr.right.value)==(value,400)
    for s,expected in (("A",2),("B",0)):
        episodes=author.read(HERE/"runs/n10"/s/"trajectories.json")
        assert sum(r["evidence"].get("model")=="rel2_prior" for ep in episodes for r in ep["reports"])==expected


def test_p03_changed_early_seeking_but_held_hiding_fixed():
    parent=audit.load_program("n10").export()["files"]
    child=audit.load_program("p03").export()["files"]
    assert parent["auto.py"]==child["auto.py"]==author.starter()["auto.py"]
    tree=ast.parse(child["signals.py"])
    added,=[f for f in tree.body if isinstance(f,ast.FunctionDef) and f.name=="seeker_opening_prior"]
    tree.body.remove(added)
    assert ast.dump(tree)==ast.dump(ast.parse(parent["signals.py"]))
    old=author.read(HERE/"waves/empirical/development.json")["n10"]
    new=author.read(HERE/"waves/calibrate/development.json")["p03"]
    assert [r["pair"] for r in old]==[r["pair"] for r in new]
    assert all(a["actions"]==b["actions"] for a,b in zip(old,new) if a["seat"]=="hider")
    assert {other:sum(b["score"]-a["score"] for a,b in zip(old,new)
                      if a["seat"]=="seeker" and a["other"]==other)
            for other in ("ToM2","WSLS")}=={"ToM2":-44,"WSLS":16}
    for stage,gain in (("A",0),("B",8)):
        assert [t.evaluated_seat for _,t in specs(stage)]==["hider","seeker"]
        h0,s0=author.read(HERE/"runs/n10"/stage/"trajectories.json")
        h1,s1=author.read(HERE/"runs/p03"/stage/"trajectories.json")
        assert h0["moves"]==h1["moves"] and h0["score"]==h1["score"]
        assert [r["evidence"]["mode"] for r in s1["reports"]]==["opening_prior"]*4+["model"]*46
        assert s1["score"]-s0["score"]==gain
        assert all(a["payoff"]==b["payoff"]==1 for a,b in zip(s0["info"][5:],s1["info"][5:]))
    assert author.read(HERE/"gates/B2/candidate.json")["name"]=="p03"
    assert not audit.check_result("p04","B")["positive"]


def test_complete_archive():
    assert (HERE/"stopped.json").is_file()
    report()
    rows=table(HERE/"scorecard.csv")
    assert [r["origin"] for r in rows]==["P79"]*3+["P80"]*3+["P79"]*3
    rhs=[r for r in rows if r["game"]=="rhs"]
    assert len({r["program"] for r in rhs})==1
    assert all(r["n"]=="2" for r in rhs)
    assert all(float(r["delta"])>0 for r in rhs[:2])
    assert [(r["stage"],r["role"]) for r in rhs[2:]]==[("C","reference")]
    assert len(table(HERE/"matched.csv"))==6
    behavior=table(HERE/"behavior.csv")
    assert [r["stage"] for r in behavior]==["A","B","B2","oldB","oldC","C"]
    assert len({r["seeker_actions_sha256"] for r in behavior})==1
    last=behavior[-1]
    assert [int(last[k]) for k in ("hider_forecasts","hits","forecast_net","random_net")]==[39,14,-11,1]
    assert round(float(last["mean_recent_fit"]),3)==.686
    assert round(float(last["hit_rate"]),3)==.359
    assert author.read(HERE/"audit.json")["screening"]["A"]["distinct"]==47
    before,after=(author.read(d/"holdout.json") for d in (PRIOR,HERE))
    assert all(before[k]==after[k] for k in ("ct","hanabi"))
    assert after["rhs"]["remaining_count"]==1
    assert [r["stage"] for r in rhs][1]!="B"
    attempted=table(HERE/"attempts.csv")
    assert any(r["name"]=="i06" and r["stage"]=="B" and r["fresh"]=="True"
               and float(r["delta"])==-8 for r in attempted)
    qualified=author.read(HERE/"qualified.json")
    for s in ("A","B",qualified["stage"]):
        assert audit.check_result(qualified["name"],s)["positive"]
    assert specs(qualified["stage"])[0][1].repeat>0
