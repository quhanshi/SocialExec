"""Score discarded cards after they become public, without running a policy or model."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
import json

from socialrsi.adapters.benchmarks.hanabi.adapter import _is_critical_discard
from socialrsi.experiments.socialexec_loop import plan
from socialrsi.experiments.socialexec_loop.plan import require
from .panel import panel,SCREEN,TEST
from .risk import MAIN,ROOT
from .fallback import pure
from .hints import diagnostic
from .analyse import save


def check(job,name,record,*,opening=None):
    counts=Counter(dict.fromkeys(("marked","marked_with_alternative","playable","marked_playable",
                                  "critical","marked_critical","obsolete"),0))
    def discard(view,move,card):
        i=move["card_index"]
        hand=view["own_card_knowledge"]
        def marked(entry):
            return entry.get("rank") is not None or entry.get("color") is not None
        known=marked(hand[i])
        unmarked=[a["card_index"] for a in view["legal_moves"]
                  if a["action_type"]=="DISCARD" and not marked(hand[a["card_index"]])]
        if name in ("protect","protect_oldest"):
            require(not unmarked or not known,"discarded a protected card")
        if name in ("oldest","protect_oldest"):
            require(i==(min(unmarked) if name=="protect_oldest" and unmarked else 0),"chronology error")
        stack=view["fireworks"][card["color"]]
        ready=stack==card["rank"]
        critical=_is_critical_discard(card,view["fireworks"],view["discard_pile"])
        counts["marked"]+=known
        counts["marked_with_alternative"]+=known and bool(unmarked)
        counts["playable"]+=ready
        counts["marked_playable"]+=known and ready
        counts["critical"]+=critical
        counts["marked_critical"]+=known and critical
        counts["obsolete"]+=card["rank"]<stack
    d=diagnostic(job,name,record,discard=discard,opening=opening)
    life_loss=record.get("aux",record.get("auxiliary"))["life_exhausted"]
    require(d["discards"]>=counts["playable"]+counts["obsolete"],"invalid discard counts")
    return dict(**d,partner_score=None if life_loss else d["score"]-d["success"],deck=job.spec["base_unit"],
                sample="fresh" if opening else ("main" if job.scenario in TEST else "supplement"),**counts)


def run():
    plan.check_images(benchmarks=("hanabi",))
    jobs=panel()
    ids=sorted(set(jobs)-set(SCREEN))
    pure_records=pure()
    variants={"guarded":json.loads((MAIN/"fallback.json").read_text(encoding="utf8"))["records"],
              "p80":{k:pure_records["P80/"+k] for k in ids}}
    variants.update(json.loads((ROOT/"ranking.json").read_text(encoding="utf8")))
    variants.update(json.loads((ROOT/"simple.json").read_text(encoding="utf8")))
    require(all(set(v)==set(ids) for v in variants.values()),"unequal panels")
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows=[]
        for name,records in variants.items():
            subset=list(pool.map(lambda k:check(jobs[k],name,records[k]),ids))
            print(name,{f:sum(r[f] for r in subset) for f in
                  ("score","success","discards","marked","marked_with_alternative","playable",
                   "marked_playable","critical","marked_critical","obsolete")},flush=True)
            rows.extend(subset)
    save("discard_audit.csv",rows)


if __name__=="__main__":
    run()
