"""Post-hoc diagnostic. Replace exactly one selected split method at a time."""
import ast
import csv
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from itertools import product
from statistics import mean
import sys

from socialrsi.experiments.socialexec_loop import ledger, plan
from socialrsi.experiments.socialexec_loop.plan import require, sha
from socialrsi.experiments.socialexec_study.statistics import clustered
from ..factorial.fresh import freeze
from .audit import save, replay
from .generate import HERE, PARTS, ROOT
from .run import settings, extra, opening, fixed, play, probe, read


def methods(source):
    tree=ast.parse(source)
    items={f.name:ast.get_source_segment(source,f,padded=True) for f in tree.body[0].body}
    require(set(items)==set(PARTS),"different method set")
    return items


def hybrids(recipient,donor):
    left,right=methods(recipient),methods(donor)
    result={}
    for part in PARTS:
        pieces=dict(left)
        pieces[part]=right[part]
        code="class Candidate(Program):\n"+"\n\n".join(pieces[p] for p in PARTS)+"\n"
        require(methods(code)==pieces,"unexpected code change")
        result[part]=code
    return result


def team_copies(programs):
    """Diagnostic edits only. A partner's visible copy is still in play for the team."""
    replacements = {
        "joint": ("rem_after = total - disc - partner - 1", "rem_after = total - disc - 1"),
        "split": ("        for h in v['partner_hand']:\n"
                  "            if h['color'] == color and h['rank'] == rank:\n"
                  "                used += 1\n", ""),
    }
    result = {}
    for arm, (before, after) in replacements.items():
        source = programs[arm]
        require(source.count(before)==1 and before in methods(source)["value"], "edited source changed")
        result[arm] = source.replace(before, after)
        wanted = methods(source)
        wanted["value"] = wanted["value"].replace(before, after)
        require(methods(result[arm])==wanted, "unexpected counterfactual edit")
    return result


def main(mode="swap"):
    plan.check_images(benchmarks=("hanabi",))
    original,base=settings()
    jobs=extra(original)
    with closing(ledger.open_db(ROOT,True)) as db:
        programs=fixed(db)
    recipient, donor = ("joint", "split") if mode=="reverse" else ("split", "joint")
    variants=team_copies(programs) if mode=="copies" else hybrids(programs[recipient],programs[donor])
    references={p:p if mode=="copies" else recipient for p in variants}
    for part,code in variants.items():
        checks=probe(next(iter(jobs.values())).data,base,references[part],code)
        require(len(checks)==4 and set(checks.values())=={"ok"},"hybrid failed "+part)
    data=read(ROOT/"new.json")
    work=[(k,p) for k in jobs for p in variants]
    def one(task):
        k,p=task
        return play(jobs[k],base,references[p],variants[p],data[k]["guarded"],opening)
    record={}
    with ThreadPoolExecutor(max_workers=5) as pool:
        for i,((k,p),r) in enumerate(zip(work,pool.map(one,work),strict=True),1):
            record.setdefault(k,{})[p]=r
            if i%18==0:
                print("played",i,flush=True)
    freeze(ROOT/(mode+".json"),dict(code={p:sha(c) for p,c in variants.items()},records=record))
    def audit(task):
        k,p=task
        a=replay(jobs[k],references[p],record[k][p],opening)
        a["method"]="team_"+p if mode=="copies" else "replace_"+p
        ref=data[k][references[p]]["score"]
        a.update(reference=ref,delta=a["score"]-ref)
        return a
    with ThreadPoolExecutor(max_workers=4) as pool:
        rows=list(pool.map(audit,work))
    save(mode,rows)
    for p in variants:
        subset=[r for r in rows if r["method"]==("team_" if mode=="copies" else "replace_")+p]
        deltas=[r["delta"] for r in subset]
        est=clustered([(r["deck"],r["delta"]) for r in subset])
        print(p,"score",mean(r["score"] for r in subset),"change",est["mean"],
              est["bootstrap95"],[sum(x>0 for x in deltas),deltas.count(0),sum(x<0 for x in deltas)])


def effects():
    """Average over the four backgrounds within each game before resampling decks."""
    scores = {}
    decks = {}
    for stage, default in (("new", None), ("swap", "S"), ("reverse", "J")):
        with (HERE / (stage + ".csv")).open(encoding="utf-8-sig") as src:
            for row in csv.DictReader(src):
                if default is None:
                    if row["method"] not in ("split","joint"):
                        continue
                    key = row["method"][0].upper() * 3
                else:
                    other = "J" if default == "S" else "S"
                    part = row["method"].removeprefix("replace_")
                    require(part in PARTS, "unknown replacement")
                    key = "".join(other if p == part else default for p in PARTS)
                k = row["id"]
                require(decks.setdefault(k, row["deck"]) == row["deck"], "changed deck")
                game = scores.setdefault(k, {})
                require(key not in game, "duplicate result")
                game[key] = float(row["score"])
                if default:
                    require(float(row["reference"]) == game[default * 3], "wrong recipient")
    require(len(scores) == 24 and all(len(g) == 8 for g in scores.values()), "incomplete comparisons")
    rows = []
    for i, part in enumerate(PARTS):
        per_game = {k: [] for k in scores}
        def report(context, values):
            diff = list(values.values())
            stat = clustered([(decks[k], d) for k, d in values.items()])
            lo, hi = stat["bootstrap95"]
            rows.append(dict(part=part, background=context, games=len(values), decks=stat["openings"],
                             split_minus_joint=stat["mean"], lower=lo, upper=hi,
                             wins=sum(d > 0 for d in diff), ties=diff.count(0), losses=sum(d < 0 for d in diff)))
        for pair in product("SJ", repeat=2):
            key = "".join(pair[:i]) + "*" + "".join(pair[i:])
            diff = {k: g[key.replace("*","S")] - g[key.replace("*","J")] for k, g in scores.items()}
            report(key, diff)
            for k, d in diff.items():
                per_game[k].append(d)
        report("average", {k: mean(v) for k, v in per_game.items()})
        print(part, rows[-1])
    save("effects", rows)


if __name__=="__main__":
    require(sys.argv[1:] in ([],["reverse"],["effects"],["copies"]), "optional argument: reverse, effects or copies")
    if sys.argv[1:] == ["effects"]:
        effects()
    else:
        main(sys.argv[1] if sys.argv[1:] else "swap")
