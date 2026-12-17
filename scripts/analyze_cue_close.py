"""Paired closure audit. Each question contributes once to the CI and sign test."""
import argparse
from collections import Counter, defaultdict
import json

from analyze_cue_comparison import (ROOT, REPORTS, audit_folder, audit_hb, paired, paths,
                                    read, records, sha256, write_table)

ARMS = ("base", "skill", "notes_no_skill", "notes")
OUT = {"hb": REPORTS / "HiddenBench_close212.csv", "ci": REPORTS / "CI_close152.csv"}


def export(name):
    from ci_cue import HINT_LINE
    if name == "hb":
        d = ROOT / "runs/hiddenbench/hb_cue_close212_v1"
        spec = json.loads((d / "frozen_manifest.json").read_bytes())
        assert spec["reminder"] == HINT_LINE
        assert spec["driver"] == sha256((ROOT / "scripts/hb_cue_close.py").read_bytes()).hexdigest()
        rows = audit_hb(d, 212)
        index = {(r["scenario"], r["arm"]): r for r in rows}
        for r in records(d / "episodes.jsonl"):
            if r.get("error"):
                continue
            trace = json.loads((d / r["trace"]).read_bytes())
            writes = {}
            cross = False
            events = trace["workspace_events"]
            for e in events:
                output = json.loads(e["output"])
                if not output.get("ok"):
                    continue
                step = (e["phase"] == "final_vote", e["round"])
                if e["name"] == "private_write":
                    writes[output["path"]] = step
                if e["name"] == "private_read" and output["content"].strip():
                    cross |= writes[output["path"]] < step
            index[r["question"], r["arm"]].update(
                cross_read=int(cross),
                list_only=int({e["name"] for e in events} == {"private_list"}),
                failed_reads=sum(e["name"] == "private_read" and not json.loads(e["output"])["ok"] for e in events))
    else:
        d = ROOT / "runs/ci_cue/ci_cue_close152_v2"
        rows, spec = audit_folder(d, "close", 152)
        assert spec["protocol"]["arm_skill"] == {a: a in ("notes", "skill") for a in ARMS}
        assert all(t["chat_reminder"] == HINT_LINE and t["use_skill"] == (t["arm"] in ("skill", "notes"))
                   for t in spec["tasks"])
        paths(d, rows, include_file_usage=True)
        for r in rows:
            assert not r["python"]
            r["shared"] = int(r["share_after"] > 0)
            # paths() uses all turns as the window when there is no disclosure.
            r["cross_before"] = r["cross_before"] * r["shared"]
    write_table(OUT[name], rows)


def summarize(name):
    groups = defaultdict(dict)
    repeats = 1 if name == "hb" else 2
    for r in read(OUT[name]):
        block = groups[r["scenario"], r["seed"]]
        assert r["arm"] not in block
        block[r["arm"]] = r
    assert len(groups) == (53 if name == "hb" else 38)
    for b in groups.values():
        assert set(b) == set(ARMS) and len({r["opening_sha256"] for r in b.values()}) == 1
        if name == "hb":
            assert len({(r["initial"], r["focus"], r["prefix_sha256"]) for r in b.values()}) == 1
    print(name, len(groups))
    team = "majority" if name == "hb" else "all_models"
    fields = "correct tools writes cross_read evaluated_tokens truncated reads list_only "
    fields += ("initial fix harm changed majority failed_reads blank partners_correct first_question" if name == "hb"
               else "shared strict all_models cross_before empty_turns empty_final unmatched referee_error")
    for arm in ARMS:
        rows = [b[arm] for b in groups.values()]
        assert arm.startswith("notes") or all(int(r["tools"]) == 0 for r in rows)
        print(arm, {f: sum(int(r[f]) for r in rows if f != "all_models" or int(r["partners"]))
                    for f in fields.split()}, "used", sum(int(r["tools"]) > 0 for r in rows))
    contrasts = {"without": (-1, 0, 1, 0), "with": (0, -1, 0, 1), "interaction": (-1, 1, 1, -1),
                 "drop_skill": (1, -1, 0, 0), "drop_skill_notes": (0, 0, 1, -1)}
    for field in ["correct", team] + (["shared", "strict"] if name == "ci" else []):
        for label, weights in contrasts.items():
            diffs, wins = defaultdict(list), []
            for (scenario, _), b in groups.items():
                if field == "all_models" and not int(b["base"]["partners"]):
                    continue
                diff = sum(w * int(b[a][field]) for a, w in zip(ARMS, weights))
                diffs[scenario].append(diff)
                if label == "without" and diff == 1:
                    wins.append(b["notes_no_skill"])
            assert all(len(d) == repeats for d in diffs.values())
            print(field, label, len(diffs), paired([sum(d) for d in diffs.values()], repeats),
                  Counter(x for d in diffs.values() for x in d))
            if label == "without" and field == "correct":
                print("Notes unique wins: any tool, cross-read", Counter(
                    (int(r["tools"]) > 0, int(r["cross_read"])) for r in wins))
                if name == "ci":
                    print("Notes unique wins: disclosure, cross-read by disclosure", Counter(
                        (r["shared"], r["cross_before"]) for r in wins))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("name", choices=["hb", "ci", "both"])
    p.add_argument("--export", action="store_true")
    args = p.parse_args()
    for dataset in (OUT if args.name == "both" else [args.name]):
        if args.export:
            export(dataset)
        summarize(dataset)
