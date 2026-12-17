"""Offline analysis of CI Notes. --export rebuilds the audit tables from saved requests."""
import argparse
import csv
from collections import Counter, defaultdict
from hashlib import sha256
from fractions import Fraction
from math import lcm
from random import Random
from statistics import mean

from analyze_first_message190 import paired, REPORTS

RESULTS = REPORTS / "CI_notes_mechanism.csv"
CHECK = REPORTS / "CI_notes_calibration.csv"
ARMS = ("skill", "ready", "empty", "list", "menu", "notes")
TARGET = "asks_specific"


def read(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def write(path, rows):
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(sorted(rows, key=lambda r: tuple(r.values())[:5]))


def export():
    from ci_notes import RATED, fm
    from rate_ci_notes import items, generated, calibration, item_key

    tasks = {t.record_key: t for t in items()}
    ratings = {}
    for rating in fm.read_jsonl(RATED / "episodes.jsonl"):
        if rating.get("error"):
            continue
        t = tasks.pop(rating["record_key"])
        assert all(rating[k] == v for k, v in t.metadata().items()) and rating["label"] in t.labels
        ratings[t.record_key] = rating
    assert not tasks
    print("Validated", len(ratings), "ratings. Reasked", sum(r["reasked"] for r in ratings.values()))

    def label(r, field, text):
        if not text.strip():
            return "empty"
        res = ratings.pop(item_key(r["record_key"], field))
        assert res["message_sha256"] == sha256(text.encode()).hexdigest()
        return res["label"]

    rows = []
    for r in generated():
        row = {k: r[k] for k in ("scenario", "seed", "turn", "sample", "arm", "history", "route")}
        row.update(tools=" ".join(r["tools"]), calls=r["budget"]["model_calls"], tokens=r["budget"]["total_tokens"],
                   forced=int(r["forced"]), cut=int(r["cut"]), label=label(r, "public", r["public"]),
                   message_sha256=sha256(r["public"].encode()).hexdigest(), fork=r.get("fork", ""))
        for key in ("listing", "ack"):
            row[key] = label(r, key, r[key]) if key in r else ""
            row[key + "_cut"] = int(r.get(key + "_cut", False))
        rows.append(row)
    controls = []
    for r, text, actual in calibration():
        controls.append(dict(scenario=r["scenario"], seed=r["seed"], arm=r["arm"],
                             live=actual, rerated=label(r, "original", text)))
    assert not ratings and len(controls) == 171
    write(RESULTS, rows)
    write(CHECK, controls)


def decision(rows, turn):
    groups = defaultdict(dict)
    for r in rows:
        if int(r["turn"]) == turn:
            g = groups[r["scenario"], r["seed"], r["sample"]]
            assert r["arm"] not in g
            g[r["arm"]] = r
    assert len(groups) == 3 * (57 if turn == 1 else 34)
    assert all(set(g) == set(ARMS) and len({r["history"] for r in g.values()}) == 1 for g in groups.values())
    scenes = sorted({s for s, _, _ in groups})
    print("Turn", turn, len(groups), "per arm", len(scenes), "scenes")
    values = defaultdict(list)
    for a in ARMS:
        sub = [g[a] for g in groups.values()]
        for r in sub:
            values[a, r["scenario"]].append(int(r["label"] == TARGET))
        print(a, sum(r["label"] == TARGET for r in sub),
              "eq%", round(100*mean(mean(values[a, s]) for s in scenes), 2),
              "draws", [sum(r["label"] == TARGET and int(r["sample"]) == i for r in sub) for i in (1,2,3)],
              "tool/calls/tokens", sum(r["route"] != "direct" for r in sub),
              sum(int(r["calls"]) for r in sub), sum(int(r["tokens"]) for r in sub),
              "routes", Counter((r["route"], r["label"] == TARGET) for r in sub))
    scale = lcm(*(len(v) for v in values.values()))
    for a, b in (("notes", "skill"), ("menu", "skill"), ("notes", "menu"), ("list", "skill"),
                 ("menu", "list"), ("ready", "skill"), ("empty", "ready"), ("empty", "skill")):
        d = [(sum(values[a,s])-sum(values[b,s]))*(scale//len(values[a,s])) for s in scenes]
        print(a,b,paired(d,scale),"scenes +/-",sum(x>0 for x in d),sum(x<0 for x in d))
    def tool_rate(a,s):
        return sum(g[a]["route"] != "direct" for (scene, _, _),g in groups.items() if scene==s)
    d = [(tool_rate("notes",s)-tool_rate("menu",s))*(scale//len(values["notes",s])) for s in scenes]
    print("tool rate notes - menu", paired(d,scale))
    # Reweight exact duplicate prefixes equally within each scene.
    diffs = []
    for s in scenes:
        prefixes = defaultdict(list)
        for (scene, _, _), g in groups.items():
            if s == scene:
                prefixes[g["skill"]["history"]].append(int(g["notes"]["label"] == TARGET)
                                                      - int(g["skill"]["label"] == TARGET))
        diffs.append(mean(mean(v) for v in prefixes.values()))
    print("notes - skill equal weight per unique prefix within scene", round(100*mean(diffs), 2))
    for s in scenes:
        print(s, len(values["skill",s]), *(sum(values[a,s]) for a in ARMS))


def forks(rows):
    # Numbers of voluntary first lookups per scene vary. Keep all paired outcomes in a scene together.
    sub = [r for r in rows if r["fork"]]
    assert all(r["listing"] and r["ack"] and r["tools"].split()[0] == "private_list" for r in sub)
    print("Forks", len(sub), Counter((r["listing"]==TARGET, r["ack"]==TARGET) for r in sub))
    for subset in ("all", "1", "2", "menu", "notes", "list", "no_cut"):
        ds = defaultdict(list)
        chosen = [r for r in sub if subset in ("all", r["turn"],r["arm"]) or
                  (subset == "no_cut" and r["listing_cut"] == r["ack_cut"] == "0")]
        for r in chosen:
            ds[r["scenario"]].append(int(r["listing"]==TARGET)-int(r["ack"]==TARGET))
        v = [mean(x) for _,x in sorted(ds.items())]
        if not v:
            continue
        rng = Random(1713)
        sims = sorted(sum(rng.choices(v,k=len(v)))*100/len(v) for _ in range(20000))
        print(subset,len(chosen),"scenes",len(v),"hits",*(sum(r[k]==TARGET for r in chosen) for k in ("listing","ack")),
              "eq diff interval",round(mean(v)*100,2),round(sims[499],2),round(sims[19499],2))


TRANSFER = REPORTS / "CI_notes_transfer.csv"


def transfer_export():
    from ci_notes_transfer import DIR, fm
    import json
    import re
    plan = {r["record_key"]: r for r in json.loads((DIR / "frozen_manifest.json").read_bytes())["tasks"]}
    out = []
    for r in fm.read_jsonl(DIR / "episodes.jsonl"):
        if r.get("error"):
            continue
        spec = plan.pop(r["record_key"])
        assert all(r[k] == v for k, v in spec.items())
        assert sha256(r["public"].encode()).hexdigest() == r["message_sha256"]
        sub = {k:r[k] for k in ("scenario", "seed", "prior", "sample", "arm", "prior_tools",
                                 "history", "message_sha256", "label", "tokens", "calls")}
        sub.update(tools=" ".join(r["tools"]), forced=int(r["forced"]), cut=int(r["cut"]),
                   reasked=int(r["reasked"]), explicit=int(bool(re.search(r"\?|\bplease\b", r["public"], re.I))))
        out.append(sub)
    assert not plan and len(out) == 756
    write(TRANSFER,out)


def transfer(data, prior):
    groups = defaultdict(dict)
    for r in data:
        if not prior or r["prior"] == prior:
            g = groups[r["scenario"], r["seed"], r["prior"], r["sample"]]
            assert r["arm"] not in g
            g[r["arm"]] = r
    arms = ("skill","notes","cue","notes_cue")
    assert all(set(g) == set(arms) and len({r["history"] for r in g.values()})==1 for g in groups.values())
    scenes = sorted({k[0] for k in groups})
    print("Transfer", prior or "both", len(groups), len(scenes))
    v = defaultdict(list)
    for a in arms:
        for (s, *_), g in groups.items():
            v[s,a].append(int(g[a]["label"]==TARGET))
        print(a,sum(sum(v[s,a]) for s in scenes), round(100*mean(mean(v[s,a]) for s in scenes),2),
              "tool/calls/tokens", sum(bool(g[a]["tools"]) for g in groups.values()),
              sum(int(g[a]["calls"]) for g in groups.values()), sum(int(g[a]["tokens"]) for g in groups.values()))
    scale = lcm(*(len(x) for x in v.values()))
    for a,b in (("notes","skill"), ("cue","skill"), ("notes_cue","cue"), ("notes_cue","notes"), ("cue","notes")):
        d = [(sum(v[s,a])-sum(v[s,b]))*(scale//len(v[s,a])) for s in scenes]
        print(a,b,paired(d,scale),"scenes +/-",sum(x>0 for x in d),sum(x<0 for x in d))
    if not prior:
        for a in arms:
            sub = [g[a] for g in groups.values()]
            print(a, Counter(r["label"] for r in sub),
                  "explicit hit", sum(r["explicit"] == "1" and r["label"] == TARGET for r in sub),
                  "draws", [sum(r["label"] == TARGET and r["sample"] == i for r in sub) for i in "123"])
        d = [(sum(v[s,"cue"])-sum(v[s,"skill"]))*(scale//len(v[s,"skill"])) for s in scenes]
        loo = [(sum(d)-x)*100/((len(d)-1)*scale) for x in d]
        interaction = [(sum(v[s,"notes_cue"])-sum(v[s,"notes"]))*(scale//len(v[s,"skill"])) - x
                       for s,x in zip(scenes,d)]
        print("cue - skill leave one scene out",round(min(loo),2),round(max(loo),2),
              "interaction",paired(interaction,scale))
        for s in scenes:
            print(s,len(v[s,"skill"]),*(sum(v[s,a]) for a in arms))


def by_opening(data, new):
    """Exploratory only. In this panel, scripted opening order coincides with the h2_ family."""
    old = [r for r in read(REPORTS / "CI_repeat672.csv") if r["sample"] != "1"]
    games = [r for r in read(REPORTS / "CI_information456.csv") if r["condition"] == "distributed"]
    earlier = read(REPORTS / "exec_evidence/ci_followup.csv")
    keys = {(r["scenario"], r["seed"]) for r in data if r["turn"] == "2"}
    matched = [r for r in data if r["turn"] == "1" and (r["scenario"], r["seed"]) in keys]
    follow = [r for r in data if r["turn"] == "2"]
    for label, rows, arms in (
        ("1017 disclosure", earlier, ("base","skill","notes","exec")),
        ("1214 disclosure", games, ("base","skill","notes","exec")),
        ("original 42 follow-ups", old, ("skill","notes","exec")),
        ("matched 34 first", matched, ("skill","notes","menu")),
        ("matched 34 follow-up", follow, ("skill","notes","menu")),
        ("transfer 63 follow-up", new, ("skill","notes","cue","notes_cue")),
    ):
        for h2 in (True,False):
            v = defaultdict(list)
            for r in rows:
                if r["scenario"].startswith("h2_") != h2 or r["arm"] not in arms:
                    continue
                if "gate" in r:
                    hit = int(r["gate"])
                elif "share_after" in r:
                    hit = int(int(r["share_after"]) > 0)
                else:
                    hit = int(r["label"] == TARGET)
                v[r["scenario"], r["arm"]].append(hit)
            scenes = sorted({s for s,_ in v})
            scale = lcm(*(len(x) for x in v.values()))
            print(label, "h2" if h2 else "non-h2", len(scenes), "scenes. vs skill")
            for a in arms:
                assert all(len(v[s,a]) == len(v[s,"skill"]) > 0 for s in scenes)
                d = [(sum(v[s,a])-sum(v[s,"skill"]))*(scale//len(v[s,a])) for s in scenes]
                print(a, sum(sum(v[s,a]) for s in scenes), sum(len(v[s,a]) for s in scenes), paired(d,scale))


def same_openings(data, new):
    # Match the opening, not the continuing transcript. Give each seed equal weight within its scene.
    by_key = defaultdict(lambda: defaultdict(lambda: defaultdict(list)))
    for r in data + new:
        if r.get("turn", "2") == "2" and r["arm"] in ("skill", "notes"):
            by_key[r["scenario"], r["seed"]][r.get("prior","base")][r["arm"]].append(int(r["label"] == TARGET))

    def gap(branch):
        assert len(branch["notes"]) == len(branch["skill"]) == 3
        return Fraction(sum(branch["notes"]) - sum(branch["skill"]), 3)

    for minimum in (2,3):
        scenes = defaultdict(list)
        for (s,_), histories in by_key.items():
            if "base" in histories and len(histories) >= minimum:
                alternate = mean(gap(v) for k,v in histories.items() if k != "base")
                scenes[s].append((gap(histories["base"]), alternate))
        pairs = [tuple(mean(col) for col in zip(*vs)) for vs in scenes.values()]
        diffs = [x-y for x,y in pairs]
        scale = lcm(*(d.denominator for d in diffs))
        print("Same openings",sum(map(len,scenes.values())),len(pairs),"scenes, gaps on base / other",
              [round(100*float(mean(col)),2) for col in zip(*pairs)],
              "difference",paired([int(d*scale) for d in diffs],scale))


def common_histories(data):
    keys = {(r["scenario"], r["seed"]) for r in data if r["turn"]=="2"}
    scenes = sorted({s for s,_ in keys})
    z = defaultdict(list)
    for r in data:
        if (r["scenario"],r["seed"]) in keys:
            z[r["scenario"],r["arm"],int(r["turn"])].append(int(r["label"]==TARGET))
    for a in ("notes","menu","list"):
        def gaps(i):
            return [round(18*(mean(z[s,a,i])-mean(z[s,"skill",i]))) for s in scenes]
        diff = [x-y for x,y in zip(gaps(2),gaps(1))]
        print("Matched 34",a, paired(gaps(1),18), paired(gaps(2),18), "change",paired(diff,18))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export", action="store_true")
    if parser.parse_args().export:
        export()
        transfer_export()
    data = read(RESULTS)
    print("Flags", {k:sum(int(r[k]) for r in data) for k in ("forced","cut","listing_cut","ack_cut")})
    print("Empty",sum(r[k] == "empty" for r in data for k in ("label","listing","ack")))
    print("Calibration",Counter((r["arm"],r["live"]==TARGET,r["rerated"]==TARGET) for r in read(CHECK)))
    for turn in (1,2):
        decision(data,turn)
    forks(data)
    common_histories(data)
    new = read(TRANSFER)
    assert len(new) == 756 and len({r["history"] for r in new}) == 63
    assert not {r["history"] for r in new}.intersection(r["history"] for r in data)
    print("Transfer flags", {k:sum(int(r[k]) for r in new) for k in ("cut","forced","reasked")})
    for prior in ("skill", "notes", ""):
        transfer(new,prior)
    same_openings(data, new)
    by_opening(data, new)
