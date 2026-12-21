"""Account for all V4.2 decisions and independently reconstruct delivered paired evidence."""
import argparse
from collections import defaultdict
import json

from reports.SocialExec_20261220.audit import csv_report
from reports.SocialExec_20261220.p35 import analyze as old
from .run import ALIAS, HERE, CONTROL, pilot, check, p, read, run_dir, sha256_file

COUNTS = ("staged", "repeated", "promoted", "paused", "paired", "conflict", "trial_fixed", "trial_broke",
          "paired_feedback", "overrode_correct", "avoided_error", "trial_agreement", "proposal_rejected")


def inspect_trace(source, block):
    pairs = defaultdict(list)
    for t,r in zip(source["turns"],block,strict=True):
        audit = t["audit"]
        e = audit["bash_audit"]
        check(len(e)==r["tool_calls"] and all(x["result_delivered"] for x in e), "Bash delivery")
        scored = audit.get("paired_feedback") or {}
        key = None
        if scored:
            key = tuple(scored[k] for k in ("active_version","active","trial_version","trial"))
            prev = pairs[key]
            check(len(prev)==scored["n"] and prev[-1]["turn"] < r["turn"],"unrevealed or unpaired event")
            check(sum(x["pred_hit"] for x in prev)==scored["active_hits"] and
                  sum(x["trial_hit"] for x in prev)==scored["trial_hits"] and
                  sum(x["trial_fixed"] for x in prev)==scored["fixes"] and
                  sum(x["trial_broke"] for x in prev)==scored["breaks"],"paired accounting")
            check(scored["last_turn"]==prev[-1]["turn"] and scored["observed"]==prev[-1]["target"]
                  and "Paired online only:" in t["first"]["user"],"online evidence not visible")
        trial = audit.get("trial_forecast") or {}
        commits = [x for x in e if x.get("trial_committed")]
        check(len(commits)==bool(trial), "trial identity")
        if trial:
            check(trial["version"]==t["files"]["trial.py"]["sha256"] and
                  trial["cursor"]==r["turn"]-1 and commits[0]["trial_forecast"]==trial and
                  commits[0]["incumbent_version"]==r["version"] and
                  trial["candidates"][trial["primary"]]["value"]==trial["value"],"invalid trial")
        valid = bool(trial and r["target"] is not None)
        y = trial.get("value")
        # The model may have seen a score at entry and rewritten the trial later.
        # Keep that receipt separate from the history of the final registered pair.
        active_pair = (r["version"],r["primary"],trial.get("version"),trial.get("primary"))
        prior = len(pairs[active_pair]) if valid else None
        same = bool(valid and key == active_pair)
        if same:
            check(prior==scored["n"], "online count drift")
        r.update(staged=sum(x.get("trial_event")=="stage" for x in e),
                 repeated=sum(x.get("trial_event")=="repeat" for x in e),
                 promoted=sum(x.get("trial_event")=="promote" for x in e),
                 paused=sum(x.get("trial_event")=="paused" for x in e),
                 proposal_rejected=sum(x.get("trial_event")=="rejected" for x in e),
                 paired=int(valid), conflict=int(valid and y!=r["prediction"]),
                 trial_name=trial.get("primary"),trial_prediction=y,trial_version=trial.get("version"),
                 trial_hit=int(y==r["target"]) if valid else None,
                 trial_fixed=int(valid and not r["pred_hit"] and y==r["target"]),
                 trial_broke=int(valid and r["pred_hit"] and y!=r["target"]),
                 paired_feedback=int(bool(scored)), online_before=scored.get("n"),
                 final_prior_n=prior, feedback_for_final=int(same),
                 overrode_correct=int(r["pred_hit"]==1 and r["agreement"]==0),
                 avoided_error=int(r["pred_hit"]==0 and r["agreement"]==0 and r["payoff"]==1),
                 trial_agreement=int(valid and y==r["choice"]))
        if valid:
            pairs[active_pair].append(r)


def verified(root):
    records = read(root/"verified.json")
    check(records["manifest_sha256"]==sha256_file(root/"frozen_manifest.json"),"frozen manifest")
    hashes = {r["key"]:r["trace_sha256"] for r in records["runs"]}
    out = {}
    for row in p.read_jsonl(root/"episodes.jsonl"):
        f = root/row["trace"]
        check(sha256_file(f)==hashes[row["record_key"]],"unverified transcript")
        out[row["case"]] = read(f)
    return out


def analyze(seed):
    root = run_dir(seed)
    data = verified(root)
    manifest,windows = old.load(root)
    m,control = old.load(old.ARCHIVE)
    aliases = list(old.ARMS[:2])
    if seed=="s05":
        a = verified(CONTROL)
        v41,earlier = old.load(CONTROL)
        check(v41["budget"]==m["budget"],"V4.1 budget")
        aliases.append(old.ARMS[2])
        control.update(earlier)
    aliases.append(ALIAS)
    check(m["budget"]==manifest["budget"] and len(windows)==2,"new budget")
    rows,by_case,same = [],[],{}
    for (case,arm), (sig,opening,block) in sorted(windows.items()):
        check(arm==ALIAS,"unexpected arm")
        inspect_trace(data[case],block)
        if seed=="s05":
            same[case] = [r["turn_idx"] for r,t in zip(a[case]["turns"],data[case]["turns"],strict=True)
                          if r["visible_sha256"]==t["visible_sha256"]]
        pair = dict(case=case,opponent=block[0]["opponent"])
        for alias in aliases:
            identity, view, part = (windows if alias==arm else control)[case,alias]
            check(sig==identity and opening==view,"control mismatch")
            totals = old.totals(part)
            pair[alias] = {k:totals[k] for k in ("hits","net","tokens","valid")}
            rows.extend(part)
        by_case.append(pair)
    summary = {k:old.totals([x for x in rows if x["arm"]==k]) for k in aliases}
    extra = {k:sum(x[k] for x in rows if x["arm"]==ALIAS) for k in COUNTS}
    info = dict(run=root.name,sha256=sha256_file(root/"frozen_manifest.json"),cases=by_case,totals=summary,
                paired_rule_metrics=extra,matched_v41_decision_views=same,
                scope="Only openings are matched by design. Each comparison uses the native path actually taken.")
    dest = HERE/seed
    dest.mkdir(exist_ok=True)
    allfields = dict.fromkeys(k for r in rows for k in r)
    csv_report(dest/"turns.csv",[allfields | r for r in rows])
    (dest/"summary.json").write_text(json.dumps(info,indent=2)+"\n",encoding="utf-8")
    print(json.dumps(by_case),extra)


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed",choices=pilot.SEEDS,default="s05")
    analyze(parser.parse_args().seed)
