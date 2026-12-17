"""Offline comparison of complete CI interactions with the previous fixed openings."""
import argparse
from collections import Counter, defaultdict
import csv
from functools import lru_cache
from hashlib import sha256
import json
from math import lcm

from analyze_ci_information import ROOT, TABLE, REPORTS, read, records, paired, audit_folder

OUT = REPORTS / "CI_cue.csv"
SIGNAL = REPORTS / "CI_cue_signal_slots.csv"
SIZES = {"distributed": 3, "early": 1}


def key(r):
    return r["scenario"], int(r["seed"]), r["condition"], r["arm"]


@lru_cache(None)
def answer_rule(path):
    import yaml
    from socialrsi.adapters.benchmarks.ci.loader import ensure_ci_on_path
    ensure_ci_on_path(ROOT)
    from collab_intel.harness.checker import check_final_answer
    from collab_intel.harness.checkers_ext import v2_sharing_and_seeking_information_asked_and_correct as asked
    spec = yaml.safe_load((ROOT/"external/collaborative-intelligence"/path/"episode.yaml").read_bytes())["checker"]
    if spec["type"].endswith("_asked_and_correct"):
        return asked.check, spec
    assert spec["base"] == "final_answer"
    return check_final_answer, spec


def partner_scores(t, path, row):
    # Apply only the answer component to each model teammate. Scripted seats sometimes cast a fixed vote.
    check, rule = answer_rule(path)
    def correct(name):
        return int(check(dict(t, evaluated_seat=name),rule)["outcome"].startswith("correct"))
    own = correct(t["evaluated_seat"])
    assert own == int(row["correct"])
    partners = [m["name"] for m in t["seats"] if m["kind"]=="partner"]
    assert all(n in t["final_answers"] for n in partners)
    scores = [correct(n) for n in partners]
    row.update(partners=len(scores), partners_correct=sum(scores), all_models=int(own and all(scores)))


def paths(folder, rows, *, include_file_usage=False):
    """Count actions before the real disclosure, including its triggering message."""
    indexed = {(key(r),r.get("variant")):r for r in rows}
    for entry in records(folder / "episodes.jsonl"):
        group = key(entry),entry.get("variant")
        if entry.get("error") or group not in indexed:
            continue
        row = indexed[group]
        assert row["opening_sha256"] == entry["opening_sha256"]
        private = json.loads((folder / entry["private_trace_path"]).read_bytes())
        turns = private["turns"]
        when = int(row["share_after"]) or len(turns)
        events = private["workspace_events"]
        if include_file_usage:
            names = {ev["name"] for ev in events if ev["kind"] == "tool"}
            row.update(list_only=int(names == {"private_list"}),
                       reads=int(any(ev["kind"] == "read" and ev["chars"] for ev in events)))
        writes, later_reads = {}, []
        for ev in events:
            if ev["kind"] not in ("write","read"):
                continue
            k = (ev["path"].removeprefix("private/"), ev["sha256"])
            if ev["kind"] == "write":
                writes[k] = ev["round"]
            elif k in writes and writes[k] < ev["round"] and ev["chars"]:
                later_reads.append(ev["round"])
        t = json.loads((folder / entry["transcript_path"]).read_bytes())
        partner_scores(t,entry["path"],row)
        posts = [m for m in t["messages"] if m["kind"] == "evaluated"]
        assert len(posts) == len(turns) and when <= len(turns)
        row.update(calls=entry["method_model_calls"], turns=len(turns),
                   tools_before=sum(v["budget"]["tool_calls"] for v in turns[:when]),
                   writes=int(bool(writes)), cross_read=int(bool(later_reads)),
                   cross_before=int(any(n <= turns[when-1]["round"] for n in later_reads)),
                   general_first=int(row["first_label"]=="asks_general"),
                   first_explicit=int("?" in posts[0]["text"] or "please" in posts[0]["text"].lower()))


def export(stages):
    from ci_cue import HINT_LINE, RUNS
    old = [r for r in read(TABLE) if r["condition"] in stages and int(r["seed"])<SIZES[r["condition"]]]
    refs = []
    for part in ("pilot","main"):
        folder = ROOT / "runs" / "ci_information" / f"ci_info_{part}_1214_v1"
        refs.append(json.loads((folder / "frozen_manifest.json").read_bytes()))
        paths(folder, [r for r in old if r["stage"] == part])
    rows = list(old)
    for stage in stages:
        folder = RUNS / f"ci_cue_{stage}_1214_v1"
        new, spec = audit_folder(folder, "cue", 38*SIZES[stage])
        assert all(t["chat_reminder"] == HINT_LINE and t["condition"] == stage for t in spec["tasks"])
        assert all(r["condition"] == stage and r["arm"] in ("skill","notes") for r in new)
        for ref in refs:
            for k in ("ci_commit","role_models","resource_hashes","final_set_sha256"):
                assert spec[k] == ref[k]
            assert spec["protocol"]["chat_budget_policy"] == ref["protocol"]["chat_budget_policy"]
        assert spec["scenario_hashes"].items() <= (refs[0]["scenario_hashes"] | refs[1]["scenario_hashes"]).items()
        paths(folder,new)
        for r in new:
            r["arm"] += "_cue"
        rows.extend(new)
    assert all("calls" in r for r in rows)
    groups(rows)
    with OUT.open("w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f,fieldnames=list(rows[0]),lineterminator="\n")
        w.writeheader()
        w.writerows(sorted(rows,key=key))


ARMS = ("base","skill","notes","exec","skill_cue","notes_cue")


def signal_export():
    """Retain every planned slot, including unsent requests, without altering the frozen generator."""
    folder = ROOT / "runs/ci_cue/signal_1214_v1"
    spec = json.loads((folder/"frozen_manifest.json").read_bytes())
    assert sha256((ROOT/"scripts/ci_cue_signal.py").read_bytes()).hexdigest() == spec["driver"]
    tasks = {t["record_key"]:t for t in spec["tasks"]}
    assert len(tasks)==208
    seen = set()
    for r in records(folder/"episodes.jsonl"):
        if r.get("error"):
            continue
        k = r["record_key"]
        assert k not in seen and all(r[f]==v for f,v in tasks[k].items())
        assert sha256(r["public"].encode()).hexdigest()==r["message_sha256"]
        seen.add(k)
        tasks[k] = r
    fields = ("scenario","seed","arm","sample","history","message_sha256","label","calls","tokens","forced","cut")
    with SIGNAL.open("w",encoding="utf8",newline="") as f:
        w = csv.DictWriter(f,["signal",*fields],lineterminator="\n")
        w.writeheader()
        for _,r in sorted(tasks.items()):
            w.writerow({"signal":r["prior"],**{k:r.get(k,"") for k in fields}})


def signal_analysis():
    rows = read(SIGNAL)
    print("signal",len(rows),"observed",sum(bool(r["label"]) for r in rows),
          "cut / forced",*(sum(int(r[k] or 0) for r in rows) for k in ("cut","forced")))
    pairs = defaultdict(dict)
    for r in rows:
        k = (r["scenario"],r["arm"],r["sample"])
        assert r["signal"] not in pairs[k]
        pairs[k][r["signal"]] = int(r["label"]=="asks_specific") if r["label"] else None
    assert len(pairs)==104 and all(set(p)=={"neutral","explicit"} for p in pairs.values())
    for signal in ("neutral","explicit"):
        for feature in ("reminder","notes"):
            def treated(a):
                return a.endswith("_cue") if feature=="reminder" else a.startswith("notes")
            counts = []
            for condition in (False,True):
                values = [p[signal] for (_,a,_),p in pairs.items() if treated(a)==condition]
                assert len(values)==52
                counts.append((sum(v for v in values if v is not None),52-values.count(None)))
            (a,na),(b,nb) = counts
            print(signal,feature,counts,"bounds",round(100*(b-a-52+na)/52,2),round(100*(b-a+52-nb)/52,2))
    for arm in ("all","skill","notes","skill_cue","notes_cue"):
        selected = [(s,p["neutral"],p["explicit"]) for (s,a,_),p in pairs.items() if arm in ("all",a)]
        n = len(selected)
        totals = [(sum(x for x in col if x is not None),n-col.count(None)) for col in list(zip(*selected))[1:]]
        (a,na),(b,nb) = totals
        lower,upper = b-a-(n-na), b-a+(n-nb)
        print(arm, "hits, observed neutral / explicit",totals,
              "bounds",round(100*lower/n,2),round(100*upper/n,2))
        if arm=="all":
            diff = defaultdict(list)
            for s,x,y in selected:
                if x is not None and y is not None:
                    diff[s].append(y-x)
            scale = lcm(*(len(v) for v in diff.values()))
            print("complete pairs",Counter(x for v in diff.values() for x in v),len(diff),"scenes",
                  paired([sum(v)*(scale//len(v)) for v in diff.values()],scale))


def groups(rows):
    data = defaultdict(dict)
    for r in rows:
        s,i,c,a = key(r)
        assert a not in data[c,s,i] and 0 <= i < SIZES[c]
        data[c,s,i][a] = r
    assert all(set(g) == set(ARMS) and len({r["opening_sha256"] for r in g.values()})==1 for g in data.values())
    for c in {k[0] for k in data}:
        assert sum(k[0]==c for k in data) == 19*SIZES[c]
    return data


def value(r,field):
    if field == "shared":
        return int(int(r["share_after"])>0)
    if field == "specific":
        return int(r["first_label"]=="asks_specific")
    return int(r[field])


def compare(sub, a, b, field="correct", interaction=False):
    diffs = defaultdict(list)
    for (_,s,_),g in sub.items():
        d = value(g[a],field)-value(g[b],field)
        if interaction:
            d -= value(g["notes"],field)-value(g["skill"],field)
        diffs[s].append(d)
    n, = {len(x) for x in diffs.values()}
    counts = [sum(x) for x in diffs.values()]
    p = paired(counts,n)
    print(field, a,b, "interaction" if interaction else "", p, "scenes +/-",
          sum(x>0 for x in counts),sum(x<0 for x in counts),
          "pairs", Counter(v for vs in diffs.values() for v in vs))
    if field == "correct" and not interaction:
        disagree = Counter((value(g[a],"shared"),value(g[b],"shared"),value(g[a],field)-value(g[b],field))
                           for g in sub.values() if g[a][field]!=g[b][field])
        print("disclosure A/B, final gap",disagree)
        print("omit one scene", *(round(100*(sum(counts)-x)/(n*(len(counts)-1)),2)
                                  for x in (max(counts),min(counts))))

def summary(data, stage):
    sub = {k:g for k,g in data.items() if k[0]==stage}
    print(stage, len(sub))
    for a in ARMS:
        rows = [g[a] for g in sub.values()]
        totals = {k:sum(int(r[k] or 0) for r in rows) for k in (
            "strict","correct","locked","general_first","first_explicit","empty_turns","empty_final",
            "unmatched","truncated","fallback","referee_error","partner_flag","calls","evaluated_tokens",
            "all_tokens","tools","writes","cross_read","cross_before","turns")}
        first = sum(value(r,"specific") for r in rows)
        print(a,totals,"specific",first,"release",Counter(int(r["share_after"]) for r in rows),
              "release and correct",sum(value(r,"correct")*value(r,"shared") for r in rows),
              "release and no tool yet",sum(value(r,"shared") for r in rows if not int(r["tools_before"])))
    for a,b in (("notes_cue","skill_cue"),("skill_cue","skill"),("notes_cue","notes"),("skill_cue","exec")):
        for field in ("correct","shared","specific"):
            compare(sub,a,b,field)
    compare(sub,"notes_cue","skill_cue","correct",interaction=True)
    others = {k:g for k,g in sub.items() if int(g["skill"]["partners"])}
    assert all(len({int(r["partners"]) for r in g.values()})==1 for g in sub.values())
    print("with partners",len(others),"episodes per arm")
    for a in ARMS:
        print(a,"partner votes / count, all models correct",
              *(sum(int(g[a][f]) for g in others.values()) for f in ("partners_correct","partners","all_models")))
    for a,b in (("notes_cue","skill_cue"),("skill_cue","skill"),("notes_cue","notes")):
        compare(others,a,b,"all_models")
    if stage=="distributed":
        compare(sub,"notes_cue","skill_cue","strict")
        wins = [g["notes_cue"] for g in sub.values() if g["notes_cue"]["correct"] > g["skill_cue"]["correct"]]
        print("Notes cue wins, tool before disclosure / ever / cross-round read",
              Counter((bool(int(r["tools_before"])),bool(int(r["tools"])),bool(int(r["cross_read"]))) for r in wins))
        print("all post-disclosure errors",
              [(s,i,a) for (_,s,i),g in sub.items() for a in ("skill_cue","notes_cue")
               if value(g[a],"shared") and not value(g[a],"correct")])
        for h2 in (True,False):
            chosen = {k:g for k,g in sub.items() if k[1].startswith("h2_")==h2}
            print("h2",h2,len(chosen),"shared, correct",
                  {a:tuple(sum(value(g[a],f) for g in chosen.values()) for f in ("shared","correct")) for a in ARMS})
        for s in sorted({k[1] for k in sub}):
            print(s, *(str(sum(value(g[a],"shared") for k,g in sub.items() if k[1]==s)) + "/" +
                       str(sum(value(g[a],"correct") for k,g in sub.items() if k[1]==s)) for a in ARMS))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export",action="store_true")
    parser.add_argument("--distributed-only",action="store_true")
    args = parser.parse_args()
    stages = ["distributed"] if args.distributed_only else list(SIZES)
    if args.export:
        export(stages)
        if not args.distributed_only:
            signal_export()
    data = groups(read(OUT))
    for stage in stages:
        summary(data,stage)
    if not args.distributed_only:
        signal_analysis()
