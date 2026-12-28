"""Uniform pre-screen retry for the three truncated reviews, keeping original receipts."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import time
import sys

from reports.SocialExec_20261226.modular import run
from . import build
from .study import HERE, GW, SCREEN, NAMES, ledger, plan, dump, sha, require, getpin, galaxy, sources


def request(db, ask, name, parent):
    key = "build/review/" + name
    row = db.execute("SELECT body,finish FROM req WHERE scenario=? AND trial=0 AND state='ok'",(key,)).fetchone()
    require(row and row["finish"]=="length", "only the known truncations may be retried")
    # The pin is key-sorted. The original message embedded JSON in fixture order.
    observations = getpin(db, "build")["cases"]["port/" + name]
    fields = ("color","progress","native_rank","other_copy","utility_if_discarded")
    cases = [{k:row[k] for k in fields} for row in observations]
    require(dump(cases)==dump(observations), "changed examples")
    def retry(tag, turn, trial, messages):
        if tag!=key or trial!=0 or build.gateway.wire(messages, trial)!=row["body"]:
            raise AssertionError("changed request")
        return ask(tag, turn, 2, messages)
    return build.get_candidate(retry, sources(), name, previous=parent, samples=cases)


def complete():
    plan.check_images(benchmarks=("hanabi",))
    jobs, base = run.settings()
    with galaxy() as meter:
        db=meter.db
        require(not db.execute("SELECT 1 FROM pin WHERE k IN ('screen','selection')").fetchone(),
                "no generation after screening")
        base_codes=build.accepted(db)
        ledger.pin(db,"retry_v2",dict(script=sha(Path(__file__).read_bytes()),names=NAMES,
                                   trial=2,reason="all initial reviews truncated before screening"))
        def one(name):
            try:
                code=request(db, meter.ask, name, base_codes["port/"+name])
                observations=build.inspect(jobs[SCREEN[0]].data,base,code)
                return dict(digest=sha(code), cases=observations)
            except ledger.Halt:
                raise
            except (ValueError, SyntaxError, KeyError, TypeError, IndexError, RuntimeError) as exc:
                return dict(rejected=type(exc).__name__)
        with ThreadPoolExecutor(max_workers=3) as pool:
            results=dict(zip(NAMES,pool.map(one,NAMES),strict=True))
        ledger.pin(db,"retry_checks_v2",results)
        print("review retry", {k:v.get("rejected","ok") for k,v in results.items()},flush=True)


def accepted(db):
    require(getpin(db,"retry_v2")["script"]==sha(Path(__file__).read_bytes()), "retry drift")
    codes=build.accepted(db)
    for name,result in getpin(db,"retry_checks_v2").items():
        if "digest" not in result:
            continue
        source=request(db, ledger.offline(db), name, codes["port/"+name])
        require(sha(source)==result["digest"], "review source changed")
        codes["review/"+name]=source
    return codes


def screen():
    plan.check_images(benchmarks=("hanabi",))
    jobs, base=run.settings()
    with ledger.exclusive(GW), closing(ledger.open_db(GW)) as db:
        codes=accepted(db)
        for name in NAMES:
            record=db.execute("SELECT max(ended) FROM req WHERE scenario=? AND trial=2",("build/review/"+name,)).fetchone()
            require(record[0] and record[0]<time.time(), "incomplete generation")
        def one(pair):
            k,tag=pair
            try:
                result=run.play(jobs[k],base,"split",codes[tag])
                return dict(score=result["score"],trace=sha(dump(result)))
            except RuntimeError as exc:
                print("unscored", k, tag, type(exc).__name__, flush=True)
                return dict(score=None)
        rows={t:{} for t in codes}
        work=[(k,t) for k in SCREEN for t in codes]
        with ThreadPoolExecutor(max_workers=5) as pool:
            for (k,tag),result in zip(work,pool.map(one,work),strict=True):
                rows[tag][k]=result
        totals={t:sum(v["score"] for v in games.values()) for t,games in rows.items()
                if len(games)==len(SCREEN) and all(v["score"] is not None for v in games.values())}
        require(totals, "no complete programs")
        winner=max(sorted(totals),key=totals.get)
        ledger.pin(db,"selection",dict(rows=rows,totals=totals,winner=winner,digest=sha(codes[winner])))
        print("six-game total",totals,"fixed",winner,flush=True)
        (HERE/"selected.py.txt").write_text(codes[winner], encoding="utf8",newline="\n")


def selected(db):
    tag=getpin(db,"selection")
    code=accepted(db)[tag["winner"]]
    require(sha(code)==tag["digest"],"selection drift")
    return code


if __name__=="__main__":
    require(sys.argv[1:] in (["complete"],["screen"]), "complete or screen")
    (complete if sys.argv[1]=="complete" else screen)()
