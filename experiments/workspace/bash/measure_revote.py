"""Paired estimates for the 2 x 2 fixed-discussion diagnostic."""
from collections import Counter, defaultdict
from hashlib import sha256
import json
from pathlib import Path
from random import Random
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))
import social_revote as rev
from measure_social import check, read, write, OUT, TOKENS, project, input_files


def load():
    p = rev.DIRECTORY
    tasks, refs, contexts = rev.design()
    spec = json.loads((p/"frozen_manifest.json").read_bytes())
    expected = rev.manifest(tasks, refs, spec["docker"])
    check(all(spec[k] == json.loads(json.dumps(v)) for k,v in expected.items()), "Unexpected plan")
    by_key = {t.record_key:t for t in tasks}
    requests = defaultdict(dict)
    for req in read(p/"requests.jsonl"):
        requests[req["record_key"]].setdefault(req["attempt_id"], []).append(req)
    rows = []
    for r in read(p/"episodes.jsonl"):
        if r.get("error"):
            continue
        key = r["record_key"]
        t = by_key.pop(key)
        system, history, view, adapter, state = contexts[key]
        tr = json.loads((p/r["trace"]).read_bytes())
        check(tr["key"] == key and refs[key] == tr["context"], "Discussion mismatch")
        check(t.arm == r["source"] and t.seed == r["seed"] and t.question.id == r["question"], "Opening")
        journal = requests[key].popitem()[1]
        check(len(journal) == r["model_calls"] and all(req["ok"] for req in journal), "Journal")
        check(set(tr["votes"]) == set("AC"), "Missing branch")
        total = Counter()
        for arm, v in tr["votes"].items():
            used = Counter()
            answer = None
            for i, turn in enumerate(v["turns"]):
                check(turn["seat"] == t.focus and turn["phase"] == "final_vote", "Wrong endpoint")
                check(answer is None and i < 3 and bool(turn["workspace_hint"]) == (arm == "C" and not i),
                      "Unexpected retry or tool condition")
                if turn["audit"]:
                    check(arm == "C" and not i and turn["private_step"] == 16, "Wrong tool user")
                    data = project("hb", view, system, history, 16)
                    hashes = {k:sha256(x).hexdigest() for k,x in input_files(**data).items()}
                    check(all(a["input_sha256"] == hashes for a in turn["audit"]), "Visible files changed")
                for k in TOKENS:
                    check(sum(c[k] for c in turn["call_records"]) == turn["budget"][k], "Wrong usage")
                    used[k] += turn["budget"][k]
                used["bash_calls"] += len(turn["audit"])
                used["python_calls"] += turn["budget"]["python_exec_calls"]
                try:
                    answer = adapter.parse_action(state, turn["public"]).payload["vote"]
                except ValueError:
                    answer = None
            correct = int(answer == t.question.correct_answer)
            check(answer == v["answer"] and correct == v["correct"] == r[arm.lower()], "Wrong score")
            total.update(used)
            rows.append(dict(key=key, question=t.question.id, seed=t.seed, source=t.arm, arm=arm,
                             correct=correct, invalid=int(answer is None), retries=len(v["turns"])-1, **used))
        for k in TOKENS:
            check(sum(item["usage"][k] for item in journal) == r[k] == total[k], "Usage mismatch")
    check(not by_key, "Incomplete batch")
    return sorted(rows, key=lambda r:(r["key"],r["arm"]))


def estimates(rows):
    matches = defaultdict(dict)
    for r in rows:
        matches[r["question"],r["seed"]][r["source"]+r["arm"]] = r["correct"]
    check(len(matches) == 212 and all(len(g) == 4 for g in matches.values()), "Missing comparison")
    effects = []
    for name, weights in [
        ("access", (-.5,.5,-.5,.5)), ("source", (-.5,-.5,.5,.5)),
        ("interaction", (1,-1,-1,1)), ("access_on_A", (-1,1,0,0)), ("access_on_C", (0,0,-1,1)),
        ("source_at_A", (-1,0,1,0)), ("source_at_C", (0,-1,0,1)), ("diagonal", (-1,0,0,1))
    ]:
        grouped = defaultdict(list)
        for (q,seed), g in matches.items():
            grouped[q].append(sum(g[k]*w for k,w in zip(("AA","AC","CA","CC"), weights)))
        d = [sum(v)/len(v) for _,v in sorted(grouped.items())]
        n = len(d)
        check(n == 53 and all(len(v) == 4 for v in grouped.values()), "Unbalanced sample")
        rng = Random(121838)
        boot = sorted(sum(rng.choices(d,k=n))*100/n for _ in range(10000))
        effects.append(dict(contrast=name, questions=n, delta_pp=round(100*sum(d)/n,2),
                            lo=round(boot[249],2), hi=round(boot[9749],2)))
    return effects


def main():
    rows = load()
    results = estimates(rows)
    write(OUT/"revote.csv", rows)
    write(OUT/"revote_effects.csv", results)
    for source in "AC":
        for arm in "AC":
            g = [r for r in rows if r["source"] == source and r["arm"] == arm]
            print(source, arm, len(g), sum(r["correct"] for r in g), sum(r["bash_calls"] for r in g))
    print(results[:3])


if __name__ == "__main__":
    main()
