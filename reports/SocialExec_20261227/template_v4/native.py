"""Identical H interaction, seats and decks, changing only the initial program files."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
import sys

from socialrsi.experiments.socialexec_skill.history import runtime
from socialrsi.experiments.socialexec_study import qwen4_full
from reports.SocialExec_20261226.modular import run
from reports.SocialExec_20261226.modular.transfer import variants
from .review import accepted, selected
from .study import GW, ROOT, MAIN, getpin, sources, opening, cases, fresh
from .study import ledger, plan, require, sha, dump


def setup():
    jobs = cases()
    _, base = run.settings()
    old = sources()
    with closing(ledger.open_db(GW, True)) as db:
        chosen = selected(db)
        winner = getpin(db, "selection")["winner"]
        other = ("review/" if winner.startswith("port/") else "port/") + winner.split("/")[1]
        sibling = accepted(db).get(other)
    codes = dict(H=None, split=old["split"], free=old["free"], v4=chosen)
    # Extra diagnostics never enter the live comparison.
    if sibling and sibling != chosen:
        codes["sibling"] = sibling
    codes["manual"] = variants(old)["copies"]
    task = next(iter(jobs.values())).data
    bundles = {name: (run.files(task, base, "free" if name=="free" else "split", code)
                      if code is not None else runtime.checkout(task))
               for name, code in codes.items()}
    require(tuple(codes)[:4]==MAIN, "arm order")
    require(all(runtime.checkout(j.data)==bundles["H"] for j in jobs.values()), "unexpected per-job strategy")
    info = dict(arms=MAIN, winner=winner, sibling=other if "sibling" in codes else None,
                history=qwen4_full.history_hash(), code=sha(Path(__file__).read_bytes()),
                conditions={k:{f:j.spec[f] for f in ("partner","seat","opening","pair_key","base_unit")}
                            for k,j in jobs.items()},
                workspaces={m:{p:sha(b) for p,b in bundle.items()} for m,bundle in bundles.items()})
    return jobs, bundles, info


def play(job, arm, bundle, ask=None, event=lambda *_:None):
    def workspace(task):
        return runtime.Workspace(task, files=dict(bundle))

    def answer(k, turn, trial, messages, eligible):
        require(k==job.scenario, "scenario mismatch")
        if ask is None:
            return dump(dict(move="run", auto=True))
        return ask(arm+"/"+k, turn, trial, messages)

    try:
        record = runtime.episode(job, answer, workspace_factory=workspace, opening=opening, event=event)
    except runtime.NoDecision as exc:
        if ask is None:
            raise
        return dict(score=None, scenario=job.scenario, failure="no_decision",
                    turn=exc.turn, attempts=exc.attempts)
    require(record["opening"]==job.spec["opening"] and record["pair"]==job.spec["pair_key"], "pair mismatch")
    if ask is None:
        require(all(t["program"] and t["move"]==t["base"]["move"] for t in record["turns"]), "program override")
    return record


def pure(workers=4):
    plan.check_images(benchmarks=("hanabi",))
    jobs, bundles, info = setup()
    where = ROOT / "pure"
    with ledger.exclusive(where):
        fresh.freeze(where/"manifest.json", info)
        tasks = [(k, arm) for k in jobs for arm in bundles]
        def one(item):
            k, arm = item
            path = where / f"{k}_{arm}.json"
            if not path.exists():
                record = play(jobs[k], arm, bundles[arm])
                fresh.freeze(path, record)
            return run.read(path)["score"]
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for n, score in enumerate(pool.map(one,tasks),1):
                if n%24==0:
                    print("programs",n,len(tasks),flush=True)
        for arm in bundles:
            scores = [run.read(where/f"{k}_{arm}.json")["score"] for k in jobs]
            print(arm,len(scores),sum(scores)/len(scores),flush=True)


if __name__=="__main__":
    require(sys.argv[1:] in (["pure"],["check"]), "pure or check")
    if sys.argv[1]=="pure":
        pure()
    else:
        jobs, bundles, info = setup()
        print(len(jobs), list(bundles), info["winner"], info["sibling"], sha(dump(info)))
