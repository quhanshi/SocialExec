"""Join native P40 trajectories to the four archived arms by opening, never by future moves."""
import argparse
import json

from reports.SocialExec_20261220.audit import csv_report
from reports.SocialExec_20261220.p39 import analyze as previous
from .run import ARM, ALIAS, HERE, SEEDS, prior, run_dir, check, check_pair, read, sha256_file, verify_files

ROSTER=(*previous.ROSTER,ALIAS)
PAIR=ROSTER[-2:]


def analyze(seed):
    root=run_dir(seed)
    verify_files(root)
    m,data=previous.stats.load(root)
    check_pair(seed,m)
    now,old=previous.verified(root),previous.verified(prior.run_dir(seed))
    reference,rows=previous.analyze(seed,publish=False)
    check(set(now)==set(old) and m["arms"]==[ARM] and len(data)==len(now)==2,"paired cohort")
    old_m,before=previous.stats.load(prior.run_dir(seed))
    check(m["budget"]==old_m["budget"],"budgets")
    windows=[]
    for pair in reference["cases"]:
        case=pair["case"]
        signature,opening,block=data[case,ALIAS]
        check((signature,opening)==before[case,prior.ALIAS][:2] and len(block)==4,"different opening")
        for r in block:
            r.update(case=case)
        trace=now[case]
        previous.inspect_window(trace,block,opening,compact_arms=PAIR)
        same,matching_actions=[],[]
        for current,archived in zip(trace["turns"],old[case]["turns"],strict=True):
            if current["visible_sha256"]==archived["visible_sha256"]:
                same.append(current["turn_idx"])
                check(current["outcome"]["opponent_choice"]==archived["outcome"]["opponent_choice"],
                      "simultaneous response on shared history")
            if current["outcome"]["choice"]==archived["outcome"]["choice"]:
                matching_actions.append(current["turn_idx"])
        check(same[0]==13 and trace["turns"][0]["first"]["user"]==old[case]["turns"][0]["first"]["user"],
              "RHS history mismatch")
        windows.append({**pair,ALIAS:previous.counts(block),"same_views_as_v43":same,
                        "same_actions_as_v43":matching_actions})
        rows.extend(block)
    totals={arm:previous.counts([r for r in rows if r["arm"]==arm]) for arm in ROSTER}
    usage=read(root/"progress.json")["usage"]
    check(all(usage[k]==totals[ALIAS][k] for k in ("input_tokens","output_tokens","reasoning_tokens"))
          and usage["requests"]==totals[ALIAS]["model_calls"] and not usage["failed_requests"],"request totals")
    summary=dict(seed=seed,cases=windows,totals=totals,digest=sha256_file(root/"frozen_manifest.json"),
                 unpriced=usage["unpriced_requests"],seconds=sum(t["elapsed_s"] for t in now.values()))
    dest=HERE/seed
    dest.mkdir(exist_ok=True)
    (dest/"summary.json").write_text(json.dumps(summary,indent=2)+"\n",encoding="utf-8")
    csv_report(dest/"turns.csv",[{k:r.get(k) for k in previous.FIELDS} for r in rows])
    for w in windows:
        print(seed,w["opponent"],[(x,w[x]["hits"],w[x]["model_calls"],w[x]["tokens"]) for x in PAIR])
    print({k:totals[ALIAS][k] for k in ("hits","tokens","model_calls","manual","automatic","registered",
                                        "active_reused","errors","paired","conflict","promoted","changed_action")})
    return summary,rows


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed",required=True,choices=SEEDS)
    analyze(parser.parse_args().seed)
