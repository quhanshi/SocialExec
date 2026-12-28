"""Frozen pre-screen policies, no external calls. Inspect as data, execute only in the checked guest."""
import ast
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
import json
from pathlib import Path
import sys

from socialrsi.experiments.socialexec_skill.history import runtime
from reports.SocialExec_20261226.factorial.screen import files_for
from reports.SocialExec_20261226.factorial import fresh
from ..template_v4 import study
from .generate import (HERE, ROOT, ARMS, CASES, IDS, answer, code_messages, table_messages,
                       design, dump, ledger, plan, require, sha)

TRACE = b"""
calls = []

def choose_fallback(fn, c, rows):
    calls.append(len(rows))
    return choose(fn, c, rows)

def public_attr(obj, key, *default):
    if not isinstance(key, str) or key.startswith("_"):
        raise ValueError("public attributes only")
    return getattr(obj, key, *default)
"""


def source(obj):
    body = json.loads(obj)
    require(isinstance(body,dict) and list(body) == ["code"], "expected one code field")
    src = body["code"].strip() + "\n"
    require(len(src.encode()) <= 20000, "oversize policy")
    tree = ast.parse(src)
    require(len(tree.body) == 1 and isinstance(tree.body[0], ast.ClassDef), "expected one class")
    cls = tree.body[0]
    require(cls.name == "Rules" and len(cls.bases)==1 and isinstance(cls.bases[0],ast.Name)
            and cls.bases[0].id=="Program" and not cls.keywords and not cls.decorator_list, "wrong base")
    for item in cls.body:
        if isinstance(item,ast.Assign):
            require(all(isinstance(t,ast.Name) and t.id.isupper() for t in item.targets)
                    and all(isinstance(n,(ast.Tuple,ast.List,ast.Constant,ast.Load,ast.Dict))
                            for n in ast.walk(item.value)), "expected literal constant")
        else:
            require(isinstance(item,ast.FunctionDef) and not item.decorator_list,"only ordinary methods")
    require({"suggest","fallback","selftest"} <= {f.name for f in cls.body if isinstance(f,ast.FunctionDef)},
            "missing policy method")
    forbidden = {"eval","exec","compile","open","__import__","globals","locals","setattr",
                 "delattr","vars","breakpoint","print","input","help","dir"}
    for n in ast.walk(tree):
        require(not isinstance(n,(ast.Import,ast.ImportFrom,ast.Global,ast.Nonlocal,ast.With,ast.AsyncWith))
                and not getattr(n,"attr","").startswith("__") and getattr(n,"id","") not in forbidden,
                "forbidden policy construct")
    return src


def load():
    result = {}
    with closing(ledger.open_db(ROOT,True)) as db:
        require(json.loads(db.execute("select v from pin where k='design'").fetchone()[0])
                == json.loads(dump(design())), "design changed")
        replay = ledger.offline(db)
        for n in IDS:
            table = replay("plan/"+n,1,0,table_messages())
            for arm in ARMS:
                key = arm + "/" + n
                raw = replay(key,1,2,code_messages(table if arm=="table" else None))
                stop = db.execute("SELECT finish FROM req WHERE scenario=? AND state='ok'", (key,)).fetchall()
                require(len(stop)==1,"expected exactly one billed response")
                if stop[0][0] != "stop":
                    print(key, "incomplete", stop[0][0])
                    result[arm+n] = None
                    continue
                require(raw == answer(db,key),"incomplete source")
                try:
                    result[arm+n] = source(raw)
                except (RuntimeError, ValueError, SyntaxError, TypeError, KeyError) as exc:
                    print(key, type(exc).__name__, str(exc)[:90])
                    result[arm+n] = None
    return result


def files(task, src):
    # Supply the same helper as a module function and as a static method to all six drafts.
    bundle = files_for(task, "from fallback_hook import choose_fallback, public_attr as getattr\n" + src)
    bundle["starter.py"] += (b"\nfrom fallback_hook import choose_fallback\n"
                             b"Program.choose_fallback = staticmethod(choose_fallback)\n")
    bundle["strategy.py"] = (HERE/"guest.py").read_bytes()
    bundle["fallback_hook.py"] = (HERE.parent/"template_v4/fallback.py").read_bytes() + TRACE
    return bundle


def play(job, bundle, opening):
    trace = []
    @contextmanager
    def workspace(task):
        with runtime.Workspace(task, files=dict(bundle)) as ws:
            yield ws
            trace.extend(ws.run("import strategy;print(json.dumps(strategy.usage))"))

    r = runtime.episode(job,lambda *args: dump(dict(move="run",auto=True)),
                        opening=opening, workspace_factory=workspace)
    require(r["pair"]==job.spec["pair_key"] and r["opening"]==job.spec["opening"]
            and len(trace)==len(r["turns"]) and all(t["program"] and t["base"]["move"] == t["move"]
                for t in r["turns"]), "unexpected override or mismatched opening")
    return dict(r,fallback=trace)


def run(jobs, opening, where, bundles, workers=4):
    plan.check_images(benchmarks=("hanabi",))
    with ledger.exclusive(where):
        manifest = dict(conditions={k:v.spec["pair_key"] for k,v in jobs.items()},
                        files={a:({p:sha(b) for p,b in files.items()} if files else None)
                               for a,files in bundles.items()})
        fresh.freeze(where/"manifest.json",manifest)

        def one(pair):
            k, arm = pair
            path = where/f"{k}_{arm}.json"
            if not path.exists():
                if bundles[arm] is None:
                    record = dict(score=None,failure="source_rejected")
                else:
                    try:
                        record = play(jobs[k], bundles[arm], opening)
                    except RuntimeError as exc:
                        msg = str(exc)
                        if "workspace error" not in msg or any(t in msg.lower() for t in
                              ("docker daemon","timed out","broken pipe","container is not running")):
                            raise
                        record = dict(score=None,failure=msg[-420:])
                fresh.freeze(path,record)
            r = json.loads(path.read_bytes())
            return k,arm,r["score"],r.get("failure","").splitlines()[-1:] or []

        tasks = [(k,a) for k in jobs for a in bundles]
        with ThreadPoolExecutor(max_workers=workers) as pool:
            for i,(case,arm,score,err) in enumerate(pool.map(one,tasks),1):
                print(i, len(tasks),case,arm,score,err,flush=True)


if __name__=="__main__":
    args = sys.argv[1:]
    require(args in (["preview"],["pure"]), "preview or pure")
    sample = study.cases()
    jobs = {k:sample[k] for k in CASES}
    bundles = {k:files(jobs[CASES[0]].data, src) if src else None for k,src in load().items()}
    print("policy sizes", {k:len(v["generated.py"]) if v else 0 for k,v in bundles.items()},flush=True)
    if args == ["pure"]:
        run(jobs,study.opening,ROOT/"pure",bundles)
