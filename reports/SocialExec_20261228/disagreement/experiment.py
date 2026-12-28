"""Reconstruct saved disagreement cohorts. The intervention protocol is archived in debd350."""
from pathlib import Path

from socialrsi.experiments.socialexec_main import native
from ..shadow import inputs
from ..shadow.inputs import dump, load, require, sha

ROOT = Path("runs/socialexec_disagreement_20261228")
HERE = Path(__file__).resolve().parent


def observed(key, old, index):
    start = load(inputs.ROOT/"prompted"/(key+".json"))
    require(start["first"]==index+1 and start["opening"]==old["opening"],"unmatched handoff")
    if not start["steps"][0]["observing_preview"]:
        return None
    path = old["turns"][:index]+start["steps"]
    cut = len(path)
    if path[-1]["observing_preview"]:
        extra = load(inputs.ROOT/"extended"/(key+".json"))
        require(extra["prefix"]==sha(dump(start)),"wrong follow-up")
        path += extra["steps"]
    return path, cut


def panel(items):
    """Eight observed disagreements. Add the first automatic disagreement per other opening."""
    jobs = [("observed",r["key"],int(r["turn"])) for r in native.rows(inputs.HERE/"observed_moves.csv")
            if r["different"]=="True" and r["review"]=="False"]
    seen = {items[k][1]["opening"] for _,k,_ in jobs}
    require(len(jobs)==8 and len(seen)==4,"unexpected natural cohort")
    for key,(_,old,index) in items.items():
        if old["opening"] in seen:
            continue
        trace = load(inputs.ROOT/"follow"/(key+".json"))["trace"]
        for r in trace:
            t = r["turn"]
            s = old["turns"][t-1]
            if (r["changed"] and t>index+1 and not s["reasons"] and not s["requests"] and
                    s["program"] and s["move"]==s["initial_suggestion"] and
                    all(x["version"]==old["turns"][0]["version"] for x in old["turns"][:t])):
                jobs.append(("replay",key,t))
                seen.add(old["opening"])
                break
    return jobs
