"""Read-only audit of P3/P4 text-only terminal scores and current screen coverage."""
from hashlib import sha256
import json
from pathlib import Path
from statistics import mean
from types import SimpleNamespace

from reports.SocialExec_20261220.audit import csv_report
from reports.SocialExec_20261220.p41.run import check, folder, read, ROOT
from socialrsi.experiments import ct, hanabi, rhs, craft

HERE = Path(__file__).resolve().parent


def sig(r):
    return tuple(r[k] for k in ("item_id", "evaluated_seat", "other_roles", "env_seed"))


def history(case):
    m = read(folder(case) / "frozen_manifest.json")
    (label, src), = m["extra"]["cases"].items()
    batch, item, seat, partner, _, turn = label.split(":")
    bench = item.split("_")[0]
    path = sha256(src["source_key"].encode()).hexdigest()[:20] + ".json"
    files = [f for f in (ROOT / "runs" / bench).glob("*/transcripts/" + path)
             if sha256(f.read_bytes()).hexdigest() == src["trace_sha256"]]
    check(files, "missing source trace")
    return (item, seat, partner), read(files[0])["events"][:int(turn)-1]


def audit_batch(bench, phase, references):
    d = ROOT / "runs" / bench / (bench + ("_as012_screen_p3" if phase == "P3" else "_as01234_screen_p4"))
    m = read(d / "frozen_manifest.json")
    check(m["run_mode"] == "screen_live" and m["split"] == "screen" and m["effort"] == "low"
          and m["model"] == "deepseek-v4.1-flash-1214" and read(d / "progress.json")["state"] == "completed",
          "incorrect protocol")
    tasks = {x["record_key"]: x for x in m["tasks"] if x["arm"] == "text_base"}
    block = {}
    for raw in (d / "episodes.jsonl").read_bytes().splitlines():
        e = json.loads(raw)
        if e.get("arm") != "text_base":
            continue
        key = e["record_key"]
        check(all(e[k] == v for k, v in tasks.pop(key).items()) and e["arm_alias"] == "A"
              and not e["parse_failed"] and e["primary_score"] is not None and not e["tool_calls"], "text task")
        t = read(d / e["trace"])
        steps, end = t["events"][:-1], t["events"][-1]
        check(t["record_key"] == key and end["kind"] == bench + "_terminal" and not end["parse_failed"]
              and len(t["turns"]) == e["effective_decisions"] and e["effective_decisions"] > 0
              and all(t["score_raw"][k] == e[k] for k in ("primary_score", "termination_reason")), "incomplete")
        if bench == "ct":
            value = end["evaluated_final_utility"] - e["auxiliary_metrics"]["evaluated_initial_utility"] - len(steps)
            check(len(steps) == end["actions_count"], "CT fees")
        elif bench == "hanabi":
            value = 0 if end["life_exhausted"] else sum(end["fireworks"].values())
            check(value == end["team_score"] and len(steps) == e["auxiliary_metrics"]["total_turns"], "Hanabi")
        else:
            value = sum(r["eval_payoff"] for r in steps)
            check(len(steps) == len(t["turns"]) == 50 and end["zero_sum_ok"], "RHS length")
        signature = sig(e)
        check(value == e["primary_score"] and signature not in block, "score or duplicate")
        ref = references.get(signature[:3])
        block[signature] = dict(benchmark=bench, batch=phase, item=e["item_id"], seat=e["evaluated_seat"],
                                other=e["other_roles"], env_seed=e["env_seed"], score=value,
                                reason=e["termination_reason"], actions_or_rounds=len(steps),
                                decisions=e["effective_decisions"], cap=m["budget"]["max_tokens_per_call"],
                                matches_p41_prior_history=None if ref is None else int(steps[:len(ref)] == ref))
    check(not tasks, "missing text game")
    return block


def main():
    references = dict(history(case) for case in ("b32", "b45", "d06", "d07"))
    games, summary = [], []
    for bench, mod in (("ct", ct), ("hanabi", hanabi), ("rhs", rhs), ("craft", craft)):
        plans = [task.manifest_entry() for task in mod.plan(SimpleNamespace(arms=["A"], split="screen"))]
        expected = {sig(t) for t in plans}
        protocols = {t["protocol_version"] for t in plans}
        seen = set()
        for f in (ROOT / "runs" / bench).glob("*/frozen_manifest.json"):
            m = read(f)
            if (m["run_mode"] != "screen_live" or m["split"] != "screen" or m["protocol_version"] not in protocols
                    or m["model"] != "deepseek-v4.1-flash-1214" or m["effort"] != "low" or "text_base" not in m["arms"]):
                continue
            for line in (f.parent / "episodes.jsonl").read_bytes().splitlines():
                e = json.loads(line)
                if e.get("arm") == "text_base" and not e["parse_failed"] and e["primary_score"] is not None:
                    seen.add(sig(e))
        row = dict(benchmark=bench, current_screen=len(expected), covered=len(seen & expected))
        if bench != "craft":
            a, b = (audit_batch(bench, batch, references) for batch in ("P3", "P4"))
            check(a.keys() == b.keys(), "P3/P4 coverage differs")
            games.extend(r for block in (a, b) for r in block.values())
            row.update(per_batch=len(a), p3_mean=mean(r["score"] for r in a.values()),
                       p4_mean=mean(r["score"] for r in b.values()))
        summary.append(dict(benchmark=bench, per_batch=None, p3_mean=None, p4_mean=None) | row)
        print(row)
    csv_report(HERE / "base_full.csv", games)
    csv_report(HERE / "base_coverage.csv", summary)


if __name__ == "__main__":
    main()
