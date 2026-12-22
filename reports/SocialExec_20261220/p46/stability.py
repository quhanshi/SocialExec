"""Audit text-only outcomes outside the P3/P4 ranking, without reading any workspace scores."""
from collections import Counter, defaultdict
import json
from statistics import mean

from reports.SocialExec_20261220.audit import csv_report
from .groups import HERE, ROOT, GAMES, SIDES, block, identify, rows, check, read, locked, sha256_file

RECHECK = ("ct_ac1f4f5_screen_rules2_p2", "hanabi_acff4_d05d06_rules2_p1",
           "hanabi_ac1f4f5_d07d10_rules2_p2", "rhs_acc1c2_screen_p2")
SUPPLEMENT = ("ct_acff4_screen_rules2_p1", "rhs_acc1c2_s03_p1")


def text_requests(d):
    return [q for line in (d / "requests.jsonl").read_bytes().splitlines()
            if (q := json.loads(line)).get("record_key", "").endswith("::text_base")]


def archive(name):
    game = name.partition("_")[0]
    d = ROOT / "runs" / game / name
    m = read(d / "frozen_manifest.json")
    p4 = read(d.parent / (game + "_as01234_screen_p4") / "frozen_manifest.json")
    check(read(d / "progress.json")["state"] == "completed"
          and all(m[k] == p4[k] for k in ("model", "budget", "effort", "split", "protocol_version", "upstream", "run_mode")),
          "protocol drift")
    tasks = {t["record_key"]: t for t in m["tasks"] if t["arm"] == "text_base"}
    check(tasks and all(t in p4["tasks"] for t in tasks.values()), "not the same opening")
    q = text_requests(d)
    previous = {r.get("request_id") for phase in ("_as012_screen_p3", "_as01234_screen_p4")
                for r in text_requests(d.parent / (game + phase)) if r.get("request_id")}
    ids = {r["request_id"] for r in q if r.get("ok")}
    check(None not in ids and len(ids) == sum(bool(r["ok"]) for r in q) and not ids.intersection(previous),
          "reused historical request")
    requested = Counter(r["record_key"] for r in q if r.get("ok"))
    for line in (d / "episodes.jsonl").read_bytes().splitlines():
        e = json.loads(line)
        if e.get("arm") != "text_base":
            continue
        k = e["record_key"]
        check(all(e[key] == v for key, v in tasks.pop(k).items()) and e["arm_alias"] == "A" and not e["tool_calls"]
              and not e["parse_failed"] and requested[k] >= e["model_calls"] > 0, "invalid text episode")
        t = read(d / e["trace"])
        steps, end = t["events"][:-1], t["events"][-1]
        check(end["kind"] == game + "_terminal" and not end["parse_failed"] and t["record_key"] == k
              and len(t["turns"]) == e["effective_decisions"] > 0, "incomplete historical episode")
        if game == "ct":
            score = end["evaluated_final_utility"] - e["auxiliary_metrics"]["evaluated_initial_utility"] - len(steps)
            check(len(steps) == end["actions_count"], "CT fees")
        elif game == "hanabi":
            score = 0 if end["life_exhausted"] else sum(end["fireworks"].values())
            check(len(steps) == e["auxiliary_metrics"]["total_turns"] and score == end["team_score"], "Hanabi score")
        else:
            score = sum(r["eval_payoff"] for r in steps)
            check(len(steps) == len(t["turns"]) == 50 and end["zero_sum_ok"], "RHS sequence")
        check(score == e["primary_score"] == t["score_raw"]["primary_score"], "score drift")
        key = game, e["item_id"], e["evaluated_seat"], e["other_roles"], e["env_seed"]
        yield key, dict(recheck_batch=name, recheck=score, trace_sha256=sha256_file(d / e["trace"]))
    check(not tasks, "missing text records")


def validate(sources=RECHECK):
    locked()
    items = {identify(r): r for r in rows(HERE / "all.csv")}
    result = []
    for name in sources:
        for key, obs in archive(name):
            entry = items.pop(key)
            result.append(dict(**entry, **obs, change=obs["recheck"] - float(entry["mean"])))
    if sources == RECHECK:
        check(not items and len(result) == 60, "require a full independent retest")
    return sorted(result, key=identify)


def pairs(records, *, partial=False):
    blocks = defaultdict(dict)
    for r in records:
        if r["group"] in SIDES:
            unit = blocks[block(r) + (int(r["rank"]),)]
            check(r["group"] not in unit, "duplicate within stratum")
            unit[r["group"]] = r
    out = []
    for (game, seat, other, rank), obs in sorted(blocks.items()):
        if partial and len(obs) < 2:
            continue
        low, high = (obs[side] for side in SIDES)
        a, b = int(low["recheck"]), int(high["recheck"])
        out.append(dict(benchmark=game, seat=seat, other=other, rank=rank,
                        low_item=low["item"], high_item=high["item"], low_mean=low["mean"], high_mean=high["mean"],
                        low_recheck=a, high_recheck=b, gap=b-a,
                        order="same" if b > a else "tie" if b == a else "reversed"))
    return out


def summarize(records):
    out = []
    for game in GAMES:
        p = [r for r in records if r["benchmark"] == game]
        if not p:
            continue
        counts = Counter(r["order"] for r in p)
        averages = {s+"_"+k:mean(float(r[s+"_"+k]) for r in p) for s in SIDES for k in ("mean", "recheck")}
        out.append(dict(benchmark=game, pairs=len(p), **averages, same=counts["same"], tie=counts["tie"],
                        reversed=counts["reversed"]))
    return out


def main():
    retest = validate()
    matched = pairs(retest)
    summary = summarize(matched)
    for r in summary:
        print(r)
    csv_report(HERE / "recheck.csv", retest)
    csv_report(HERE / "rank_pairs.csv", matched)
    csv_report(HERE / "stability.csv", summary)
    # Extra archives were not in PLAN. Keep all rows visible, separate from primary evidence.
    extra = validate(SUPPLEMENT)
    csv_report(HERE / "supplement.csv", extra)
    print("Supplement", summarize(pairs(extra, partial=True)))


if __name__ == "__main__":
    main()
