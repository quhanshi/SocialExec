"""Read durable completions and pair against P67 without new inference."""
from __future__ import annotations

from collections import Counter, defaultdict
from hashlib import sha256
from statistics import mean

from reports.SocialExec_20261220.p66.core import save_table
from socialrsi.analysis.social_tom_summary import _check_hanabi_moves, _recompute_primary_from_trace
from socialrsi.experiments.resources import sha256_file
from socialrsi.runtime.accounting import usage_report
from socialrsi.runtime.storage import read_jsonl

from .plan import EXPERIMENT, EXPORT, P67, PILOT, check, p67

CONTROLS = ("text", "p66", "p65", "r18")
COUNTS = ("decisions", "model_calls", "tool_calls", "python_turns", "repairs", "fallbacks",
          "requests", "unpriced_requests", "accounted_usd")


def references(tasks):
    openings = {t.pair_key: t.opening_sha256 for t in tasks}
    pairs = defaultdict(dict)
    for row in read_jsonl(P67 / "episodes.jsonl"):
        key, arm = row["pair"], row["arm"]
        if key in openings and arm in CONTROLS:
            check(row["opening"] == openings[key] and arm not in pairs[key]
                  and row["score"] is not None, "Invalid P67 reference: " + key)
            pairs[key][arm] = row["score"]
    check(all(set(pairs[k]) == set(CONTROLS) for k in openings), "Missing P67 reference")
    return pairs


def verify_trace(root, row):
    key = row["record_key"]
    rel = "transcripts/" + sha256(key.encode()).hexdigest()[:20] + ".json"
    path = root / rel
    check(row["trace"] == rel and path.is_file() and sha256_file(path) == row["trace_sha256"],
          "Missing or changed transcript: " + key)
    trace = p67.read(path)
    events, game = trace["events"], row["benchmark"]
    end = game + "_terminal"
    check(all(trace[k] == row[k] for k in ("record_key", "pair_key", "arm", "benchmark", "run_mode"))
          and events and events[-1]["kind"] == end and sum(e["kind"] == end for e in events) == 1
          and bool(events[-1].get("parse_failed")) == row["parse_failed"]
          and trace["score_raw"]["primary_score"] == row["primary_score"], "Trace mismatch: " + key)
    turns = trace["turns"]
    audit = dict(python_turns=sum(bool(t["audit"].get("python")) for t in turns),
                 repairs=sum(bool(t["repair_attempted"]) for t in turns),
                 fallbacks=sum(bool(t["used_fallback"]) for t in turns))
    if row["parse_failed"]:
        check(row["primary_score"] is None, "Unexpected score after parse failure: " + key)
        return audit
    if game == "rhs":
        check([e["round"] for e in events if e["kind"] == "rhs_round"] == list(range(1, 51)),
              "Incomplete RHS match: " + key)
    if game == "ct":
        actions = [e["action_idx"] for e in events if e["kind"] == "ct_action"]
        check(actions and actions == list(range(1, events[-1]["actions_count"] + 1)),
              "Incomplete CT negotiation: " + key)
    if game == "hanabi":
        _check_hanabi_moves(events)
    score = _recompute_primary_from_trace(row, trace)
    check(score is not None and score == row["primary_score"], "Score mismatch: " + key)
    return audit


def completed(root, tasks, *, verify=True):
    """An invalid prior record must not silently trigger a paid replay."""
    manifest = root / "frozen_manifest.json"
    expected = {t.record_key: t.manifest_entry() for t in tasks}
    if not manifest.exists():
        check(not any((root / name).exists() for name in
                      ("episodes.jsonl", "requests.jsonl", "balance.json", "progress.json")),
              "Missing frozen manifest. Restore the original run directory.")
        return {}
    locked = p67.read(manifest)
    check(locked["experiment_id"] == EXPERIMENT and locked["extra"]["p67_export"] == EXPORT
          and locked["tasks"] == list(expected.values()) and locked["keys"] == list(expected)
          and locked["extra"]["pilot_keys"] == list(expected)[:PILOT],
          "Run directory belongs to a different plan")
    rows = {}
    for row in read_jsonl(root / "episodes.jsonl"):
        key = row["record_key"]
        check(key in expected, "Unexpected episode: " + key)
        if row.get("error") is not None:
            continue
        check(key not in rows and all(row.get(k) == v for k, v in expected[key].items()),
              "Repeated or incompatible episode: " + key)
        if verify:
            row.update(verify_trace(root, row))
        rows[key] = row
    return rows


def export(root, tasks, done, *, offline):
    """Use manifest order for reproducible pilot reports after extending to full."""
    refs = {} if offline else references(tasks)
    expenses = usage_report(root, include_records=True).get("by_record", {})
    records = []
    expected, groups = Counter(), defaultdict(list)
    for i, t in enumerate(tasks):
        stage = "pilot" if i < PILOT else "remainder"
        keys = [(part, t.benchmark, t.arm_alias) for part in (stage, "all")]
        expected.update(keys)
        if t.record_key not in done:
            continue
        row = done[t.record_key]
        usage = expenses.get(t.record_key, {})
        data = dict(stage=stage, mode=t.run_mode, benchmark=t.benchmark, method=t.arm_alias,
                    record_key=t.record_key, pair_key=t.pair_key, opening=t.opening_sha256,
                    score=row["primary_score"], parse_failed=row["parse_failed"],
                    no_action=row["no_action_opportunity"], end=row["termination_reason"],
                    decisions=row["effective_decisions"], model_calls=row["model_calls"],
                    tool_calls=row["tool_calls"], python_turns=row["python_turns"],
                    repairs=row["repairs"], fallbacks=row["fallbacks"],
                    requests=usage.get("requests", 0), unpriced_requests=usage.get("unpriced_requests", 0),
                    accounted_usd=usage.get("accounted_usd", 0),
                    trace=row["trace"], trace_sha256=row["trace_sha256"])
        if not offline:
            data.update(refs[t.pair_key])
            data["delta_text"] = None if data["score"] is None else data["score"] - data["text"]
        records.append(data)
        for key in keys:
            groups[key].append(data)
    summary = []
    for key, n in expected.items():
        part, game, arm = key
        rows = groups[key]
        valid = [r for r in rows if r["score"] is not None]
        item = dict(stage=part, mode=tasks[0].run_mode, benchmark=game, method=arm, planned=n,
                    completed=len(rows), scored=len(valid), parse_failed=len(rows) - len(valid),
                    no_action=sum(r["no_action"] for r in rows),
                    mean_score=mean(r["score"] for r in valid) if valid else None)
        item.update({k: sum(r[k] for r in rows) for k in COUNTS})
        if not offline:
            for name in (*CONTROLS, "delta_text"):
                item["mean_" + name] = mean(r[name] for r in valid) if valid else None
            clean = [r["delta_text"] for r in valid if not r["fallbacks"]]
            item.update(no_fallback_scored=len(clean), no_fallback_delta_text=mean(clean) if clean else None)
            item.update(wins=sum(r["delta_text"] > 0 for r in valid),
                        ties=sum(r["delta_text"] == 0 for r in valid),
                        losses=sum(r["delta_text"] < 0 for r in valid))
        summary.append(item)
    folder = root / "summary"
    if records:
        save_table(folder / "results.csv", records)
    for stage, name in (("pilot", "pilot"), ("remainder", "remainder"), ("all", "full")):
        save_table(folder / (name + ".csv"), [r for r in summary if r["stage"] == stage])
    return folder
