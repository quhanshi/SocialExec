"""Frozen AMD subset at user stop. No credentials, network calls, or imputed actions."""
from collections import Counter
from statistics import fmean
from . import amd, score, study
from .pairs import HERE, NAMES, ORDERS, frozen, load, sha, dump, read, native, require


def main():
    goals = read("fresh")
    games = {r["uid"]: r for r in native.rows(HERE/"main_results_games.csv") if r["uid"]}
    records, inventory, used = [], [], set()
    per_pair = {}
    def reply(label,turn,msg):
        path = amd.SITE/"receipts"/(label+".json")
        raw = load(path)
        body = amd.payload(msg)
        require(raw["body_sha"]==sha(dump(body)) and amd.MODEL.lower() in raw["model"].lower(),
                "wrong AMD payload or model")
        if "wire_sha" in raw:
            require(raw["wire_sha"]==sha(dump(amd.streaming_body(body))),"wrong streaming parameters")
        used.add(path)
        return raw["answer"]

    for pair in frozen()[0]:
        if pair["group"]!="fresh":
            continue
        uid, key = pair["uid"], pair["key"]
        r = games[uid]
        require(r["key"]==key,"pair id changed")
        req = goals[key]["request"]
        actual = [int(r[n+"_actual"]) if r[n+"_actual"] else None for n in NAMES]
        scores = {n:float(r[n]) for n in NAMES}
        qs = {}
        for order in ORDERS:
            file = amd.route(pair,order)
            if file.exists():
                verified = study.one(reply,pair,order)
                require(verified==load(file),"estimate replay mismatch")
                qs[order] = verified["forecasts"]
        group = ("missing","single","paired")[len(qs)]
        inventory.append(dict(key=key,uid=uid,group=group,first="first" in qs,swap="swap" in qs))
        if not qs:
            continue
        if group=="paired":
            qs["average"] = score.mean_pair(qs["first"],qs["swap"])
        def saved(method):
            return [float(r[method+"_"+n+"_p"]) if r[method+"_"+n+"_p"] else None for n in NAMES]
        def append(model,order,probs):
            delta,choice=score.choose(req,probs)
            events,brier,rank=score.metrics(probs,actual)
            if model!="AMD":
                baseline="separate" if model=="separate" else order
                require(choice==r[baseline+"_choice"] and scores[choice]==float(r[baseline]),"baseline mismatch")
            records.append(dict(group=group,key=key,uid=uid,opening=r["opening"],order=order,
                model=model,program_p=probs[0],draft_p=probs[1],events=events,rank=rank,brier=brier,
                choice=choice,margin=delta,score=scores[choice],over_program=scores[choice]-scores["program"],
                over_separate=scores[choice]-float(r["separate"])))
        for order,probs in qs.items():
            if order!="average":
                body=load(amd.route(pair,order))["attempts"][0]
                require(body["prompt"]==sha(dump(study.messages(pair,order))),"changed original message")
            append("AMD",order,probs)
            append("DeepSeek",order,saved(order))
        append("separate","prior",saved("separate"))
        if group=="paired":
            per_pair[key]=scores["program"]
    require(Counter(x["group"] for x in inventory)==dict(paired=7,single=5,missing=7),"cutoff changed")
    paths=set((amd.SITE/"receipts").glob("*/*/*/*.json"))
    require(len(paths)==24 and all(load(f)["finish"]=="length" and not load(f)["answer"] for f in paths-used),
            "unaccounted response")
    summary=[]
    for g in ("paired","single"):
        for m,orders in (("separate",["prior"]),("DeepSeek",[*ORDERS,"average"]),("AMD",[*ORDERS,"average"])):
            for o in orders:
                part=[r for r in records if r["group"]==g and r["model"]==m and r["order"]==o]
                if not part:
                    continue
                diff=[r["over_separate"] for r in part]
                summary.append(dict(group=g,model=m,order=o,pairs=len(part),
                    mean=fmean(r["score"] for r in part),brier=fmean(r["brier"] for r in part),
                    pooled_change=sum(diff),wins=sum(y>0 for y in diff),losses=sum(y<0 for y in diff),
                    right=sum(r["rank"]=="right" for r in part),rank_cases=sum(r["rank"]!=None for r in part)))
    for title,rows in (("coverage",inventory),("decisions",records),("summary",summary)):
        score.export("amd_partial_"+title,rows)
    print("verified",len(paths),"receipts",len(used),"in accepted chains",len(records),"scored rows")
    print("paired program",fmean(per_pair.values()),"boards",len({r["opening"] for r in records if r["group"]=="paired"}))


if __name__=="__main__":
    main()
