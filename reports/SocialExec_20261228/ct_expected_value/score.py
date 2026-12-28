"""Paired scoring for new model decisions. Never dispatches requests."""
import argparse
from concurrent.futures import ThreadPoolExecutor

from socialrsi.experiments.socialexec_main import batch
from socialrsi.experiments.socialexec_main.policy import Policy
from ..ct_compare import playout, results
from ..ct_compare.inputs import old, panel
from .offline import PRIOR, export
from .study import ARMS, TAGS, ROOT, require, dump, load, sha, packets, native


def evaluate(tag,arms,verify,workers):
    inputs=packets(tag)
    base=tag.removesuffix("_repeat")
    reference=native.rows(PRIOR/(base+"_games.csv"))
    cases=panel()
    frozen=batch.selected("ct")
    def segment(records):
        with Policy("ct",frozen) as policy:
            for src in records:
                k=src["key"]
                eligible=src["eligible"]=="True"
                require(eligible==(k in inputs),"missing opening")
                names=("program","draft","computed")+(("ordinary",) if base=="primary" else ())
                row={x:src[x] for x in ("key","opening","seat","origin")}
                for a in names:
                    row[a],row[a+"_move"]=float(src[a]),src[a+"_move"]
                row["eligible"]=eligible
                row["disagreed"]=row["program_move"]!=row["draft_move"]
                record=old("program",k)
                require(record["initial"]==sha(dump(frozen)) and record["opening"]==row["opening"]
                        and record["score"]==row["program"],"program or opening mismatch")
                for a in arms:
                    if not eligible:
                        require(not record["turns"],"missing decision")
                        row[a],row[a+"_move"]=row["program"],""
                        continue
                    packet=inputs[k]
                    result=load(ROOT/"choices"/tag/a/(k+".json"))
                    require(result["key"]==k and result["input_sha"]==sha(dump(packet))
                            and result["tag"]==tag and result["arm"]==a,"unmatched choice")
                    move=result["move"]
                    if not verify:
                        require(policy.check(packet["data"]["view"],move) is None,"unresolved conflict")
                    path=playout.route(k,move)
                    if not path.is_file():
                        path=ROOT/"branches"/k/path.name
                    trace=playout.native_branch(k,cases[k][0],record,move,policy,verify,path=path)
                    row[a],row[a+"_move"]=trace["score"],dump(move)
                    row[a+"_calls"]=len(result["attempts"])
                    row[a+"_other"]=row[a+"_move"] not in (row["program_move"],row["draft_move"])
                    row[a+"_event"]=trace["turns"][0]["actual"]
                    row[a+"_p"]=result["p"]
                    for b in names:
                        require(row[b+"_move"]!=row[a+"_move"] or row[b]==row[a],"same action different score")
                yield row
    def run(part):
        return list(segment(part))
    with ThreadPoolExecutor(workers) as pool:
        rows=sorted([x for y in pool.map(run,[reference[i::workers] for i in range(workers)]) for x in y],
                    key=lambda r:r["key"])
    require(len(rows)==len({r["key"] for r in rows})==(68 if base=="primary" else 16),"bad coverage")
    return rows


def summarize(tag,arms,rows):
    sections={tag:rows}
    if tag.startswith("primary"):
        sections.update(divergent=[r for r in rows if r["disagreed"]],
                        agreed=[r for r in rows if r["eligible"] and not r["disagreed"]])
        require((len(sections["divergent"]),len(sections["agreed"]))==(13,54),"wrong strata")
    effects=[]
    losses=[]
    for group,items in sections.items():
        refs=["program","draft","computed"]+(["ordinary"] if tag.startswith("primary") else [])
        for a in arms:
            losses.append(results.losses(group,items,a))
            for other in refs:
                effects.append(results.compare(group,items,a,other))
            refs.append(a)
    export(tag+"_games",rows)
    export(tag+"_effects",effects)
    export(tag+"_losses",losses)
    for r in effects:
        if r["sample"]==tag and r["ref"] in ("computed","branches","ordinary"):
            print(*[r[k] for k in ("arm","ref","mean","board_delta","low","high","wins","ties","losses")])


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--verify",action="store_true")
    p.add_argument("--tag",choices=TAGS,default="primary")
    p.add_argument("--arms",nargs="+",choices=ARMS,default=list(ARMS))
    p.add_argument("--workers",type=int,choices=range(1,9),default=4)
    args=p.parse_args()
    ordered=[a for a in ARMS if a in args.arms]
    summarize(args.tag,ordered,evaluate(args.tag,ordered,args.verify,args.workers))
