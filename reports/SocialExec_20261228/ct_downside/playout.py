"""Run both available first moves to termination with the frozen continuation program."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from socialrsi.experiments.socialexec_main import batch, episode
from ..ct_compare import playout
from ..ct_compare.inputs import old,panel
from .inputs import TAGS,ROOT,Policy,native,read,load,require,dump,sha


def path(key,move):
    return ROOT/"branches"/key/(sha(dump(move))+".json")


def run(fresh,verify,workers):
    cases=panel()
    files=batch.selected("ct")
    choices={}
    for tag in ("fresh",) if fresh else TAGS:
        for key,packet in read(tag).items():
            info=packet["request"]
            obs=dict(state=info["view"],history=info["history"])
            for label in ("program","draft"):
                move=info[label]["move"]
                item=(key,dump(move))
                require(item not in choices or choices[item][0]==obs,"pre-action history mismatch")
                choices[item]=(obs,move)
    idle=set(cases)-{k for k,_ in choices}
    require(len(idle)==1,"unexpected no-action case")
    for key in idle:
        record=old("program",key)
        require(not record["turns"],"unrecorded action")
        episode.run(cases[key][0],trace=record)

    def worker(groups):
        with Policy("ct",files) as policy:
            for (key,_),(obs,move) in groups:
                reference=old("program",key)
                require(reference["initial"]==sha(dump(files)) and
                        sha(dump(obs))==reference["turns"][0]["visible_sha"],"wrong opening")
                if not verify:
                    require(policy.check(obs["state"],move) is None,"factual conflict")
                trace=playout.native_branch(key,cases[key][0],reference,move,policy,verify,path=path(key,move))
                if move==reference["turns"][0]["move"]:
                    require(trace["score"]==reference["score"] and
                            [(r["move"],r["feedback"]) for r in trace["turns"]]==
                            [(r["move"],r["feedback"]) for r in reference["turns"]],"continuation drift")
    items=list(choices.items())
    with ThreadPoolExecutor(workers) as pool:
        list(pool.map(worker,[items[i::workers] for i in range(workers)]))
    print("fresh" if fresh else "archive","verified native branches",len(items),"no-action",len(idle))


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--fresh",action="store_true")
    p.add_argument("--verify",action="store_true")
    p.add_argument("--workers",type=int,default=4,choices=range(1,7))
    args=p.parse_args()
    run(args.fresh,args.verify,args.workers)
