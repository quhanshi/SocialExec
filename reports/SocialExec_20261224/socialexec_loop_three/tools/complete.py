"""Close an interrupted dev panel without changing the original run or model decisions.

Use only for the *same directory*. Reuse the original budget and request ledger.
A single metadata-only repair may be applied to the last exhausted response.
All earlier raw answers remain intact. No new game, prompt variant or extra review slot.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from pathlib import Path
import time

from socialrsi.experiments.socialexec_loop.ledger import (
    Meter, exclusive, log, offline, open_db, pin, status
)
from socialrsi.experiments.socialexec_loop.plan import check_images, dump, jobs, require, sha, WORKERS
from socialrsi.experiments.socialexec_loop.rollout import episode
from socialrsi.experiments.socialexec_loop.runner import base_row, manifest


def normalize(content):
    """Remove exactly one redundant response_format tag, never infer or change an action."""
    try:
        raw = json.loads(content)
    except (TypeError, ValueError):
        return content
    if not isinstance(raw,dict) or raw.get("type") != "json_object":
        return content
    if not {"move","auto"} <= set(raw) <= {"type","move","auto","edit","note","code"}:
        return content
    return dump({k:v for k,v in raw.items() if k != "type"})


def responder(ask, repairs):
    def wrapped(c,turn,trial,messages):
        answer = ask(c,turn,trial,messages)
        if trial != 2:
            return answer
        fixed = normalize(answer)
        if fixed != answer:
            repairs.append(dict(scenario=c,turn=turn,trial=trial,original_sha256=sha(answer),
                                normalized_sha256=sha(fixed),ignored_field="type=json_object"))
        return fixed
    return wrapped


def resume(root, items):
    with exclusive(root), closing(open_db(root)) as db:
        require(not (root/"PAUSE").exists() and not (root/"CLOSED").exists(),"paused or sealed")
        table = {r[0]:r[1] for r in db.execute("SELECT scenario,status FROM progress")}
        done = {r[0] for r in db.execute("SELECT scenario FROM done")}
        cases = [j for j in items if j.scenario not in done]
        require(cases and all(table.get(j.scenario) == "failed" for j in cases),
                "finish ordinary jobs before metadata-only repair")
        for j in cases:
            last = db.execute("""SELECT trial,answer FROM req WHERE scenario=? AND state='ok'
                               ORDER BY id DESC LIMIT 1""",(j.scenario,)).fetchone()
            require(last and last["trial"]==2 and normalize(last["answer"]) != last["answer"],
                    "no eligible response for "+j.scenario)
        # Binding is additive. Meter checks the original pinned source, openings, account and spend.
        pin(db,"format_tool",sha(Path(__file__).read_bytes()))
        m = Meter(root,db,manifest(root,items))
        try:
            for j in cases:
                repairs = []
                def event(t, r):
                    with m.lock:
                        db.execute("UPDATE progress SET turn=?,t=?,version=? WHERE scenario=?",
                                   (t,time.time(),r["version"],j.scenario))
                row = episode(j,responder(m.ask,repairs),event)
                require(repairs, "expected a metadata-only normalization")
                with m.lock:
                    pin(db,"format_"+j.scenario,repairs)
                    db.execute("INSERT INTO done VALUES(?,?,?,?)",(j.scenario,row["game"],time.time(),dump(row)))
                    db.execute("UPDATE progress SET status='done',t=? WHERE scenario=?",(time.time(),j.scenario))
                log(phase="recovered",scenario=j.scenario,score=row["score"],repairs=repairs)
        finally:
            m.client.close()
            m.refresh()
            log(**status(db))


def replay(root, items):
    with closing(open_db(root,True)) as db:
        meta = dict(db.execute("SELECT k,v FROM pin"))
        require(meta["design"] == dump(manifest(root,items)), "source or openings changed")
        if "format_tool" in meta:
            require(meta["format_tool"] == dump(sha(Path(__file__).read_bytes())), "replay tool changed")
        saved = dict(db.execute("SELECT scenario,payload FROM done"))
        require(set(saved) == {j.scenario for j in items}, "incomplete panel")
    def verify(j):
        repairs = []
        with closing(open_db(root,True)) as db:
            control = episode(j)
            require(dump(control)==dump(base_row(root,j)), "control differs "+j.scenario)
            ask = offline(db)
            if "format_"+j.scenario in meta:
                ask = responder(ask,repairs)
            row = episode(j,ask)
            require(dump(repairs)==meta.get("format_"+j.scenario,"[]"), "normalization changed")
            require(dump(row)==saved[j.scenario], "loop differs "+j.scenario)
            return j.scenario
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        exact = list(pool.map(verify,items))
    proof = dict(exact=exact,rows={k:sha(v) for k,v in saved.items()})
    (root/"replay.json").write_text(dump(proof),encoding="utf8")
    log(phase="replayed",exact=len(exact),inference=0)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("mode",choices=["resume","replay"])
    p.add_argument("root",type=Path)
    p.add_argument("--max-usd",type=str)
    a = p.parse_args()
    if a.mode=="resume" and a.max_usd!="5":
        p.error("explicit shared original --max-usd 5 is required")
    check_images()
    (resume if a.mode=="resume" else replay)(a.root.resolve(),jobs())
