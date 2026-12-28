"""No inference. Native pure-program controls on the same openings, plus public diagnostics."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from pathlib import Path

from socialrsi.experiments.socialexec_loop import ledger, plan
from socialrsi.experiments.socialexec_loop.plan import dump, sha, require
from socialrsi.experiments.socialexec_skill.history import runtime
from .panel import panel, TEST, SCREEN
from .draft import TARGET
from .screen import files_for
from .run import getpin, protocol


def play_direct(job, code):
    frames=[]
    class Capture(runtime.Workspace):
        def send(self, op, data):
            if op=="begin": frames.append(data["state"])
            return super().send(op,data)

    def ws(task):
        return Capture(task,files=files_for(task,code))
    result=runtime.episode(job,lambda *args:dump(dict(move="run",auto=True)),workspace_factory=ws)
    rows=[]
    for s,t in zip(frames,result["turns"],strict=True):
        move=t["move"]
        require(t["program"] and t["base"]["move"]==move,"control changed")
        actual=t["public_feedback"][0]
        require(actual["move"]==move and actual["player"]==s["seat"],"misaligned feedback")
        safe=[]
        for i,knowledge in enumerate(s["own_card_knowledge"]):
            colors,ranks=knowledge["plausible_colors"],knowledge["plausible_ranks"]
            if colors and ranks and all(s["fireworks"][c]==r for c in colors for r in ranks):
                safe.append(i)
        rows.append(dict(t=t["turn"],move=move,misfire=actual["misfire"],
                         first=s["legal_moves"][0]==move,info=s["information_tokens"],safe=safe,
                         lives=s["life_tokens"],observation=t["observation_sha256"]))
    fields=("opening","pair","seat","score","termination","auxiliary")
    return dict(**{field:result[field] for field in fields},rows=rows,hash=sha(dump(result)))


def run(keys, dest, workers=3):
    plan.check_images(benchmarks=("hanabi",))
    jobs=panel()
    with closing(ledger.open_db(TARGET,True)) as db:
        source,spec=protocol(db,jobs)
        require(dump(spec)==dump(getpin(db,"play")),"protocol changed")
    def one(pair):
        k,name=pair
        result=play_direct(jobs[k],source if name=="Starter" else None)
        print(k,name,result["score"],len(result["rows"]),flush=True)
        return name+"/"+k,result

    with ThreadPoolExecutor(max_workers=workers) as pool:
        records=dict(pool.map(one,[(k,name) for k in keys for name in ("P80","Starter")]))
    out=dump(dict(script=sha(Path(__file__).read_bytes()),program=sha(source),records=records))
    path=TARGET/dest
    if path.exists():
        require(path.read_text(encoding="utf8")==out,"pure replay differs")
    else:
        path.write_text(out,encoding="utf8")
    print("verified", len(records),sha(out))


if __name__=="__main__":
    run(TEST,"pure.json")
