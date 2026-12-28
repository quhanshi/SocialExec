"""Exercise the optional scenario API in Docker and replay the frozen continuation.

This diagnostic selects the higher estimated value of two archived actions. It
does not simulate a new model's decision and never writes to the old workspaces.
"""
from concurrent.futures import ThreadPoolExecutor
import json

from socialrsi.experiments.socialexec_main import batch, episode
from socialrsi.experiments.socialexec_main.policy import Policy
from socialrsi.experiments.socialexec_main.runtime.versions import Workspace
from reports.SocialExec_20261227.main.branches import Prefix
from ..ct_compare.inputs import panel, old, cohort
from ..ct_compare.playout import route
from .offline import export, pooled_diagnostic
from .study import require, load, dump, base_files, sha


def run():
    cases=panel()
    files=base_files()
    frozen=batch.selected("ct")
    inputs=[]
    for tag in ("primary","scope"):
        prior={r["key"]:r for r in pooled_diagnostic(tag)}
        for k,packet in cohort(tag).items():
            # Only branch assumptions enter the tool. Hold all actual returns back for scoring.
            scenarios=None
            if k in prior:
                scenarios=[dict(branches=b,assumptions="Pooled returns on other openings.")
                           for b in json.loads(prior[k]["assumed_branches"])]
            inputs.append((tag,k,packet,scenarios))

    def worker(items):
        with Policy("ct",files) as policy, Policy("ct",frozen) as continuation:
            for tag,k,packet,scenarios in items:
                data=packet["data"]
                obs=dict(state=data["view"],history=data["history"])
                program=data["program"]["move"]
                require(policy.propose(obs["state"],obs)==data["program"],"program drift")
                move,delta=program,None
                if scenarios:
                    actions=[program,data["draft"]["move"]]
                    command=dict(tool="CompareActions",actions=actions,scenarios=scenarios)
                    ws=Workspace("ct",files,{},comparison="expected_value")
                    try:
                        before=ws.file.version
                        result=ws.tool(command,policy,obs["state"],obs,[])
                        require(ws.file.version==before and not ws.modified,"tool edited the file")
                    finally:
                        ws.close()
                    values=result["valuation"]
                    delta=values["comparisons"][0]["delta_bounds"]
                    require(delta[0]==delta[1],"non-point diagnostic")
                    if delta[0]>0:
                        move=actions[1]
                    require([r["forecast"] for r in result["actions"]]==
                            [a["forecast"] for a in packet["evidence"]["actions"]],"forecast was overwritten")
                require(continuation.check(obs["state"],move) is None,"factual conflict")
                reference=old("program",k)
                require(reference["initial"]==sha(dump(frozen)),"wrong continuation")
                trace=episode.run(cases[k][0],agent=Prefix(reference,continuation,1,move))
                saved=load(route(k,move))["trace"]
                require(trace==saved,"native trajectory changed")
                yield dict(tag=tag,key=k,has_alternative=bool(scenarios),changed=move!=program,
                           estimated_delta=delta[0] if delta else None,score=trace["score"],
                           program=reference["score"],actual_delta=trace["score"]-reference["score"])

    def shard(items):
        return list(worker(items))
    with ThreadPoolExecutor(4) as pool:
        rows=[x for group in pool.map(shard,[inputs[i::4] for i in range(4)]) for x in group]
    require(len(rows)==83 and len({(r["tag"],r["key"]) for r in rows})==83,"incomplete probe")
    for tag in ("primary","scope"):
        runs=[r for r in rows if r["tag"]==tag]
        print(tag,"verified",len(runs),"choices",sum(r["changed"] for r in runs),
              "score delta",sum(r["actual_delta"] for r in runs))
    export("native_probe",sorted(rows,key=lambda r:(r["tag"],r["key"])))


if __name__=="__main__":
    run()
