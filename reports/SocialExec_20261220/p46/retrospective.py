"""Secondary, unplanned analysis. Use only matched A and legacy workspace episodes outside P3/P4."""
from collections import defaultdict
import json
from statistics import mean, median

from reports.SocialExec_20261220.audit import csv_report
from .groups import HERE, ROOT, SIDES, check, identify, locked, read, sha256_file
from .stability import validate

# F4 covers both Hanabi batches and CT. C1 covers the complete RHS batch.
VERSIONS = {"ct": ("F4", "socialexec_pool"), "hanabi": ("F4", "socialexec_pool"),
            "rhs": ("C1", "socialexec_compact")}


def verify_workspace(d, game, episode):
    t = read(d / episode["trace"])
    end = t["events"][-1]
    events = t["events"][:-1]
    check(end["kind"] == game + "_terminal" and not end["parse_failed"] and not episode["parse_failed"] and
          t["record_key"] == episode["record_key"] and len(t["turns"]) == episode["effective_decisions"] > 0,
          "unusable legacy episode")
    if game == "ct":
        score = end["evaluated_final_utility"] - episode["auxiliary_metrics"]["evaluated_initial_utility"] - len(events)
        check(len(events) == end["actions_count"], "actions")
    elif game == "hanabi":
        score = 0 if end["life_exhausted"] else sum(end["fireworks"].values())
        check(score == end["team_score"], "team score")
    else:
        score = sum(r["eval_payoff"] for r in events)
        check(len(events) == 50 and end["zero_sum_ok"], "RHS rounds")
    check(score == episode["primary_score"] == t["score_raw"]["primary_score"], "legacy score")
    return score


def matched():
    locked()
    by_run = defaultdict(dict)
    for r in validate():
        if r["group"] in SIDES:
            by_run[r["recheck_batch"]][identify(r)] = r
    result, signatures = [], {}
    for batch, selected in by_run.items():
        game = batch.partition("_")[0]
        alias, arm = VERSIONS[game]
        d = ROOT / "runs" / game / batch
        m = read(d / "frozen_manifest.json")
        signature = m["shell_workspaces"][arm], m["method_notes"][arm]
        check(signature == signatures.setdefault(game, signature), "workspace version drift")
        tasks = {x["record_key"]:x for x in m["tasks"]}
        paired = defaultdict(dict)
        for line in (d / "episodes.jsonl").read_bytes().splitlines():
            e = json.loads(line)
            if e.get("arm_alias") not in ("A", alias):
                continue
            key = game, e["item_id"], e["evaluated_seat"], e["other_roles"], e["env_seed"]
            if key in selected:
                check(all(e[k] == v for k, v in tasks.pop(e["record_key"]).items()), "record drift")
                paired[key][e["arm_alias"]] = e
        for k, row in selected.items():
            a, w = paired[k]["A"], paired[k][alias]
            check(a["pair_key"] == w["pair_key"] and a["opening_sha256"] == w["opening_sha256"]
                  and w["arm"] == arm and a["arm"] == "text_base" and a["primary_score"] == row["recheck"]
                  and all(a[key] == w[key] for key in ("repeat","model","reasoning_effort","protocol_version")),
                  "incomparable legacy arms")
            ws = verify_workspace(d, game, w)
            paired_delta = ws-row["recheck"]
            nominal_delta = ws-float(row["mean"])
            check(nominal_delta == paired_delta + row["change"], "decomposition")
            result.append(dict(benchmark=game, group=row["group"], item=row["item"], seat=row["seat"],
                               other=row["other"], env_seed=row["env_seed"], batch=batch, workspace=alias,
                               historical=row["mean"], base=row["recheck"], score=ws, paired_delta=paired_delta,
                               vs_history=nominal_delta, base_shift=row["change"], workspace_sha256=sha256_file(d/w["trace"])))
    check(len(result) == len({identify(r) for r in result}) == 32, "legacy coverage")
    return sorted(result, key=identify)


def summarize(data):
    out = []
    for game, (alias, _) in VERSIONS.items():
        for side in SIDES:
            unit = [r for r in data if r["group"] == side and r["benchmark"] == game]
            delta = [r["paired_delta"] for r in unit]
            check(len(unit) == (8 if game == "ct" else 4), "group balance")
            out.append(dict(benchmark=game, group=side, workspace=alias, pairs=len(delta),
                            **{k:mean(float(r[k]) for r in unit) for k in
                               ("historical", "base", "score", "vs_history", "base_shift")},
                            paired_delta=mean(delta), paired_median=median(delta),
                            wins=sum(x > 0 for x in delta), ties=delta.count(0), losses=sum(x < 0 for x in delta)))
    return out


if __name__ == "__main__":
    records = matched()
    summary = summarize(records)
    csv_report(HERE / "legacy_pairs.csv", records)
    csv_report(HERE / "legacy_summary.csv", summary)
    for r in summary:
        print(r["benchmark"], r["group"], r["workspace"], r["vs_history"], r["base_shift"], r["paired_delta"])
