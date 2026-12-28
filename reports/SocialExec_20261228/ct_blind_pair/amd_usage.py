"""Join AMD completion receipts to the official usage counters without storing account details."""
import argparse
from collections import Counter
from .amd import SITE,MODEL,client,require,load
from .score import export


def counts(items):
    pool=Counter()
    for r in items:
        if r.get("has_error") or MODEL.lower() not in str(r.get("requested_model")).lower():
            continue
        i,o,h=(r.get(k) for k in ("prompt_tokens","completion_tokens","reasoning_tokens"))
        if all(type(n) is int for n in (i,o,h)) and 0<=h<=o<=32768 and i+o==r.get("total_tokens"):
            pool[i,o,h]+=1
    return pool


def match(r,pool):
    u=r["usage"]
    i,h,out=(u[k] for k in ("input_tokens","reasoning_tokens","output_tokens"))
    # Earlier streamed records retained the larger of completion and total minus input.
    # Only accept an unambiguous match to actual provider rows, even in those cases.
    direct=(r.get("wire_counts") or {}).get("completion_tokens")
    candidates={direct} if direct is not None else {out,out-h}
    possible=[o for o in candidates if pool[i,o,h]>0]
    require(len(possible)==1,"missing or ambiguous AMD usage, check recent records")
    o=possible[0]
    pool[i,o,h]-=1
    return dict(input_tokens=i,output_tokens=o,reasoning_tokens=h,stored_output=out,
                extra_counted=out-o)


def verify(lane):
    data=[]
    for p in sorted((SITE/"receipts").glob("*/*/*/*.json")):
        r=load(p)
        if r.get("lane",1)==lane:
            data.append((p,r))
    require(data,"no local receipts")
    with client() as conn:
        reply=conn.get("usage",params={"include_recent":"true"},timeout=45)
        require(reply.status_code==200,"AMD usage unavailable")
        pool=counts(reply.json()["recent"])
    out=[]
    for p,r in data:
        order,group,uid,trial=p.relative_to(SITE/"receipts").parts
        require(group=="fresh" and MODEL.lower() in r["model"].lower(),"unexpected receipt")
        out.append(dict(uid=uid,order=order,trial=p.stem,finish=r["finish"],
                        streamed="wire_sha" in r,**match(r,pool)))
    export("amd_usage_"+str(lane),out)
    print("AMD matched receipts",len(out),{k:sum(r[k] for r in out) for k in
          ("input_tokens","output_tokens","reasoning_tokens","extra_counted")})


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--lane",choices=(1,2),type=int,required=True)
    verify(parser.parse_args().lane)
