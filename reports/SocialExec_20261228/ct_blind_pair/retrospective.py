"""Scorer-only diagnostic. Never imported by pair construction or inference."""
from statistics import fmean
from .score import HERE, NAMES, SOURCES, choose, export, native, read, require


def diagnostic(rows):
    by_tag={t:read(t) for t in SOURCES}
    for row in rows:
        key,tag=row["key"],row["sample"]
        a,b=(float(row[s]) for s in NAMES)
        pick="program"
        gap=None
        if row["uid"]:
            req=by_tag[tag][key]["request"]
            actual=[None if row[n+"_actual"]=="" else int(row[n+"_actual"]) for n in NAMES]
            gap,pick=choose(req,actual)
        else:
            require(a==b,"unpaired result")
        # This compares two distinct hypothetical information sets, never a live choice.
        score=float(row[pick])
        yield dict(sample=tag,key=key,opening=row["opening"],program=a,draft=b,
                   separate=float(row["separate"]),reply_value_delta=gap,reply_choice=pick,
                   known_immediate_reply=score,best_final=max(a,b),remaining_gap=max(a,b)-score,
                   program_reply=row["program_reply"],draft_reply=row["draft_reply"])


if __name__=="__main__":
    cases=list(diagnostic(native.rows(HERE/"offline_games.csv")))
    export("retrospective_games",cases)
    summaries=[]
    for tag in (*SOURCES,"value_primary_both","value_scope_both"):
        tags={tag} if not tag.endswith("_both") else {tag[:-5],tag[:-5]+"_repeat"}
        part=[r for r in cases if r["sample"] in tags]
        scores={name:fmean(r[name] for r in part) for name in
                ("program","draft","separate","known_immediate_reply","best_final","remaining_gap")}
        summary=dict(sample=tag,**scores,suboptimal=sum(x["remaining_gap"]>0 for x in part),
                     total_cases=len(part))
        summaries.append(summary)
        print(tag,*(round(q,3) for q in scores.values()),summary["suboptimal"])
    export("retrospective_summary",summaries)
