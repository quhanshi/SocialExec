"""Describe actual line execution and changes using only recorded public evidence."""
import ast
from collections import Counter
import csv
import json
import zlib
from .revise import ROOT,HERE,require,dump
from .evidence import save
from .offline import modules


def rows(file):
    with (HERE/file).open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def characterize(v,action):
    kind=action["action_type"]
    if kind in ("REVEAL_COLOR","REVEAL_RANK"):
        key=kind.removeprefix("REVEAL_").lower()
        value=action[key]
        affected=0
        for partner,info in zip(v["partner_hand"],v["partner_card_knowledge"],strict=True):
            prior=info["plausible_"+key+"s"]
            require(partner[key] in prior,"knowledge mismatch")
            after=[x for x in prior if (x==value)==(partner[key]==value)]
            affected+=len(prior)-len(after)
        return "narrows_hint" if affected else "unchanged_hint"
    if kind=="PLAY":
        k=v["own_card_knowledge"][action["card_index"]]
        options=[v["fireworks"][c]==r for c in k["plausible_colors"] for r in k["plausible_ranks"]]
        require(options,"no possible card")
        return "safe_play" if all(options) else "uncertain_play" if any(options) else "impossible_play"
    return "discard"


def last_copy(v,action):
    if action["action_type"]!="DISCARD":
        return None
    k=v["own_card_knowledge"][action["card_index"]]
    cs,rs=k["plausible_colors"],k["plausible_ranks"]
    if len(cs)!=1 or len(rs)!=1:
        return None
    col,r=cs[0],rs[0]
    progress=v["fireworks"][col]
    if r<progress:
        return None
    discarded=Counter(c["rank"] for c in v["discard_pile"] if c["color"]==col)
    copies=v["rank_copies"]
    if any(discarded[j]>=copies[j] for j in range(progress,r)) or discarded[r]!=copies[r]-1:
        return None
    return dict(color=col,rank=r,printed_rank=r+1,progress=progress,rank_count=copies[r],
                already_discarded=discarded[r],same_color_discards=dump(sorted(discarded.elements())))


def run():
    comparisons=rows("decisions.csv")
    summary=rows("summary.csv")
    coverage,critical,deltas=[],[],[]
    for r in rows("usage.csv"):
        label=r["name"]
        if r["status"]!="accepted":
            continue
        key=label.replace("/","_")
        program=(HERE/r["source"]).read_text(encoding="utf8")
        prefix=modules(program)["generated"]
        offset=prefix[:prefix.index(program)].count("\n")
        data=json.loads((ROOT/"measured"/(key+"_new.json")).read_bytes())
        entries=[x for x in comparisons if x["name"]==label]
        inputs=json.loads(zlib.decompress((ROOT/"inputs"/(key+".z")).read_bytes()))
        views=[v for group in inputs for v,_ in group]
        counts=Counter()
        for arm in ("old","new"):
            for kind in ("narrows_hint","unchanged_hint","safe_play","uncertain_play","impossible_play","discard"):
                counts[arm+"_"+kind]=0
        for row,v,f in zip(entries,views,data["records"],strict=True):
            old=json.loads(row["old"])
            if not row["new"]:
                continue
            new=json.loads(row["new"])
            require(new==f["move"],"mismatched action")
            counts["old_misfires"]+=int(row["old_misfire"])
            counts["repeated_misfires"]+=int(row["old_misfire"])*(old==new)
            for which,a in (("old",old),("new",new)):
                counts[which+"_"+characterize(v,a)]+=1
                detail=last_copy(v,a)
                counts[which+"_known_last"]+=int(detail is not None)
                if detail and old!=new:
                    critical.append(dict(name=label,case=row["case"],turn=row["turn"],version=which,old=row["old"],
                                         new=row["new"],**detail,view_hash=row["hash"]))
            if old!=new:
                counts["changed"]+=1
                counts[old["action_type"]+"->"+new["action_type"]]+=1
        lines=[{i-offset for i in f["lines"]} for f in data["records"]]
        for fn in ast.parse(program).body[0].body:
            if not isinstance(fn,ast.FunctionDef) or fn.name=="selftest":
                continue
            hit=[bool(s.intersection(range(fn.lineno+1,fn.end_lineno+1))) for s in lines]
            if fn.lineno==fn.end_lineno:
                hit=[fn.lineno in s for s in lines]
            coverage.append(dict(name=label,method=fn.name,line=fn.lineno,steps_executed=sum(hit),steps=len(lines)))
        deltas.append(dict(name=label,**counts))
        print(label,dict(counts))
    save("coverage",coverage)
    save("changes",deltas)
    save("known_last",critical)
    print("known last changed",len(critical))
    print("new programs",sum(r["status"]=="accepted" for r in summary))
    print({k:sum(int(r[k] or 0) for r in summary) for k in ("original","valid","changed","different_type")})


if __name__=="__main__":
    run()
