"""Pick a program on separate development deals in the native HLE sandbox."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path

from socialrsi.experiments.socialexec_loop import ledger, plan
from socialrsi.experiments.socialexec_loop.plan import dump, require, sha
from socialrsi.experiments.socialexec_skill.history import runtime
from .panel import panel, SCREEN
from .draft import HERE, TARGET, TEMPLATE, DRAFTS, design
from .compact import compact as candidate


def files_for(task,source=None):
    files=runtime.checkout(task)
    if source is None:
        return files
    for path in ("full/starter.py","interaction.py","parts.py","full/episode.py"):
        data=(TEMPLATE/path).read_bytes().replace(b"\r\n",b"\n")
        files[Path(path).name]=data.replace(b"from ..interaction import",b"from interaction import").replace(
            b"from ..parts import",b"from parts import")
    files["generated.py"]=("from starter import Program\nfrom copy import deepcopy\n"
                           "from collections import Counter\nimport math\n"+source).encode()
    files["strategy.py"]=(HERE/"guest.py").read_bytes()
    return files


def guest_id(task,source):
    return {k:sha(v) for k,v in files_for(task,source).items()}


def pure(job,source):
    def workspace(task):
        return runtime.Workspace(task,files=files_for(task,source))
    result=runtime.episode(job,lambda *a:dump(dict(move="run",auto=True)),workspace_factory=workspace)
    require(all(t["program"] and t["base"]["move"]==t["move"] for t in result["turns"]),"unexpected change")
    return {"score":result["score"],"turns":len(result["turns"]),"receipt":sha(dump(result))}


def run():
    plan.check_images(benchmarks=("hanabi",))
    jobs=panel()
    with ledger.exclusive(TARGET),closing(ledger.open_db(TARGET)) as db:
        ledger.pin(db,"design",design())
        valid,failed={},{}
        for name in DRAFTS:
            try:
                valid[name]=candidate(db,name)
            except (ValueError,SyntaxError,TypeError,KeyError,RuntimeError) as e:
                failed[name]=type(e).__name__
                print("excluded",name,failed[name])
        require(valid,"no valid drafts")

        def one(arg):
            name,k=arg
            try:
                r=pure(jobs[k],valid[name])
                print("screen",name,k,r["score"],flush=True)
                return name,k,r
            except RuntimeError as e:
                print("failed",name,k,str(e)[-340:],flush=True)
                return name,k,dict(error=type(e).__name__)
        rows={name:{} for name in valid}
        with ThreadPoolExecutor(max_workers=5) as pool:
            for name,k,r in pool.map(one,[(n,k) for k in SCREEN for n in valid]):
                rows[name][k]=r
        totals={name:sum(row["score"] for row in games.values())
                for name,games in rows.items() if all("score" in r for r in games.values())}
        require(totals,"no valid candidates completed")
        best=max(sorted(totals),key=totals.get)
        selection=dict(results=rows,invalid=failed,winner=best,digest=sha(valid[best]),
                       guest=guest_id(jobs[SCREEN[0]].data,valid[best]),script=sha(Path(__file__).read_bytes()))
        ledger.pin(db,"screen",selection)
        print("six-game totals",totals,"selected",best)


if __name__=="__main__":
    run()
