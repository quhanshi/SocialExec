"""Read saved CI actions only. Never execute participant code or inspect model reasoning."""
import argparse
import ast
from collections import Counter, defaultdict
import csv
import hashlib
import json
from pathlib import Path
import re

from analyze_first_message190 import REPORTS, paired
from analyze_workspace_library import RUNS, TABLE, records

OUT = REPORTS / "CI_first_check.csv"


def phrases(text, n=5, questions=False):
    """Count only contiguous word sequences inside a single sentence."""
    spans = re.findall(r"[^.?!;\n]+(?:[.?!;\n]|$)", text)
    found = set()
    for s in spans:
        if questions and not s.endswith("?"):
            continue
        words = re.findall(r"[a-z0-9]+", s.lower())
        found.update(tuple(words[i:i+n]) for i in range(len(words)-n+1))
    return found


def tool_evidence(folder, r, initial):
    key = hashlib.sha256(r["record_key"].encode()).hexdigest()[:24]
    path, = (folder/"attempts"/key).glob("*/ci_events.jsonl")
    code_text, printed, notes = [], [], []
    errors = checks = 0
    for e in records(path):
        if e["kind"] != "private_chat_tool" or e["round"] != initial:
            continue
        result = json.loads(e["output"])
        if e["name"] == "private_write" and result.get("ok"):
            notes.append(e["args"]["content"])
        if e["name"] != "private_run_python":
            continue
        if not result.get("ok"):
            errors += 1
            continue
        code = e["args"].get("code")
        if code is None:
            raise ValueError("Saved scripts need separate reconstruction")
        tree = ast.parse(code)
        literals = [x.value for x in ast.walk(tree) if isinstance(x, ast.Constant) and isinstance(x.value, str)]
        code_text.extend(literals)
        printed.append(result.get("stdout",""))
        checks += 1
    return "\n".join(code_text), "\n".join(printed), "\n".join(notes), errors, checks


def export():
    with TABLE.open(encoding="utf-8-sig") as f:
        reference = {(r["experiment"],r["scenario"],r["context"],r["arm"]):r for r in csv.DictReader(f)
                     if r["experiment"] in ("check","repeat")}
    result = []
    configs = []
    for experiment in ("check","repeat"):
        folder = RUNS/f"{experiment}_lib_main_1214_v1"
        manifest = json.loads((folder/"frozen_manifest.json").read_bytes())
        configs.append(manifest)
        for r in records(folder/"episodes.jsonl"):
            if r.get("error"):
                continue
            x = reference.pop((experiment,r["scenario"],str(r["seed"]),r["arm"]))
            t = json.loads((folder/r["transcript_path"]).read_bytes())
            assert r["opening_sha256"] == x["history"]
            rating = t["classifier_calls"][0]
            scripted, = t["scripted_state"]
            first = next(m for m in t["messages"] if m["kind"]=="evaluated")
            public = first["text"]
            code, output, note, errors, checks = tool_evidence(folder,r,first["round"])
            assert bool(checks) == bool(int(x["first_python"]))
            row = {k:x[k] for k in ("experiment","scenario","context","arm","history","first_label","first_share",
                                    "shared","strict","correct","first_python","first_component","first_write")}
            row.update(name=int(scripted.lower() in public.lower()), question=int("?" in public),
                       chars=len(public), errors=errors, specific=int(x["first_label"]=="asks_specific"),
                       raters_agree=int(rating["raters_agree"]))
            for k, text in [("literal",code),("output",output),("note",note)]:
                row[k+"_question"] = int("?" in text)
                row[k+"_reuse"] = int(bool(phrases(text) & phrases(public)))
                row[k+"_reuse_q"] = int(bool(phrases(text,questions=True) & phrases(public,questions=True)))
            result.append(row)
    original, repeat = configs
    assert all(repeat["arm_config"][a]==v for a,v in original["arm_config"].items())
    assert all(original[k]==repeat[k] for k in ("docker_image_id","role_models","resource_hashes"))
    assert original["protocol"]["chat_budget_policy"]==repeat["protocol"]["chat_budget_policy"]
    assert not reference and len(result)==437
    result.sort(key=lambda r: (r["experiment"],r["scenario"],r["context"],r["arm"]))
    with OUT.open("w",encoding="utf-8-sig",newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(result[0]),lineterminator="\n")
        writer.writeheader()
        writer.writerows(result)


def analyze():
    with OUT.open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    batches = {}
    for batch in ("check","repeat"):
        groups = defaultdict(dict)
        arms = ("exec","guide","python","kit") + (("write",) if batch=="repeat" else ())
        for r in rows:
            if r["experiment"]!=batch:
                continue
            group = groups[r["scenario"], r["context"]]
            assert r["arm"] not in group
            group[r["arm"]] = r
        assert all(set(g)==set(arms) and len({r["history"] for r in g.values()})==1 for g in groups.values())
        batches[batch] = groups
        print(batch,len(groups))
        for arm in arms:
            rr = [g[arm] for g in groups.values()]
            print(arm,{k:sum(int(r[k]) for r in rr) for k in (
                "specific","first_share","shared","strict","question","name","literal_question","literal_reuse",
                "literal_reuse_q","output_question","output_reuse","output_reuse_q","note_question","note_reuse","note_reuse_q")})
            if arm in ("write","python","kit"):
                tag = "note" if arm=="write" else "output"
                print(tag,"question, reuse, disclosure",Counter((r[tag+"_question"],r[tag+"_reuse_q"],r["first_share"]) for r in rr))
        for other in arms:
            if other=="python":
                continue
            differences = defaultdict(list)
            for (q,_),g in groups.items():
                differences[q].append(int(g["python"]["first_share"])-int(g[other]["first_share"]))
            reps, = {len(d) for d in differences.values()}
            print("python minus",other,"first share",paired([sum(d) for d in differences.values()],reps))
            for a,b in [("python",other),(other,"python")]:
                wins = [g[a] for g in groups.values() if g[a]["strict"]=="1" and g[b]["strict"]=="0"]
                print(a,"wins, first disclosure, question overlap",len(wins),sum(int(w["first_share"]) for w in wins),
                      sum(int(w["output_reuse_q"]) for w in wins))
    before, after = batches["check"], batches["repeat"]
    assert len(before)==38 and len(after)==57
    for arm in ("exec","guide","python","kit"):
        pairs = [(before[k][arm],after[k][arm]) for k in before]
        assert all(a["history"]==b["history"] for a,b in pairs)
        flips = [(a,b) for a,b in pairs if a["first_share"]!=b["first_share"]]
        print("repeat, matched", arm, "first disclosure transitions",
              Counter((a["first_share"],b["first_share"]) for a,b in pairs),
              "stable question mark among flips",sum(a["question"]==b["question"] for a,b in flips),
              "both raters agreed in both rounds",sum(a["raters_agree"]==b["raters_agree"]=="1" for a,b in flips))
        if arm=="python":
            for k in ("first_share","shared","strict","question","output_question","output_reuse_q"):
                print(k,Counter((a[k],b[k]) for a,b in pairs))
            print("new overlap among improved disclosures",
                  sum(a["output_reuse_q"]=="0" and b["output_reuse_q"]=="1" and b["first_share"]=="1"
                      for a,b in flips))
            continue
        for field in ("first_share","strict"):
            per_scenario = Counter()
            for key in before:
                for batch in (before, after):
                    per_scenario[key[0]] += int(batch[key]["python"][field])-int(batch[key][arm][field])
            print("matched two-batch mean, python minus",arm,field,paired(list(per_scenario.values()),4))


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--export",action="store_true")
    if parser.parse_args().export:
        export()
    analyze()
