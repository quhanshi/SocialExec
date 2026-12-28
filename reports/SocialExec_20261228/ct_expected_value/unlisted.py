"""Post-hoc only: does the same valuation distinguish good and bad unlisted actions?"""
import argparse
from math import isclose

from ..ct_compare.inputs import gain, panel
from .offline import HERE, export
from .study import Policy, ROOT, ac, native, load, packets, require, dump


def audit(tag,events,policy,cases):
    info=packets(tag)
    for r in events:
        if r["source"]!="other" or r["tag"]!=tag:
            continue
        key,arm=r["key"],r["arm"]
        packet=info[key]
        view=packet["data"]["view"]
        obs=dict(state=view,history=packet["data"]["history"])
        program=packet["data"]["program"]["move"]
        submitted=load(ROOT/"choices"/tag/arm/(key+".json"))["move"]
        require(all(submitted!=a["move"] for a in packet["evidence"]["actions"]),"already valued")
        # No real response or reward is passed to the generated method.
        report=ac.compare(policy,view,obs,[program,submitted],mode="expected_value")
        a,b=[v["expected"] for v in report["valuation"]["values"]]
        original=packet["evidence"]["valuation"]
        require(isclose(a,original.get("if_assumed",original)["values"][0]["expected"],abs_tol=1e-8),
                "original estimate changed")
        with native.opening(cases[key][0]) as (_,state):
            immediate=gain(state,view,submitted)
        branch=report["actions"][1]["branches"][0]
        require(r["alias"]=="False" and branch["gain"]==immediate
                and branch["cost"]==(2 if r["action"]=="propose" else 1),"unverified payoff")
        yield dict(tag=tag,key=key,arm=arm,action=dump(submitted),program_estimate=a,
                   unlisted_estimate=b,estimated_delta=b-a,actual_delta=float(r["vs_program"]),
                   below_program=b<a-1e-8,above_program=b>a+1e-8)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--repeat",action="store_true")
    args=p.parse_args()
    suffix="_repeat" if args.repeat else ""
    events=native.rows(HERE/("events"+suffix+".csv"))
    cases=panel()
    files=native.read(ROOT/f"workspace{load(ROOT/'ready.json')['attempt']}")
    rows=[]
    with Policy("ct",files) as policy:
        policy.selftest()
        for sample in ("primary","scope"):
            group=list(audit(sample+suffix,events,policy,cases))
            rows.extend(group)
            print(sample,"unlisted",len(group),"lower",sum(r["below_program"] for r in group),
                  "higher",sum(r["above_program"] for r in group),
                  "real gains ranked lower",sum(max(0,r["actual_delta"]) for r in group if r["below_program"]),
                  "real losses ranked lower",-sum(min(0,r["actual_delta"]) for r in group if r["below_program"]))
    export("unlisted"+suffix,rows)
