"""Link offline bounds to recorded choices. No new model calls and no pooled game scores."""
from collections import Counter

from reports.SocialExec_20261220.p40 import run as v44
from .replay import HERE, check, csv_report, p, rows, study


def negotiation(case, paths):
    scores = {r["holding"]: int(r["score"]) for r in paths}
    best = max(scores.values())
    runner_up = sorted(set(scores.values()))[-2]
    label = study.CASES[case]
    ref = study.read(study.folder(case) / "frozen_manifest.json")
    output = []
    for name, folder in (("p21", "socialexec_unified_p21"), ("p23", "socialexec_controls_p23")):
        m = study.read(study.ROOT / "runs/prefix" / folder / "frozen_manifest.json")
        check(all(m[k] == ref[k] for k in ("model", "effort")), "different base model")
        for k in ("source_key", "trace_sha256", "visible_sha256"):
            check(m["extra"]["cases"][label][k] == ref["extra"]["cases"][label][k], "different state")
        text, = [r for r in rows(HERE.parent / name / "tables/samples.csv") if r["arm"] == "A" and r["case"] == label]
        output.append((name, "A", m["budget"]["max_tokens_per_call"], int(float(text["terminal_score"]))))
    for name, file in [("p41", "windows.csv"), ("p42", "b32/turns.csv"), ("p43", "windows.csv")]:
        for r in rows(HERE.parent / name / file):
            if r["case"] != case:
                continue
            value = int(float(r["score"])) if int(r["valid"]) else None
            check(value is not None or int(r["length_stops"]) == 2, "unexplained missing CT score")
            output.append((name, r["arm"], 6144 if name == "p41" else 16384, value))
    for name, arm, cap, value in output:
        if value is not None:
            check(value in scores.values(), "infeasible recorded score")
        yield dict(case=case, batch=name, arm=arm, cap=cap, score=value, maximum=best, second=runner_up,
                   actions=len(paths), optimal_count=sum(v == best for v in scores.values()),
                   gap=None if value is None else best-value)


def cooperative(case, paths):
    def sure(r):
        return all(not r[k] or float(r[k]) == 1 for k in ("p_first_play", "p_second_play"))

    clean = [r for r in paths if r["life_delta"] == r["critical"] == "0"]
    restricted = [r for r in clean if sure(r)]
    best = max(int(r["points"]) for r in paths)
    peak = [r for r in paths if int(r["points"]) == best]
    for name in ("p41", "p43"):
        file = HERE.parent / name / case / "turns.csv"
        if not file.is_file():
            continue
        turns = rows(file)
        for arm in sorted({t["arm"] for t in turns}):
            first, second = [t for t in turns if t["arm"] == arm]
            match, = [r for r in paths if (r["first"], r["second"]) == (first["action"], second["action"])]
            for k in ("life_delta", "critical", "info_delta"):
                check(int(match[k]) == int(first[k]) + int(second[k]), k)
            check(int(match["points"]) == sum(int(x[k]) for x in (first, second)
                  for k in ("focal_points", "partner_points")), "points")
            yield dict(case=case, batch=name, arm=arm, **{k: match[k] for k in
                       ("points", "life_delta", "critical", "info_delta")},
                       paths=len(paths), max_points=best, max_paths=len(peak),
                       best_initial_play_probability=max(float(r["p_first_play"]) for r in peak),
                       clean_paths=len(clean), clean_sure_paths=len(restricted),
                       clean_sure_max=max(int(r["points"]) for r in restricted),
                       clean_sure_max_info_at_recorded_points=max(int(r["info_delta"]) for r in restricted
                                                                  if r["points"] == match["points"]))


def rhs():
    archive = HERE.parent / "p34"
    batches = [("p34", "A", study.ROOT / "runs/prefix/socialexec_empty_p34", archive / "verified.json")]
    batches += [("p40", v44.ALIAS, v44.run_dir(s), v44.run_dir(s) / "verified.json") for s in v44.SEEDS]
    controls = {(r["seed"], r["opponent"]): r for r in rows(HERE.parent / "p40/windows.csv")}
    for name, arm, folder, index in batches:
        verified = study.read(index)
        check(study.sha(folder / "frozen_manifest.json") == verified["manifest_sha256"], "manifest")
        hashes = {r["key"]: r["trace_sha256"] for r in verified["runs"]}
        for item in p.read_jsonl(folder / "episodes.jsonl"):
            if item["arm_alias"] != arm:
                continue
            file = folder / item["trace"]
            check(study.sha(file) == hashes[item["record_key"]], "unverified trace")
            moves = [r["outcome"] for r in study.read(file)["turns"]]
            check(item["evaluated_seat"] == "seeker" and len(moves) == 4, "RHS scope")
            hits = sum(r["payoff"] == 1 for r in moves)
            probabilities = [r["p_win"] for r in moves]
            seed, other = item["item_id"].split("_")[-1], item["other_roles"]
            if (seed, other) in controls:
                check(hits == int(controls[seed, other][arm]), "P40 control drift")
            yield dict(seed=seed, opponent=other, arm=arm, batch=name,
                       in_p40=int((seed, other) in controls), hits=hits, attempts=len(moves),
                       conditional_hits_sum=round(sum(probabilities), 6),
                       greedy_hits_same_histories=round(sum(max(x, 1-x) for x in probabilities), 6))


def main():
    for game, fn in (("ct", negotiation), ("hanabi", cooperative)):
        data = rows(HERE / (game + ".csv"))
        cases = sorted({r["case"] for r in data})
        summary = [r for case in cases for r in fn(case, [x for x in data if x["case"] == case])]
        csv_report(HERE / (game + "_summary.csv"), summary)
        print(game, Counter(r["case"] for r in data))
    data = sorted(rhs(), key=lambda r: (r["seed"], r["opponent"], r["arm"]))
    csv_report(HERE / "rhs_summary.csv", data)
    print("RHS", Counter(r["arm"] for r in data))


if __name__ == "__main__":
    main()
