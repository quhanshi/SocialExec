"""Report the registered decision rule, all attempted batches and the script-only diagnostic."""
import argparse
from collections import defaultdict
import csv
from math import fsum
from statistics import mean

from reports.SocialExec_20261220.p60.verify import write
from reports.SocialExec_20261220.p62.analyze import FIELDS

from .evaluate import ORDER
from .run import BASE, HERE, SIZES, STUDY, arm_for, check, p, read, sha256_file
from .scoring import compare, passed, summarize
from .verify import CACHE, verified


def table(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def earlier():
    """Latest matched earlier runs. Do not pool targeted repeats or extra RHS roles."""
    lookup = {}
    for g in table(HERE.parent/"p61"/"SD2"/"games.csv"):
        if g["game"]=="hanabi" and g["arm"] in ("A","SD"):
            lookup[g["pair"],g["arm"]] = ("P61",g["opening"],float(g["score"]))
    for g in table(HERE.parent/"p62"/"pairs.csv"):
        if g["group"] not in ("ct_repeat","ct_dev","rhs_repeat","rhs_new","hanabi_dev"):
            continue
        for k,a in (("text","A"),("r17","SD")):
            check((g["pair"],a) not in lookup, "Duplicate historical comparison")
            lookup[g["pair"],a] = ("P62",g["opening"],float(g[k]))
    return lookup


def additions(row, prior, script):
    p = row["pair"]
    source, op, left = prior[p,"A"]
    source2, op2, right = prior[p,"SD"]
    check(source==source2 and op==op2==row["opening"] and script[p]["batch"]==row["batch"],
          "Historical opening changed")
    alone = float(script[p]["score"])
    return dict(script=alone, vs_script=row["candidate"]-alone, earlier=source,
                earlier_text=left, earlier_r17=right, vs_earlier_text=row["candidate"]-left,
                vs_earlier_r17=row["candidate"]-right)


def grouped(steps, by):
    grouped_rows = defaultdict(list)
    for r in steps:
        grouped_rows[tuple(r[k] for k in by)].append(r)
    for key, sub in sorted(grouped_rows.items()):
        yield dict(zip(by,key,strict=True)), sub


def invoice(name):
    for b in SIZES:
        root = STUDY / name / b
        if not (root/"progress.json").exists():
            continue
        data = verified(name,b)
        games = [r["game"] for r in data["records"]]
        status = read(root/"progress.json")
        usage = status["usage"]
        totals = {k:sum(x[k] for x in games) for k in FIELDS}
        check(totals["requests"] == usage["requests"] and
              totals["physical_tokens"] == usage["input_tokens"]+usage["output_tokens"], "Ledger drift")
        yield dict(version=name,batch=b,episodes=len(games),**totals,
                   input_tokens=usage["input_tokens"],output_tokens=usage["output_tokens"],
                   usd=usage["accounted_usd"],resumed_games=data["resumed"].get("episodes",0),
                   prefix_decisions=data["resumed"].get("turns",0),
                   other_spend=data["resumed"].get("other_spend","0.00"),
                   policy=data["inputs"]["policy_sha256"], episodes_sha256=data["inputs"]["episodes_sha256"],
                   requests_sha256=data["inputs"]["requests_sha256"])


def decisions(name,batch):
    for item in verified(name,batch)["records"]:
        for step in item["decisions"]:
            yield dict(**{k:step[k] for k in ("batch","item","seat","other","decision","mechanism",
                            "candidate","draft","submitted","draft_matches","follows","trigger","shown",
                            "changed","review","model_calls","tools","bash","domain_calls","token")})


def branch_summary(name, batch, records, script):
    data = read(CACHE/name/"alternatives"/(batch+".json"))
    check(data["inputs"] == dict(**verified(name,batch)["inputs"],probe=sha256_file(HERE/"probe.py")),
          "Stale branch analysis")
    divergences, revisions = data["departures"], data["review_branches"]
    steps = [r for x in records for r in x["decisions"]]
    check(sum(not s["follows"] for s in steps) == len(divergences) and
          sum(s["changed"] for s in steps) == len(revisions), "Missing alternatives")
    for x in records:
        g = x["game"]
        initial = float(script[g["pair"]]["score"])
        diff = fsum(y["delta"] for y in divergences if y["pair"]==g["pair"])
        check(g["score"]==initial+diff,"Different direct rollout")
    roots = STUDY/name/batch
    hints = preview = other = 0
    for row in p.read_jsonl(roots/"episodes.jsonl"):
        for turn in read(roots/row["trace"])["turns"]:
            orig = turn["audit"]
            review = orig["decision_review"]
            if review["changed"]:
                quote = review["evidence"]
                check(8 <= len(quote) <= 180, "Missing source excerpt")
                if quote in orig["workspace_hint"]:
                    hints += 1
                elif quote in (orig.get("hanabi_evidence") or {}).get("text",""):
                    preview += 1
                else:
                    other += 1
    deltas = [x["delta"] for x in revisions]
    check(hints+preview+other == len(revisions), "Incomplete quote accounting")
    return dict(batch=batch,turns=len(steps),draft_matches=sum(s["draft_matches"] for s in steps),
                final_matches=sum(s["follows"] for s in steps),departures=len(divergences),
                vs_script_total=fsum(y["delta"] for y in divergences),
                reviews=sum(s["shown"] for s in steps),changes=len(revisions),cited_hint=hints,
                cited_card_preview=preview, cited_other=other,
                local_rhs_delta=(sum(x["local_after"]-x["local_draft"] for x in revisions)
                                 if batch.endswith("_rhs") else None),
                review_end_mean=mean(deltas) if deltas else None,review_better=sum(x>0 for x in deltas),
                review_tied=deltas.count(0),review_worse=sum(x<0 for x in deltas))


def cooperation(records):
    for x in records:
        team, = x["extra"]
        steps = x["detail"]
        plays = [d for d in steps if d["action"]=="PLAY"]
        risks = [d for d in plays if d["playable"]<1]
        guaranteed = len(plays)-len(risks)
        check(guaranteed+sum(not d["lost_life"] for d in risks) == team["own_points"],"Play accounting")
        yield {**team, "guaranteed":guaranteed, "missed_certain":sum(d["certain_unplayed"] for d in steps),
               "risk_plays":len(risks), "failed_risks":sum(d["lost_life"] for d in risks),
               "critical_discards":sum(d["critical_loss"] for d in steps if d["action"]=="DISCARD"),
               "impossible_plays":sum(d["impossible"] for d in plays)}


def analyze(name):
    check(arm_for(name)=="SD", "Expected a candidate")
    folder = HERE/name
    prior = earlier()
    script = {r["pair"]:r for r in table(folder/"script.csv")}
    check(len(script)==sum(SIZES.values()), "Missing direct rollouts")
    groups, pairs, exclusions, parts, steps, results, branches = [], [], [], [], [], [], []
    for b in ORDER:
        if not (STUDY/name/b/"progress.json").exists():
            break
        check(all(g["lead"] for g in groups), "An earlier comparison failed")
        g, rows, omitted = compare(name,b)
        for row in rows:
            check(script[row["pair"]]["policy"] == g["policy"], "Mismatched script")
            row.update(additions(row,prior,script))
        for k in ("script","vs_script","earlier_text","earlier_r17","vs_earlier_text","vs_earlier_r17"):
            g[k] = mean(r[k] for r in rows)
        groups.append(g)
        pairs.extend(rows)
        exclusions.extend(omitted)
        steps.extend(decisions(name,b))
        for who in (BASE,name):
            records = verified(who,b)["records"]
            if who == name:
                branches.append(branch_summary(name,b,records,script))
            results.extend(records)
        for field in ("seat","other"):
            for key, subset in grouped(rows,[field]):
                sub, _ = summarize(subset)
                parts.append(dict(by=field,value=key[field],**sub))
    check(groups and (passed(groups) or not groups[-1]["lead"]), "Incomplete candidate")
    check({b for b in SIZES if (STUDY/name/b/"progress.json").exists()} == {g["batch"] for g in groups},
          "Extra attempt after a failed group")
    for file, rows in (("summary",groups), ("pairs",pairs), ("omit",exclusions), ("subgroups",parts),
                       ("decisions",steps), ("branches",branches), ("games",[r["game"] for r in results])):
        write(folder/(file+".csv"),rows)

    actions = []
    for key,rows in grouped(steps,["batch","mechanism"]):
        actions.append(dict(**key, decisions=len(rows), **{k:sum(s[k] for s in rows)
                            for k in ("draft_matches","follows","shown","changed","bash","domain_calls")}))
    write(folder/"mechanisms.csv",actions)
    for game in ("ct","rhs","hanabi"):
        selected = [r for r in results if r["game"]["game"] == game]
        if selected:
            write(folder/(game+"_moves.csv"),[x for r in selected for x in r["detail"]])
            if game=="hanabi":
                write(folder/"hanabi_team.csv",list(cooperation(selected)))
    print(name, len(pairs), "pairs", "passed", passed(groups))
    for g in groups:
        print(g["batch"],*[round(g[k],3) for k in ("text","candidate","delta","omit_min","omit_max","script")])
    return groups


def all_versions(names):
    check(len(names)==len(set(names)) and set(names) == {p.name for p in STUDY.glob("v[0-9]*")
          if p.is_dir() and any(p.glob("*/progress.json"))}, "Do not omit paid candidates")
    groups = [row for name in names for row in analyze(name)]
    write(HERE/"versions.csv",groups)
    rows = [r for who in (BASE,*names) for r in invoice(who)]
    write(HERE/"ledger.csv", rows)
    for who in (BASE,*names):
        paid = [r for r in rows if r["version"]==who]
        print(who,sum(r["episodes"] for r in paid),"games",sum(r["requests"] for r in paid),
              "requests",round(fsum(r["usd"] for r in paid),6),"USD")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("names",nargs="+")
    all_versions(cli.parse_args().names)
