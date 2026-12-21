"""Audit one fixed-prefix run and aggregate matched differences with equal case weights."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
import hashlib
from itertools import combinations
import json
import math
from pathlib import Path
from statistics import fmean

from socialrsi.agents.social_tom.workspace_c import domain_metrics
from socialrsi.analysis.loader import BatchValidationError, load_episode_report
from socialrsi.runtime.storage import read_jsonl, save_snapshot

TOKENS = ("input_tokens", "output_tokens", "reasoning_tokens")
BUDGET = (*TOKENS, "model_calls", "tool_calls")
USAGE = (*BUDGET, "used_tool", "bash_calls", *domain_metrics([]), "policy_calls", "program_submitted",
         "repair_attempted", "parse_failed")
DOCKER_QUEUE = ("docker_queue_measured_calls", "docker_queue_wait_s")
JOURNAL = ("requests", "failed_requests", "unknown_usage", *("journal_" + k for k in TOKENS),
           "cache_reported_requests", "cache_reported_input_tokens",
           "reported_cached_input_tokens", "reported_uncached_input_tokens")
PRIOR_FIELDS = ("prior_view_count", "prior_views_sha256")


def _require(condition, message):
    if not condition:
        raise BatchValidationError(message)


def _validate_plan(m, cases_file):
    prior_views = m["protocol_version"] == "screen_prefix_prior_views_v1"
    _require((prior_views or m["protocol_version"] == "screen_prefix_v1") and
             (m["experiment_id"], m["benchmark"], m["split"], m["run_mode"]) ==
             ("workspace/prefix", "prefix", "screen", "prefix_diagnostic"),
             "Expected a supported screen prefix diagnostic")
    cases = m["extra"]["cases"]
    if cases_file:
        labels = [s.strip() for s in cases_file.read_text(encoding="utf-8-sig").splitlines()
                  if s.strip() and not s.lstrip().startswith("#")]
        _require(list(cases) == labels, "Case selectors differ from the requested list")
    tasks = {t["record_key"]: t for t in m["tasks"]}
    _require(tasks and list(tasks) == m["keys"] and len(tasks) == len(m["tasks"]) == m["episodes"],
             "Empty, duplicate or inconsistent manifest keys")
    aliases = {a: m["method_notes"][a]["alias"] for a in m["arms"]}
    _require(len(set(aliases.values())) == len(m["arms"]), "Duplicate methods or aliases")
    seen, openings = set(), {}
    for key, task in tasks.items():
        label, rep, arm = task["case"], task["repeat"], task["arm"]
        _require(label in cases and arm in aliases and type(rep) is int and rep >= 0, f"Unexpected task {key}")
        batch, item, seat, partner, _, turn = label.split(":")
        bench = item.partition("_")[0]
        _require(batch in ("p1", "p2") and bench in ("ct", "rhs", "hanabi") and int(turn) > 0,
                 f"Invalid selector {label}")
        pair = f"prefix::{label}::r{rep}"
        expected = dict(record_key=f"{pair}::{arm}", pair_key=pair, arm_alias=aliases[arm],
                        benchmark=bench, item_id=item, evaluated_seat=seat, other_roles=partner,
                        turn=int(turn), split=m["split"], run_mode=m["run_mode"],
                        model=m["model"], reasoning_effort=m["effort"], smoke_probe_bash=False)
        if prior_views:
            count = (int(turn) - 1) // (1 if bench == "rhs" else 2)
            digest = cases[label].get("prior_views_sha256")
            _require(isinstance(digest, str) and len(digest) == 64 and set(digest) <= set("0123456789abcdef")
                     and cases[label].get("prior_view_count") == count and task.get("prior_view_count") == count
                     and task.get("prior_views_sha256") == digest, f"Prior views mismatch for {key}")
        else:
            _require(not any(k in cases[label] or k in task for k in PRIOR_FIELDS), "Unexpected prior views")
        _require(all(task[k] == v for k, v in expected.items()), f"Task identity mismatch for {key}")
        source = f"{bench}::{task['protocol_version']}::{item}::{seat}::{partner}::s{task['env_seed']}::r0::"
        _require(cases[label]["source_key"].startswith(source), f"Source mismatch for {key}")
        _require(openings.setdefault(label, task["opening_sha256"]) == task["opening_sha256"],
                 f"Mixed openings in {label}")
        seen.add((label, rep, arm))
    repeats = len({t["repeat"] for t in tasks.values()})
    _require(len(cases) * repeats == m["paired_units"] and
             seen == {(c, i, a) for c in cases for i in range(repeats) for a in aliases},
             "Incomplete case by repeat by arm grid")
    return tasks, list(aliases.values()), repeats


def _outcome(task, o, original):
    """Recheck local scoring invariants without touching the game or executing transcript code."""
    label, bench, turn = task["case"], task["benchmark"], task["turn"]
    done, score, reason = o["terminal"], o["terminal_score"], o["termination_reason"]
    _require(done is (score is not None) and done is (reason != "open"), f"Inconsistent terminal data {label}")
    fields = dict(terminal=int(done), terminal_score=score)
    own, reply = o["action"], o["reply"]
    if bench == "rhs":
        choice, opponent, p = o["choice"], o["opponent_choice"], o["p_win"]
        win = int((choice == opponent) == (task["evaluated_seat"] == "seeker"))
        same = choice == original["choice"]
        expected = original["p_win"] if same else 1 - original["p_win"]
        _require(choice in (0, 1) and own["action"] == choice and reply is None and
                 opponent == original["opponent_choice"] and opponent in (0, 1) and
                 o["payoff"] == 2 * win - 1 and 0 <= p <= 1 and math.isclose(p, expected, abs_tol=1e-12),
                 f"RHS simultaneous choice or probability mismatch {label}")
        _require(done == (turn == 50) and
                 (not done or score - o["payoff"] == original["terminal_score"] - original["payoff"]),
                 f"RHS terminal mismatch {label}")
        switched = o["switched"]
        _require((turn == 1 and switched is None) or (turn > 1 and isinstance(switched, bool) and
                 (switched == original["switched"]) == same), f"RHS switch mismatch {label}")
        return dict(**fields, choice=choice, opponent_choice=opponent, win=win, payoff=o["payoff"],
                    p_win=p, switched=None if switched is None else int(switched))
    index = "action_idx" if bench == "ct" else "turn"
    _require(own["player"] == task["evaluated_seat"] and own[index] == turn and
             (reply is not None or done) and
             (reply is None or (reply[index] == turn + 1 and reply["player"] != own["player"])),
             f"Branch outside the one-response horizon {label}")
    fields["reply_observed"] = int(reply is not None)
    if bench == "ct":
        action = own["outcome"]
        response = reply["outcome"] if reply else None
        deal = "accept" in (action, response)
        withdrew = "withdraw" in (action, response)
        cost = turn + int(reply is not None)
        expected = "deal_accepted" if deal else "withdrawn" if withdrew else "max_actions_100" if cost == 100 else "open"
        _require(action in ("accept", "withdraw", "propose") and reason == expected and
                 deal == o["deal_reached"] and (not reply or action == "propose") and
                 (not done or score == (o["focal_gain"] if deal else 0) - cost),
                 f"CT settlement mismatch {label}")
        return dict(**fields, accept=int(action == "accept"), propose=int(action == "propose"),
                    withdraw=int(action == "withdraw"), deal_reached=int(deal), withdrawn=int(withdrew),
                    partner_accept=int(response == "accept") if reply else None,
                    partner_withdraw=int(response == "withdraw") if reply else None,
                    partner_counter=int(response == "propose") if reply else None,
                    open_after_reply=int(not done), focal_gain=o["focal_gain"], other_gain=o["other_gain"])
    _require(bench == "hanabi", f"Unexpected benchmark {bench}")
    miss, critical = int(own["life_lost"]), int(own["critical_discard"])
    other_miss = int(reply["life_lost"]) if reply else None
    other_critical = int(reply["critical_discard"]) if reply else None
    total_misses = miss + (other_miss or 0)
    points = o["focal_points"] + (o["partner_points"] or 0)
    end = reply or own
    reference_end = original["reply"] or original["action"]
    for token, delta in (("information_tokens", "info_delta"), ("life_tokens", "life_delta")):
        _require(end[token] - o[delta] == reference_end[token] - original[delta], f"Hanabi token mismatch {label}")

    def play_point(event):
        return int(event["move"]["action_type"] == "PLAY" and not event["life_lost"]) if event else None

    _require(o["focal_miss"] == miss and o["partner_miss"] == other_miss and
             -o["life_delta"] == total_misses and o["critical_discards"] == critical + (other_critical or 0)
             and play_point(own) == o["focal_points"] and play_point(reply) == o["partner_points"] and
             (reason == "life_exhausted") == (end["life_tokens"] == 0) and
             (not done or score == (sum(end["fireworks"].values()) if end["life_tokens"] else 0)),
             f"Hanabi outcome mismatch {label}")
    move = own["move"]["action_type"]
    hint = move.startswith("REVEAL_")
    return dict(**fields, hint=int(hint), play=int(move == "PLAY"), discard=int(move == "DISCARD"),
                focal_miss=miss, partner_miss=other_miss, misses=total_misses, any_miss=int(total_misses > 0),
                partner_miss_after_hint=other_miss if hint else None, critical_discards=o["critical_discards"],
                focal_critical=critical, partner_critical=other_critical, life_delta=o["life_delta"],
                info_delta=o["info_delta"], life_exhausted=int(reason == "life_exhausted"),
                focal_points=o["focal_points"], partner_points=o["partner_points"], points=points)


def _details(o):
    return dict(termination_reason=o["termination_reason"],
                action=json.dumps(o["action"], separators=(",", ":")),
                reply=json.dumps(o["reply"], separators=(",", ":")) if o["reply"] else None)


def _audit_trace(root, task, row):
    key = task["record_key"]
    name = hashlib.sha256(json.dumps(key, sort_keys=True).encode()).hexdigest()[:20]
    _require(row["trace"] == f"transcripts/{name}.json", f"Transcript path mismatch {key}")
    trace = json.loads((root / row["trace"]).read_bytes())
    _require(all(row[k] == v == trace[k] for k, v in task.items()) and len(trace["turns"]) == 1
             and row["outcome"] == trace["outcome"] and row["parse_failed"] is (row["outcome"] is None),
             f"Task or outcome mismatch {key}")
    turn = trace["turns"][0]
    audit = turn["audit"]
    bash = audit.get("bash_audit", [])
    domain = domain_metrics(audit.get("domain_audit", []))
    _require(all(row.get(k, 0) == v for k, v in domain.items()), f"Domain usage mismatch {key}")
    _require(turn["seat_name"] == task["evaluated_seat"] and turn["round_no"] == task["turn"] and
             all(row[k] == turn["budget"][k] >= 0 for k in BUDGET) and row["bash_calls"] == len(bash)
             and row["repair_attempted"] == turn["repair_attempted"], f"Turn or usage mismatch {key}")
    waits = [entry.get("docker_queue_wait_s") for entry in bash]
    waits = [value for value in waits if type(value) in (int, float) and math.isfinite(value) and value >= 0]
    return {**{k: row[k] for k in BUDGET}, "used_tool": int(row["tool_calls"] > 0),
            "bash_calls": len(bash), **domain, "policy_calls": sum("policy_event" in entry for entry in bash),
             "docker_queue_measured_calls": len(waits),
             "docker_queue_wait_s": math.fsum(waits) if waits else None,
            "program_submitted": int(bool(audit.get("program_submitted"))),
            "repair_attempted": int(row["repair_attempted"]), "parse_failed": int(row["parse_failed"]),
            "error_category": turn.get("error_category") if row["parse_failed"] else None}


def _read_samples(root, tasks, cases):
    report = load_episode_report(root)
    _require(not report.duplicate_identical_valid, "Duplicate completed decision")
    errors = Counter(r["record_key"] for r in report.error_rows)
    attempts = Counter(r["record_key"] for r in read_jsonl(root / "attempt_errors.jsonl"))
    ledger = defaultdict(Counter)
    for request in read_jsonl(root / "requests.jsonl"):
        counts = ledger[request["record_key"]]
        usage = request.get("usage") or {}
        counts["requests"] += 1
        counts["failed_requests"] += int(not request["ok"])
        counts["unknown_usage"] += int(any(usage.get(k) is None for k in TOKENS[:2]))
        cached, total = usage.get("cached_input_tokens"), usage.get("input_tokens")
        if cached is not None and total is not None and 0 <= cached <= total:
            counts["cache_reported_requests"] += 1
            counts["cache_reported_input_tokens"] += total
            counts["reported_cached_input_tokens"] += cached
            counts["reported_uncached_input_tokens"] += total - cached
        for k in TOKENS:
            counts["journal_" + k] += usage.get(k) or 0
    _require((report.valid.keys() | errors.keys() | attempts.keys() | ledger.keys()) <= tasks.keys(),
             "Record outside the frozen manifest")
    samples, references, metrics = [], {}, {}
    for key, t in tasks.items():
        label, bench = t["case"], t["benchmark"]
        reference = cases[label]["original"]
        identity = dict(benchmark=bench, partner=t["other_roles"], case=label, seat=t["evaluated_seat"],
                        item=t["item_id"], turn=t["turn"])
        if label not in references:
            values = _outcome(t, reference, reference)
            metrics[bench] = (*values, *USAGE)
            references[label] = {**identity, "visible_sha256": cases[label]["visible_sha256"],
                                 **{k: cases[label][k] for k in PRIOR_FIELDS if k in cases[label]},
                                 **_details(reference), **values}
        result = dict(**identity, arm=t["arm_alias"], repeat=t["repeat"], pair_key=t["pair_key"],
                      record_key=key, error_rows=errors[key], attempt_errors=attempts[key],
                      **{k: ledger[key][k] for k in JOURNAL})
        row = report.valid.get(key)
        if row is None:
            result["status"] = "error" if errors[key] or attempts[key] else "missing"
        else:
            result.update(_audit_trace(root, t, row))
            result["status"] = "parse_failed" if row["parse_failed"] else "valid"
            if not row["parse_failed"]:
                result.update(_details(row["outcome"]))
                result.update(_outcome(t, row["outcome"], reference))
        samples.append(result)
    return samples, list(references.values()), metrics


def _docker_queue_totals(samples):
    waits = [row["docker_queue_wait_s"] for row in samples if row.get("docker_queue_wait_s") is not None]
    return {"docker_queue_measured_calls": sum(row.get("docker_queue_measured_calls", 0) for row in samples),
            "docker_queue_wait_s": math.fsum(waits) if waits else None}


def _coverage(samples):
    pairs, groups = defaultdict(list), defaultdict(list)
    for s in samples:
        pairs[s["pair_key"]].append(s)
        for partner in ("ALL", s["partner"]):
            groups[s["benchmark"], partner, s["arm"]].append(s)
    for rows in pairs.values():
        complete = all(r["status"] in ("valid", "parse_failed") for r in rows)
        valid = all(r["status"] == "valid" for r in rows)
        for r in rows:
            r.update(all_arms_completed=int(complete), all_arms_valid=int(valid))
    keys = (*USAGE, *JOURNAL, "error_rows", "attempt_errors", "all_arms_completed", "all_arms_valid")
    coverage = []
    for (bench, partner, arm), group in groups.items():
        counts = Counter(r["status"] for r in group)
        coverage.append(dict(benchmark=bench, partner=partner, arm=arm, planned=len(group),
                             cases=len({r["case"] for r in group}), valid=counts["valid"],
                             completed=counts["valid"] + counts["parse_failed"],
                             missing=counts["missing"], unresolved_error=counts["error"],
                             **{k: sum(r.get(k, 0) for r in group) for k in keys},
                             **_docker_queue_totals(group)))
    return coverage, pairs


def _aggregate(samples, metrics, arms, paired):
    """For each metric intersect by repeat first, then give each contributing case one vote."""
    by_case = defaultdict(dict)
    for s in samples:
        by_case[s["case"]].setdefault(s["repeat"], {})[s["arm"]] = s
    comparisons = list(combinations(arms, 2)) if paired else [(None, a) for a in arms]
    cases, strata = [], defaultdict(list)
    for label, repeats in by_case.items():
        first = repeats[0][arms[0]]
        bench = first["benchmark"]
        for baseline, arm in comparisons:
            for metric in metrics[bench]:
                values = [r for r in repeats.values() if r[arm].get(metric) is not None
                          and (not paired or r[baseline].get(metric) is not None)]
                row = dict(benchmark=bench, partner=first["partner"], case=label, arm=arm,
                           metric=metric, planned=len(repeats), n=len(values),
                           mean=fmean(r[arm][metric] for r in values) if values else None)
                if paired:
                    row.update(baseline=baseline,
                               baseline_mean=fmean(r[baseline][metric] for r in values) if values else None,
                               delta=fmean(r[arm][metric] - r[baseline][metric] for r in values) if values else None)
                cases.append(row)
                for partner in ("ALL", row["partner"]):
                    strata[bench, partner, baseline, arm, metric].append(row)
    combined = []
    for (bench, partner, baseline, arm, metric), rows in strata.items():
        used = [r for r in rows if r["n"]]
        row = dict(benchmark=bench, partner=partner, arm=arm, metric=metric,
                   planned_cases=len(rows), cases=len(used), planned=sum(r["planned"] for r in rows),
                   n=sum(r["n"] for r in used), mean=fmean(r["mean"] for r in used) if used else None)
        if paired:
            row.update(baseline=baseline,
                       baseline_mean=fmean(r["baseline_mean"] for r in used) if used else None,
                       delta=fmean(r["delta"] for r in used) if used else None,
                       positive_cases=sum(r["delta"] > 0 for r in used),
                       zero_cases=sum(r["delta"] == 0 for r in used),
                       negative_cases=sum(r["delta"] < 0 for r in used))
        combined.append(row)
    return cases, combined


def _write(path, rows, fields=None):
    columns = fields or list(dict.fromkeys(k for row in rows for k in row))
    with path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=columns, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def summarize(run_dir: Path, out_dir: Path, cases_file: Path | None = None) -> dict:
    raw = (run_dir / "frozen_manifest.json").read_bytes()
    manifest = json.loads(raw)
    cases = manifest["extra"]["cases"]
    tasks, arms, repeats = _validate_plan(manifest, cases_file)
    samples, references, metrics = _read_samples(run_dir, tasks, cases)
    coverage, pairs = _coverage(samples)
    issues = [s for s in samples if s["status"] != "valid" or s["error_rows"]
              or s["attempt_errors"] or s["failed_requests"] or s["unknown_usage"]]
    statuses = Counter(s["status"] for s in samples)
    visible = defaultdict(list)
    for label, meta in cases.items():
        visible[meta["visible_sha256"], meta.get("prior_views_sha256")].append(label)
    summary = dict(
        protocol_version=manifest["protocol_version"], scope=manifest["extra"]["scope"],
        manifest_sha256=hashlib.sha256(raw).hexdigest(),
        model=manifest["model"], effort=manifest["effort"], arms=arms, cases=len(cases), repeats=repeats,
        repeated_observations=[group for group in visible.values() if len(group) > 1],
        planned=len(samples), completed=statuses["valid"] + statuses["parse_failed"],
        valid=statuses["valid"], parse_failed=statuses["parse_failed"], missing=statuses["missing"],
        unresolved_error=statuses["error"], paired_units=len(pairs),
        all_arms_completed=sum(group[0]["all_arms_completed"] for group in pairs.values()),
        all_arms_valid=sum(group[0]["all_arms_valid"] for group in pairs.values()),
        completed_usage={**{k: sum(s.get(k, 0) for s in samples) for k in USAGE},
                         **_docker_queue_totals(samples)},
        journal_present=(run_dir / "requests.jsonl").exists(),
        journal={k: sum(s[k] for s in samples) for k in JOURNAL},
        aggregation="Match repeats within case per metric, average within case, then average contributing cases equally.",
        delta="arm minus baseline. Use cases and n to check coverage. Terminal scores require both branches terminal.",
    )
    out_dir.mkdir(parents=True, exist_ok=True)
    # Keep the same columns during early snapshots, even if a benchmark has no completed tasks yet.
    sample_fields = ["benchmark", "partner", "case", "seat", "item", "turn", "arm", "repeat",
                     "status", "error_category", "all_arms_completed", "all_arms_valid",
                     "termination_reason", "action", "reply",
                     *dict.fromkeys(k for names in metrics.values() for k in names),
                      *DOCKER_QUEUE, *JOURNAL, "error_rows", "attempt_errors", "pair_key", "record_key"]
    _write(out_dir / "samples.csv", samples, sample_fields)
    _write(out_dir / "reference.csv", references)
    _write(out_dir / "issues.csv", issues, ["benchmark", "partner", "case", "arm", "repeat", "status",
                                           "error_category", "error_rows", "attempt_errors",
                                           "failed_requests", "unknown_usage", "record_key"])
    _write(out_dir / "coverage.csv", coverage)
    for name in ("means", "paired"):
        details, combined = _aggregate(samples, metrics, arms, paired=name == "paired")
        _write(out_dir / f"case_{name}.csv", details)
        _write(out_dir / f"{name}.csv", combined)
    save_snapshot(out_dir / "summary.json", summary)
    return summary


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--run-dir", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path)
    parser.add_argument("--cases-file", type=Path, help="Check the ordered selector list against the manifest")
    parser.add_argument("--strict", action="store_true", help="Exit 1 after export if any planned decision is unusable")
    args = parser.parse_args(argv)
    result = summarize(args.run_dir, args.out_dir or args.run_dir / "prefix_summary", args.cases_file)
    print(json.dumps(result, indent=2))
    return int(args.strict and result["valid"] != result["planned"])
