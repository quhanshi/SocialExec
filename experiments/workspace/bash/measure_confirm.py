"""Verify goals, prompts, usage and re-score all fresh 15-round HiddenBench games."""
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
import confirm_long as confirm
from measure_social import OUT, check, checked_rows, summarize, write, read, stats
from measure_repeat import audit_prefixes, aggregate


def main():
    shared, extra = audit_prefixes(confirm)
    tasks, prefixes, pairs = confirm.design()
    mapping = {(s,q):v for s,group in prefixes.items() for q,v in group.items()}
    p = confirm.DIRECTORY
    spec = json.loads((p/"frozen_manifest.json").read_bytes())
    expected = confirm.manifest(tasks, pairs, spec["docker"])
    check(all(spec[k] == json.loads(json.dumps(v)) for k,v in expected.items()), "Changed plan")
    rows, unused = checked_rows(p,tasks,mapping)
    extra.extend(unused)
    check(len(rows) == 424, "Missing long games")
    summary = []
    for row in rows:
        row["wave"] = row["seed"]
    for seed in confirm.SEEDS:
        group = [r for r in rows if r["seed"] == seed]
        check(len(group) == 106, "Incomplete seed")
        summary.extend(dict(wave=seed, **g) for g in summarize(group)[0])
    effects, detail = aggregate(rows, confirm.SEEDS, ("hb",))
    earlier = []
    for i in range(4):
        directory = confirm.run.RUNS/f"social_1214_long{i}_v1"
        for r in read(directory/"episodes.jsonl"):
            if not r.get("error"):
                r.update(stats(r,json.loads((directory/r["trace"]).read_bytes())))
                r.update(wave=i,
                         corrected=int(not r["evaluated_initial_correct"] and r["evaluated_final_correct"]),
                         regressed=int(r["evaluated_initial_correct"] and not r["evaluated_final_correct"]))
                earlier.append(r)
    pooled, _ = aggregate(rows+earlier, list(range(8)), ("hb",))
    write(OUT/"confirm_prefixes.csv", sorted(shared,key=lambda r:r["record_key"]))
    write(OUT/"confirm_long.csv", sorted(rows,key=lambda r:r["record_key"]))
    write(OUT/"confirm_long_summary.csv", summary)
    write(OUT/"confirm_long_effects.csv", effects+pooled)
    write(OUT/"confirm_long_pairs.csv", detail)
    if extra:
        write(OUT/"confirm_extra_attempts.csv",extra)
    print("Verified",len(rows),"new games",len(extra),"extra attempts")
    print(effects[0],pooled[0])


if __name__ == "__main__":
    main()
