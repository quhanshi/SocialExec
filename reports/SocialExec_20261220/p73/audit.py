"""Audit billed calls and matched actions. Recompute scores from the compact public-action archive."""
from __future__ import annotations

from argparse import ArgumentParser
from collections import Counter
from decimal import Decimal
from statistics import mean

from reports.SocialExec_20261220.p66.core import table, save_table
from reports.SocialExec_20261220.p67 import world
from reports.SocialExec_20261220.p67.meter import charge
from reports.SocialExec_20261220.p69.analyze import ledger
from reports.SocialExec_20261220.p70 import design as d
from reports.SocialExec_20261220.p70.analyze import wtl
from reports.SocialExec_20261220.p70.prefix import series
from reports.SocialExec_20261220.p71 import online
from socialrsi.agents.socialexec.revisions import encode
from socialrsi.agents.socialexec_compare.agent import delivery
from socialrsi.workspace.paths import digest
from .play import ARMS, HERE, RUN, key
from .run import target
from .resume import correction

COUNTS = ("manual","errors","calls","attempted","recovered","fallback","repair",
          "available","preferred","match","preferred_match","override","other",
          "misfire","critical","same_round")


def check_calls(row, case, arm, seal, receipts):
    name = key(case,arm)
    first = seal["starts"][name]
    assert row["key"] == name and row["pair"] == case.pair and row["arm"] == arm
    assert row["opening"] == case.task.opening_sha256 and row["workspace"] == seal["protocol"]["workspaces"][case.game]
    assert row["turns"][0]["view"] == first["view"] and row["calls"][0]["stamp"] == first["prompt"]
    assert d.canonical(row["turns"][0]["report"]) == first["report"]
    assert Counter(c["turn"] for c in row["calls"]) == Counter({t["turn"]:t["calls"] for t in row["turns"]})
    assert not Counter(c["turn"] for c in row["calls"]) - Counter(r["turn_idx"] for r in receipts if r["ok"])
    for i,call in enumerate(row["calls"],1):
        rec = d.read(RUN/"memo"/name/f"{i:04d}.json")
        assert call["stamp"] == rec["stamp"] and call["turn"] == rec["turn"]
        assert call["max_tokens"] == 32768
    return (float(sum(charge(r) for r in receipts if r["cost_origin"]=="provider_reported")),
            float(sum(charge(r) for r in receipts)))


def classify(t):
    ev = t["report"]["evidence"]
    base, alt = ev["prior"], ev["alternative"]
    action = t["action"]
    selected = bool(alt and alt == action)
    changed = action is not None and action != base
    kind = "missing" if action is None else "original" if not changed else "alternative" if selected else "other"
    assert t["calls"] == t["budget"]["model_calls"] <= 5
    assert 1+t["manual"] <= t["budget"]["tool_calls"] <= 3
    metrics = {k:int(t[k]) for k in COUNTS[:7]}
    return dict(turn=t["turn"], kind=kind, available=int(alt is not None), preferred=int(ev["prefer_alternative"]),
                match=int(selected), preferred_match=int(ev["prefer_alternative"] and selected),
                override=int(changed), other=int(kind=="other"), misfire=t["effects"].get("misfire",0),
                critical=t["effects"].get("critical",0),same_round=2*t["effects"].get("payoff",0) if changed else 0,
                **metrics)


def counts(rows):
    return {k:sum(r[k] for r in rows) for k in COUNTS}


def reconcile(usage, charges):
    """Keep the full admission reserve for failed HTTP attempts lacking a provider receipt."""
    missing = [r for rows in charges.values() for r in rows if r["cost_origin"] == "unknown"]
    assert not usage["unsettled"] and len(missing) == usage["unpriced"]
    assert all(not r["ok"] and r.get("cost_usd") is None and charge(r) == d.MAX_CALL for r in missing)
    reserve = d.MAX_CALL*len(missing)
    assert Decimal(usage["usd"]) + reserve == Decimal(usage["booked"]) <= d.CAP
    return dict(usage, unpriced_failure_reserve=str(reserve),
                unpriced_failures=[dict(key=r["record_key"],turn=r["turn_idx"],latency_s=r["latency_s"])
                                   for r in missing])


def pair_info(case, a, b):
    assert a["pair"] == b["pair"] == case.pair
    common, split, first_a, first_b = 0, None, None, None
    for x,y in zip(a["turns"],b["turns"]):
        assert x["view"] == y["view"] and x["context"] == y["context"]
        assert x["report"] == y["report"] and x["turn"] == y["turn"]
        common += 1
        if x["action"] != y["action"]:
            split = common
            first_a, first_b = classify(x)["kind"], classify(y)["kind"]
            break
        assert x["effects"] == y["effects"]
    if not split:
        assert len(a["turns"]) == len(b["turns"]) and a["score"] == b["score"]
    return dict(pair=case.pair,game=case.game,item=case.task.item_id,seat=case.task.evaluated_seat,
                prior=a["score"],compare=b["score"],delta=b["score"]-a["score"],common=common,
                split=split,prior_choice=first_a,compare_choice=first_b)


def summarize(games, pairs):
    stats = []
    for g in ("ct","rhs","hanabi"):
        ps = [r for r in pairs if r["game"] == g]
        if not ps:
            continue
        items = {r["item"] for r in ps}
        omit = [mean(r["delta"] for r in ps if r["item"] != item) for item in items] if len(items)>1 else []
        for arm in ARMS:
            rows = [r for r in games if r["game"] == g and r["arm"] == arm and r["pair"] in {x["pair"] for x in ps}]
            assert len(rows) == len(ps)
            out = dict(game=g,arm=arm,n=len(rows),items=len(items),steps=sum(r["steps"] for r in rows),
                       score=mean(r["score"] for r in rows),usd=sum(r["usd"] for r in rows),
                       booked=sum(r["booked"] for r in rows),**counts(rows))
            for comp in ("text","direct","memory","checked"):
                out[comp] = mean(r[comp] for r in rows)
                out["vs_"+comp] = mean(r["score"]-r[comp] for r in rows)
            if arm == "compare":
                out.update(vs_prior=mean(r["delta"] for r in ps), wtl=wtl([r["delta"] for r in ps]),
                           first_splits=sum(bool(r["split"]) for r in ps),
                           omit_min=min(omit,default=None),omit_max=max(omit,default=None))
            stats.append(out)
    return stats


def audit(partial=False):
    seal = d.read(HERE/"preflight.json")
    assert seal == d.read(RUN/"manifest.json")
    fix = correction(seal)
    if not partial:
        assert d.read(HERE/"correction.json") == fix
        for path in sorted((RUN/"continuations").glob("*.json")):
            plan = d.read(path)
            assert plan["correction"] == d.canonical(fix)
            assert all(d.sha256_file(RUN/"finished"/(name+".json")) == value
                       for name, value in plan["finished"].items())
            assert set(plan["jobs"]).isdisjoint(plan["finished"])
            assert set(plan["jobs"]) | set(plan["finished"]) == set(seal["starts"])
    usage, charges = ledger(RUN)
    refs = {r["pair"]:r for r in table(online.HERE/"online_games.csv")}
    archive,games,pairs,details = {},[],[],[]
    for case in d.panel():
        seen = []
        for arm in ARMS:
            name = key(case,arm)
            if name not in seal["starts"] or (partial and not target(case,arm).exists()):
                continue
            row = d.read(target(case,arm))
            usd,booked = check_calls(row,case,arm,seal,charges[name])
            prior = refs[case.pair]
            steps = [dict(key=name,**classify(t)) for t in row["turns"]]
            assert all(t["shown"] == (arm=="compare") for t in row["turns"])
            details.extend(steps)
            games.append(dict(key=name,pair=case.pair,game=case.game,item=case.task.item_id,
                              seat=case.task.evaluated_seat,arm=arm,score=row["score"],end=row["end"],
                              text=float(prior["text"]),direct=float(prior["direct"]),memory=float(prior["memory"]),
                              checked=float(prior["score"]),steps=len(steps),usd=usd,booked=booked,
                              requests=len(charges[name]),
                              parse_failed=int(row["parse_failed"]),**counts(steps)))
            archive[name] = {k:v for k,v in row.items() if k != "calls"}
            seen.append(row)
        if len(seen) == 2:
            pairs.append(pair_info(case,*seen))
    summary = summarize(games,pairs)
    if not partial:
        progress = d.read(RUN/"progress.json")
        assert progress["state"] == "completed" and set(archive) == set(seal["starts"])
        assert len(games) == 2*len(pairs) and sum(g["requests"] for g in games) == usage["requests"]
        assert Decimal(usage["booked"]) == Decimal(progress["booked"]) <= d.CAP
        usage = reconcile(usage,charges)
        d.frozen(HERE/"usage.json",usage)
        d.frozen(HERE/"trajectories.json",dict(seal=d.canonical(seal),rows=archive))
        for name,data in (("games",games),("pairs",pairs),("decisions",details),("summary",summary)):
            save_table(HERE/(name+".csv"),data)
    print(usage)
    for s in summary:
        print(*(s[k] for k in ("game","arm","n","score","text","match","other","errors")),flush=True)


def replay(prefix=False):
    data = d.read(HERE/"trajectories.json")
    assert data["seal"] == d.canonical(d.read(HERE/"preflight.json"))
    cases = d.panel()
    refs = d.references(cases)
    checks,changes = [],[]
    for case in cases:
        for arm in ARMS:
            if key(case,arm) not in data["rows"]:
                continue
            row = data["rows"][key(case,arm)]
            direct = refs[case.pair,"p66"]
            was_same = True
            projected = []
            task,seat = case.task.manifest_entry(), case.task.evaluated_seat
            with world.opening(task) as (engine,state):
                for i,t in enumerate(row["turns"]):
                    view = engine.seat_view(state,seat)
                    assert t["turn"] == i+1 and d.canonical(view.extra_visible)==t["view"]
                    report = t["report"]
                    receipt = delivery(case.game, view.extra_visible, report, arm=="compare")
                    assert digest(encode(receipt).encode()) == t["receipt"]
                    base = receipt["move"]
                    original = dict(move=base,evidence=receipt["evidence"])
                    if was_same:
                        assert base == direct["moves"][i]
                    was_same = was_same and t["action"] == base
                    projected.append(dict(turn=i+1,round=view.round_no,view=t["view"],action=t["action"],
                                          effects=t["effects"],advice=base,report_hash=d.canonical(original)))
                    if not t["action"]:
                        assert row["parse_failed"] and len(row["turns"]) == i+1
                        engine.record_parse_failure(state,seat,"missing decision")
                        break
                    assert world.advance(engine,state,seat,t["action"]) == t["effects"]
                assert world.outcome(engine,state) == (row["score"],row["end"])
                if was_same:
                    assert row["score"] == direct["score"] and len(projected) == len(direct["moves"])
            checks.append(dict(key=row["key"],turns=len(projected),score=row["score"],same=int(was_same),
                               actions=d.canonical([t["action"] for t in projected])))
            if prefix and not row["parse_failed"]:
                inputs = dict(row,turns=projected,workspace=case.template.sha256)
                changes.extend(series(case,direct,inputs,RUN))
            print(row["key"],row["score"],len(projected),flush=True)
    assert len(checks)==len(data["rows"])
    save_table(HERE/"checks.csv",checks)
    if prefix and changes:
        save_table(HERE/"prefix.csv",changes)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("mode",choices=("audit","partial","verify","prefix"),default="audit",nargs="?")
    mode = parser.parse_args().mode
    if mode in ("verify","prefix"):
        replay(mode == "prefix")
    else:
        audit(mode == "partial")
