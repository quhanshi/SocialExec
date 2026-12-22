"""Offline P64 integrity checks and descriptive tables. Never import the policies."""
from __future__ import annotations

import ast
from collections import Counter
import csv
import json
from statistics import fmean

from .evaluate import HERE, ROOT, actor_seed, cases, read, shape_control
from .generate import RULES, SYSTEM, digest, sha256_file, source_from
from .recover import repaired

RUNS = ROOT / "runs/socialexec_p64"
WAVES = ("synthesis", "followup1", "followup2")
STAGES = ("programs", "repairs", "shape")


def save_csv(name, rows):
    with (HERE/name).open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def cli_checks():
    """Optional local CLI evidence. Keep these smoke runs outside the paired analysis."""
    from socialrsi.agents.social_tom.baseline_specs import LOCAL_METHODS

    results = []
    for name in ("ct/p64_frozen_check_02", "ct/p64_ct_focal_smoke_03",
                 "rhs/p64_seat_smoke_01", "rhs/p64_sealed_check_v1", "hanabi/p64_rule_smoke_01"):
        folder = ROOT/"runs"/name
        progress = read(folder/"progress.json")
        assert progress["state"] == "completed" and progress["usage"]["requests"] == 0
        assert not (folder/"requests.jsonl").read_bytes().strip()
        for line in (folder/"episodes.jsonl").read_bytes().splitlines():
            row = json.loads(line)
            assert row["model_free"] and not row["model_calls"]
            trace = read(folder/row["trace"])
            assert all(not turn["budget"]["model_calls"] for turn in trace["turns"])
            if row["parse_failed"]:
                assert row["program_sha256"] == read(HERE/"programs/ct-01.json")["sha256"]
                assert row["primary_score"] is None
            results.append(dict(run=name, **{k:row.get(k) for k in (
                "benchmark","arm","arm_alias","item_id","evaluated_seat","other_roles","model_calls",
                "effective_decisions","parse_failed","termination_reason","program_sha256")},
                trace_sha256=sha256_file(folder/row["trace"])))
    assert {r["arm"] for r in results if not r["parse_failed"]} == LOCAL_METHODS
    save_csv("local_checks.csv", results)


def mean(xs):
    values = list(xs)
    return round(fmean(values), 6) if values else None


def requests():
    ledger, success = [], {}
    for wave in WAVES:
        records = [json.loads(line) for line in (RUNS/wave/"requests.jsonl").read_bytes().splitlines()]
        for i, r in enumerate(records, 1):
            key = r["record_key"]
            if r["ok"]:
                assert (wave, key) not in success and r["cost_origin"] == "provider_reported"
                success[wave, key] = r
            else:
                assert r["cost_usd"] is None and r["usage"]["output_tokens"] is None
            ledger.append(dict(wave=wave, log_row=i, key=key, ok=r["ok"], status=r["status_code"],
                               duration_s=round(r["latency_s"], 3), cost_usd=r["cost_usd"],
                               **{k: r["usage"].get(k) if r["ok"] else None for k in
                                  ("input_tokens", "output_tokens", "reasoning_tokens", "cached_input_tokens")}))
    return ledger, success


def check_archives():
    prompts = read(HERE/"prompts.json")
    assert prompts["plan_sha256"] == sha256_file(HERE/"PLAN.md")
    assert prompts["generator_sha256"] == sha256_file(HERE/"generate.py")
    assert prompts["prompts"] == {"system": SYSTEM, "games": RULES}
    followup = read(HERE/"followup1.json")
    assert followup["source"] == sha256_file(HERE/"recover.py")
    last = read(HERE/"followup2.json")
    for path, sha in last["hashes"].items():
        assert sha == sha256_file(HERE/path)
    keys = {t["record_key"] for t in prompts["tasks"]}
    assert len(keys) == 9 and keys == {p.stem for p in (HERE/"programs").glob("*.json")}
    edits = {d["record_key"] for d in followup["tasks"] + last["tasks"] if d["parent"]}
    assert len(edits) == 4 and edits == {p.stem for p in (HERE/"repairs").glob("*.json")}
    assert read(HERE/"shape/ct-03.json") == shape_control()
    return {(batch, d["record_key"]): d for batch, plan in zip(WAVES, (prompts, followup, last))
            for d in plan["tasks"]}


def check_program(entry, stage, tasks, success):
    key, source = entry["record_key"], entry["source"]
    assert entry["sha256"] == digest(source)
    if stage == "shape":
        assert entry == shape_control()
        return None
    wave = entry.get("batch", "synthesis")
    job = tasks[wave, key]
    req = success.pop((wave, key))
    raw = read(RUNS/wave/"responses"/(key+".json"))
    assert req["usage"] == raw["usage"] == entry["usage"]
    assert req["model"] == job["model"] == entry["model"] == "deepseek-v4.1-flash-1214"
    assert entry["max_tokens"] == job["max_tokens"] == 32768
    assert entry["reasoning_effort"] == job["reasoning_effort"] == "low"
    assert raw["finish_reason"] == entry["finish_reason"]
    text = raw["text"]
    assert digest(text) == entry["raw_sha256"]
    system, user = job.get("system", SYSTEM), job.get("user", RULES[entry["benchmark"]])
    assert digest(system+"\n"+user) == entry["prompt_sha256"]
    if stage == "programs":
        assert not entry.get("parent") and system == SYSTEM and user == RULES[entry["benchmark"]]
        assert source_from(text) == source
    else:
        parent = read(HERE/"programs"/(key+".json"))
        assert entry["parent"] == job["parent"] == parent["sha256"]
        expected = (repaired(text, parent) if wave == "followup1"
                    else job["prefix"] + source_from(text))
        assert expected == source
    return round(req["latency_s"], 3)


def inspect_source(entry):
    source = entry["source"]
    if not source.strip():
        return "empty"
    if entry.get("finish_reason") == "length":
        return "truncated"
    tree = ast.parse(source)
    assert any(isinstance(fn, ast.FunctionDef) and fn.name == "decide" for fn in tree.body)
    return "complete"


def switches(actions):
    return sum(a["action"] != b["action"] for a, b in zip(actions, actions[1:]))


def kind(a):
    t = a["action_type"]
    return "HINT" if t.startswith("REVEAL") else t

def condition(stage, e, t, ref, script, d):
    """Cross-check every condition, including fail-fast trials, against the two frozen inputs."""
    game, pair = t["benchmark"], t["pair_key"]
    assert d["key"] == e["record_key"] and d["program_sha256"] == e["sha256"]
    assert pair == d["pair"] == ref["pair"] == script["pair"]
    assert d["actor_seed"] == actor_seed(t) and d["opening"] == t["opening_sha256"]
    assert (d["game"], d["seat"], d["item"], d["other"]) == (
        game, t["evaluated_seat"], t["item_id"], t["other_roles"])
    assert d["script_score"] == float(script["score"]) == float(ref["script"])
    assert d["text_score"] == float(ref["text"]) and d["r18_score"] == float(ref["candidate"])
    fixed, live = d["fixed"], d["moves"]
    assert len(fixed) <= d["fixed_n"] == int(script["decisions"])
    assert all(f["policy_sha256"] == e["sha256"] for f in fixed+live)
    assert all(m["actor_seed"] == d["actor_seed"] and m["model_free"] for m in live)
    assert all(f["match"] == (f["valid"] and f["expected"] == f["proposed"]) for f in fixed)
    if d["score"] is not None:
        assert len(fixed) == d["fixed_n"] and all(f["valid"] for f in fixed)
        assert live[0]["move"] == fixed[0]["proposed"] and all(m["move"] is not None for m in live)
    else:
        assert d["status"] == "invalid_initial_action" and not live and not fixed[0]["valid"]
    first = next((i for i, f in enumerate(fixed, 1) if f["valid"] and not f["match"]), None)
    error = fixed[0].get("program_error", "").strip()
    rhs = game == "rhs"
    return dict(stage=stage, key=e["record_key"], game=game, pair=pair, other=d["other"],
                item=d["item"], seat=d["seat"], split=ref["split"], status=d["status"],
                error=error.splitlines()[-1] if error else "", score=d["score"],
                script=d["script_score"], script_status=script["termination"],
                r18_model=d["r18_score"], text=d["text_score"],
                delta=None if not live else d["score"]-d["script_score"],
                first_different_decision=first, fixed_n=d["fixed_n"],
                fixed_valid=sum(f["valid"] for f in fixed), fixed_same=sum(f["match"] for f in fixed),
                live_decisions=len(live), live_switches=switches([m["move"] for m in live]) if rhs else None,
                script_switches=switches([f["expected"] for f in fixed]) if rhs else None,
                live_python_s=round(sum(m["python_exec_s"] for m in live), 4) if live else None,
                fixed_python_s=round(sum(f["python_exec_s"] for f in fixed), 4),
                opening=d["opening"], program_sha256=d["program_sha256"])


def program(stage, e, latency, form, rows):
    valid = [r for r in rows if r["score"] is not None]
    transitions = [r for r in valid if r["game"] == "rhs" and r["other"] == "WSLS"]
    lines = e["source"].splitlines()
    return dict(stage=stage, key=e["record_key"], game=e["benchmark"],
                edit=e.get("mode", "patch" if stage == "repairs" else "first_return"),
                lines=len(lines), nonblank_noncomment=sum(bool(s.strip()) and not s.lstrip().startswith(("#", chr(96)*3))
                                                         for s in lines),
                form=form, finish_reason=e.get("finish_reason"), output_tokens=e.get("usage", {}).get("output_tokens"),
                reasoning_tokens=e.get("usage", {}).get("reasoning_tokens"), response_s=latency,
                attempted=len(rows), completed=len(valid),
                runnable=form == "complete" and bool(rows) and len(valid) == len(rows),
                fixed_n=sum(r["fixed_n"] for r in rows),
                fixed_valid=sum(r["fixed_valid"] for r in rows), fixed_same=sum(r["fixed_same"] for r in rows),
                live_moves=sum(r["live_decisions"] for r in valid),
                live_python_s=round(sum(r["live_python_s"] for r in valid), 4) if valid else None,
                score=mean(r["score"] for r in valid), script=mean(r["script"] for r in valid),
                delta=mean(r["delta"] for r in valid),
                won=sum(r["delta"]>0 for r in valid), tied=sum(r["delta"]==0 for r in valid),
                lost=sum(r["delta"]<0 for r in valid),
                wsls_switches=sum(r["live_switches"] for r in transitions) if transitions else None,
                wsls_score=mean(r["score"] for r in transitions),
                tom2_score=mean(r["score"] for r in valid if r["game"] == "rhs" and r["other"] == "ToM2"),
                parent=e.get("parent"), sha256=e["sha256"])


def aggregate(rows):
    return dict(samples=len({r["key"] for r in rows}), conditions=len({r["pair"] for r in rows}),
                n=len(rows), score=mean(r["score"] for r in rows),
                script=mean(r["script"] for r in rows), full_r18=mean(r["r18_model"] for r in rows),
                text=mean(r["text"] for r in rows), delta=mean(r["delta"] for r in rows),
                fixed_same=sum(r["fixed_same"] for r in rows), fixed_valid=sum(r["fixed_valid"] for r in rows),
                live_moves=sum(r["live_decisions"] for r in rows),
                live_status=dict(Counter(r["status"] for r in rows)))

def main():
    ledger, success = requests()
    tasks = check_archives()
    with (HERE.parent/"p63/v01/script.csv").open(encoding="utf-8-sig") as f:
        scripts = {r["pair"]: r for r in csv.DictReader(f)}
    games = {game: cases(game) for game in RULES}
    programs, conditions, traces = [], [], []
    for stage in STAGES:
        for path in sorted((HERE/stage).glob("*.json")):
            e = read(path)
            assert e["record_key"] == path.stem
            latency = check_program(e, stage, tasks, success)
            form = inspect_source(e)
            files = sorted((RUNS/("test_"+stage)/path.stem).glob("*.json"))
            group = []
            if form == "complete":
                expected = games[e["benchmark"]]
                assert len(files) == len(expected)
                data = {d["pair"]: d for d in map(read, files)}
                for t, ref in expected:
                    d = data[t["pair_key"]]
                    row = condition(stage, e, t, ref, scripts[d["pair"]], d)
                    group.append(row)
                    traces.append(dict(stage=stage, **d))
            else:
                assert not files
            conditions.extend(group)
            programs.append(program(stage, e, latency, form, group))
            if e["source"]:
                listing = HERE/"listings"/(stage+"_"+path.stem+".py.txt")
                listing.parent.mkdir(exist_ok=True)
                listing.write_bytes(e["source"].encode("utf-8"))
    image, = {d["image"] for d in traces}
    assert not success, "Unaccounted response"
    assert sum(r["ok"] for r in ledger) == len(programs) - 1 == 13
    valid = [r for r in conditions if r["score"] is not None]
    comparisons = {}
    for stage in STAGES:
        for game in games:
            rows = [r for r in valid if r["stage"] == stage and r["game"] == game]
            if rows:
                comparisons[f"{stage}/{game}"] = aggregate(rows)
                for other in sorted({r["other"] for r in rows}):
                    comparisons[f"{stage}/{game}/{other}"] = aggregate(
                        [r for r in rows if r["other"] == other])
    matrices = {}
    for t in traces:
        if t["game"] == "hanabi":
            mat = Counter(kind(f["expected"])+"->"+kind(f["proposed"]) for f in t["fixed"])
            matrices.setdefault(t["key"], Counter()).update(mat)
    summary = dict(image=image, unique_pairs=len({r["pair"] for r in conditions}),
                   validated_responses=sum(r["ok"] for r in ledger), requests=len(ledger),
                   unknown_cost_requests=sum(r["cost_usd"] is None for r in ledger),
                   known_usd=round(sum(r["cost_usd"] or 0 for r in ledger), 9),
                   tokens={k:sum(r[k] or 0 for r in ledger)
                           for k in ("input_tokens", "output_tokens", "reasoning_tokens")},
                   first_return_complete=sum(r["stage"]=="programs" and r["runnable"] for r in programs),
                   after_model_followup=sum(r["stage"]!="shape" and r["runnable"] for r in programs),
                   first_return_truncations=sum(r["stage"]=="programs" and r["finish_reason"]=="length"
                                                for r in programs),
                   hanabi_fixed_script_to_program=matrices, comparisons=comparisons)
    save_csv("ledger.csv", ledger)
    save_csv("programs.csv", programs)
    save_csv("conditions.csv", conditions)
    with (HERE/"traces.jsonl").open("w", encoding="utf-8", newline="\n") as f:
        for row in traces:
            f.write(json.dumps(row, ensure_ascii=False, separators=(",", ":"))+"\n")
    (HERE/"summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2)+"\n",
                                    encoding="utf-8", newline="\n")
    print(len(programs), "versions,", len(conditions), "attempted conditions,", len(valid), "completed")
    print({k:v for k,v in summary.items() if k != "comparisons"})
    for name, v in comparisons.items():
        if name.count("/") == 1:
            print(name, v)


if __name__ == "__main__":
    main()
