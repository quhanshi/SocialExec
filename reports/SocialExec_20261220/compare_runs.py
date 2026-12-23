"""Read-only, within-run paired comparisons for CT, Hanabi and RHS full games."""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
import hashlib
from itertools import combinations
import json
import math
from pathlib import Path
import random
from statistics import fmean, median, quantiles

from socialrsi.runtime.storage import read_jsonl

TOKENS = ("input_tokens", "output_tokens", "reasoning_tokens")
BUDGET = (*TOKENS, "model_calls", "tool_calls")
COST = (*BUDGET, "elapsed_s", "decisions", "decision_s", "bash_calls", "bash_s", "tool_decisions",
        "model_decisions", "policy_installs", "policy_replays", "auto_decisions", "repairs",
        "extra_calls", *("extra_" + k for k in TOKENS))
JOURNAL = ("requests", "failed_requests", "unknown_usage", "unpriced", "known_usd", "request_s",
           *("journal_" + k for k in TOKENS))
GAME = {
    "ct": ("deal", "withdrawn", "actions"),
    "rhs": ("win_rate", "p_win", "switch_rate"),
    "hanabi": ("fireworks", "focal_points", "partner_points", "focal_misses", "partner_misses",
               "critical_discards", "life_exhausted", "after_hint_misses", "hints_with_reply"),
}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def group(rows, field):
    out = defaultdict(list)
    for r in rows:
        out[r[field]].append(r)
    return out


def validate(manifest, aliases):
    m = manifest
    bench = m["benchmark"]
    require(bench in GAME and m["experiment_id"] == "workspace/" + bench, "Expected a full-game run")
    arms = m["arms"]
    labels = {}
    tasks = {t["record_key"]: t for t in m["tasks"]}
    require(tasks and len(tasks) == len(m["tasks"]) == m["episodes"] and list(tasks) == m["keys"],
            "Duplicate, empty or inconsistent task keys")
    pairs = group(tasks.values(), "pair_key")
    require(len(pairs) == m["paired_units"], "Bad pair count")
    for pair, rows in pairs.items():
        require(len(rows) == len(arms) and {r["arm"] for r in rows} == set(arms), f"Incomplete plan {pair}")
        for r in rows:
            a = r["arm"]
            require(r["record_key"] == pair + "::" + a and
                    all(r[k] == m[k] for k in ("benchmark", "protocol_version", "split", "model", "run_mode"))
                    and r["reasoning_effort"] == m["effort"], f"Mixed configuration {pair}")
            require(all(r[k] == rows[0][k] for k in ("item_id", "evaluated_seat", "other_roles",
                                                       "env_seed", "repeat", "opening_sha256")),
                    f"Pair conditions differ {pair}")
            label = r.get("arm_alias") or m.get("method_notes", {}).get(a, {}).get("alias") or a
            require(labels.setdefault(a, label) == label, f"Alias mismatch {a}")
    mapped = {a: aliases.get(a, aliases.get(labels[a], labels[a])) for a in arms}
    require(len(set(mapped.values())) == len(arms), "Alias collision in a run")
    return tasks, mapped


def game_stats(bench, seat, trace):
    """Recompute native scores from event-level evidence. Keep simultaneous RHS draw probabilities offline."""
    *events, end = trace["events"]
    require(end["kind"] == bench + "_terminal" and not end["parse_failed"] and events, "Bad terminal")
    detail = []
    if bench == "ct":
        require(end["actions_count"] == len(events) and
                all(e["kind"] == "ct_action" and e["action_idx"] == i for i, e in enumerate(events, 1)),
                "Bad CT history")
        score = end["evaluated_final_utility"] - trace["metadata"]["evaluated_initial_utility"] - len(events)
        return dict(score=score, actions=len(events), deal=int(end["agreement_reached"]),
                    withdrawn=int(end["withdrew"])), []
    if bench == "rhs":
        require(len(events) == 50 and seat in ("seeker", "hider"), "Bad RHS length or role")
        them = "hider" if seat == "seeker" else "seeker"
        for i, e in enumerate(events, 1):
            x, y, q = e[seat + "_action"], e[them + "_action"], e["q_truth"]
            win = int((x == y) == (seat == "seeker"))
            require(e["kind"] == "rhs_round" and e["round"] == i and x in (0, 1) and y in (0, 1)
                    and 0 <= q <= 1 and e["eval_payoff"] == 2 * win - 1, "Bad RHS round")
            detail.append(dict(round=i, choice=x, opponent_choice=y, opponent_p1=q,
                               p_win=q if x == int(seat == "seeker") else 1-q,
                               win=win, switched=int(x != detail[-1]["choice"]) if detail else None))
        wins = sum(r["win"] for r in detail)
        score = 2 * wins - len(detail)
        require(end["cumulative_payoff"] == score, "RHS payoff mismatch")
        return dict(score=score, win_rate=wins / 50, p_win=fmean(r["p_win"] for r in detail),
                    switch_rate=fmean(r["switched"] for r in detail[1:])), detail
    totals = Counter()
    life, points, prior_hint = 3, 0, False
    for i, e in enumerate(events, 1):
        move = e["move"]["action_type"]
        who = "focal" if e["player"] == seat else "partner"
        miss = int(e["life_lost"])
        added = sum(e["fireworks"].values()) - points
        require(e["kind"] == "hanabi_move" and i == e["turn"] and life - miss == e["life_tokens"]
                and added == int(move == "PLAY" and not miss), "Bad Hanabi move")
        life -= miss
        points += added
        totals[who + "_points"] += added
        totals[who + "_misses"] += miss
        totals["critical_discards"] += int(e["critical_discard"])
        totals["hints_with_reply"] += int(prior_hint)
        totals["after_hint_misses"] += int(prior_hint and miss)
        detail.append(dict(turn=i, player=e["player"], side=who, move=move, miss=miss, points=added,
                           life=life, fireworks=points, critical=int(e["critical_discard"]),
                           after_focal_hint=int(prior_hint)))
        prior_hint = who == "focal" and move.startswith("REVEAL_")
    score = points if life else 0
    require(end["life_exhausted"] == (life == 0) and end["team_score"] == score and
            end["fireworks_total"] == points, "Hanabi score mismatch")
    totals.update(fireworks=points, life_exhausted=int(life == 0))
    return dict(score=score, **{k: totals[k] for k in GAME[bench]}), detail


def loop_costs(episode, turns):
    details = []
    for t in turns:
        b, calls = t["budget"], t["call_records"]
        require(len(calls) == b["model_calls"] and all(sum(c.get(k) or 0 for c in calls) == b[k] for k in TOKENS),
                "Turn call ledger mismatch")
        bash = t["audit"].get("bash_audit", [])
        auto = any(e.get("policy_event") == "replay" and e.get("submission") == "accepted" for e in bash)
        require(not auto or not calls, "Automatic decision charged to model")
        details.append(dict(turn=t["round_no"], decisions=1, decision_s=t["decision_elapsed_s"],
                            bash_calls=len(bash), bash_s=sum(e["elapsed_s"] for e in bash),
                            policy_installs=sum(e.get("policy_event") == "install" for e in bash),
                            policy_replays=sum(e.get("policy_event") == "replay" for e in bash),
                            model_decisions=int(bool(calls)), auto_decisions=int(auto),
                            tool_decisions=int(bool(b["tool_calls"])), repairs=int(t["repair_attempted"]),
                            extra_calls=len(calls[1:]), **{k: b[k] for k in BUDGET},
                            **{"extra_"+k: sum(c.get(k) or 0 for c in calls[1:]) for k in TOKENS}))
    totals = {k: sum(t[k] for t in details) for k in COST if k != "elapsed_s"}
    require(all(episode[k] == totals[k] for k in BUDGET), "Episode usage mismatch")
    return totals, details


def read_run(root, aliases, run_name=None):
    root = Path(root).resolve()
    raw = (root / "frozen_manifest.json").read_bytes()
    m = json.loads(raw)
    tasks, labels = validate(m, aliases)
    records, errors, ledger = defaultdict(list), Counter(), defaultdict(Counter)
    for row in read_jsonl(root / "episodes.jsonl"):
        if row.get("error") is not None:
            errors[row["record_key"]] += 1
        else:
            records[row["record_key"]].append(row)
    for r in read_jsonl(root / "requests.jsonl"):
        usage = r.get("usage") or {}
        counts = ledger[r["record_key"]]
        counts.update(requests=1, failed_requests=int(not r["ok"]),
                      unknown_usage=int(any(usage.get(k) is None for k in TOKENS[:2])),
                      unpriced=int(r.get("cost_usd") is None), known_usd=r.get("cost_usd") or 0,
                      request_s=r.get("latency_s") or 0,
                      **{"journal_"+k: usage.get(k) or 0 for k in TOKENS})
    require((records.keys() | errors.keys() | ledger.keys()) <= tasks.keys(), "Unexpected record key")
    bench = m["benchmark"]
    run = dict(run=run_name or root.name, benchmark=bench)
    rows, details, turns = [], [], []
    for key, task in tasks.items():
        base = dict(**run, partner=task["other_roles"], item_id=task["item_id"], seat=task["evaluated_seat"],
                    repeat=task["repeat"], pair_key=task["pair_key"], record_key=key, arm=labels[task["arm"]])
        results = records[key]
        row = dict(**base, status="error" if errors[key] else "missing", error_rows=errors[key],
                   completed_rows=len(results), **{k: ledger[key][k] for k in JOURNAL})
        if row["requests"] == row["unpriced"]:
            row["known_usd"] = None
        rows.append(row)
        if not results:
            continue
        e = results[0]
        if len(results) > 1:
            row.update(status="duplicate", issue="identical" if all(x == e for x in results) else "conflicting")
            continue
        if any(e.get(k) != v for k, v in task.items()):
            row.update(status="invalid_task", issue="frozen task mismatch")
            continue
        row.update({k: e.get(k) for k in (*BUDGET, "elapsed_s", "termination_reason")})
        score = e.get("primary_score")
        if e.get("parse_failed") or type(score) not in (int, float) or not math.isfinite(score):
            row.update(status="invalid_score", issue="parse_failed" if e.get("parse_failed") else "missing or nonfinite")
            continue
        try:
            path = (root / e["trace"]).resolve()
            require(path.is_relative_to(root), "Invalid trace path")
            tr = json.loads(path.read_bytes())
            require(all(tr[k] == task[k] for k in ("record_key", "pair_key", "arm", "benchmark", "run_mode")),
                    "Trace identity mismatch")
            metrics, events = game_stats(bench, base["seat"], tr)
            require(metrics["score"] == score, "Primary score mismatch")
            costs, decisions = loop_costs(e, tr["turns"])
            require(math.isfinite(e["elapsed_s"]) and e["elapsed_s"] >= 0 and
                    len(decisions) == e["effective_decisions"], "Timing or decision count mismatch")
        except (ValueError, KeyError, TypeError, IndexError, OSError, AttributeError) as exc:
            row.update(status="invalid_trace", issue=str(exc)[:140])
            continue
        row.update(status="valid", trace=e["trace"], **metrics, **costs)
        details.extend({**base, **event} for event in events)
        turns.extend({**base, **d} for d in decisions)
    info = dict(**run, path=str(root), manifest_sha256=hashlib.sha256(raw).hexdigest(), split=m["split"],
                model=m["model"], effort=m["effort"], aliases=labels, planned=len(rows),
                journal_present=(root / "requests.jsonl").exists(), statuses=dict(Counter(r["status"] for r in rows)))
    return info, rows, details, turns


def score_stats(pairs, draws, seed):
    """Resample entire item_id clusters. Every matched pair retains its weight within the draw."""
    values = [p["delta"] for p in pairs]
    groups = group(pairs, "item_id")
    clusters = [(sum(p["delta"] for p in groups[k]), len(groups[k])) for k in sorted(groups)]
    low = high = None
    if len(clusters) >= 2:
        rng = random.Random(seed)
        estimates = []
        for _ in range(draws):
            sums, sizes = zip(*rng.choices(clusters, k=len(clusters)))
            estimates.append(sum(sums) / sum(sizes))
        limits = quantiles(estimates, n=40, method="inclusive")
        low, high = limits[0], limits[-1]
    # Choose deterministically among tied extremes and also show the range across all such deletions.
    extremes = []
    if len(values) > 1:
        largest = max(map(abs, values))
        extremes = sorted((p for p in pairs if abs(p["delta"]) == largest), key=lambda p: p["pair_key"])
    trimmed = [(sum(values) - p["delta"]) / (len(values) - 1) for p in extremes]
    return dict(n=len(values), items=len(groups), wins=sum(x > 0 for x in values),
                ties=sum(x == 0 for x in values), losses=sum(x < 0 for x in values),
                mean_delta=fmean(values) if values else None, median_delta=median(values) if values else None,
                equal_item_delta=fmean(s/n for s, n in clusters) if clusters else None,
                bootstrap_low=low, bootstrap_high=high, tied_extremes=len(extremes),
                removed_pair=extremes[0]["pair_key"] if extremes else None,
                removed_delta=extremes[0]["delta"] if extremes else None,
                trimmed_delta=trimmed[0] if trimmed else None,
                trimmed_min=min(trimmed, default=None), trimmed_max=max(trimmed, default=None))


def aggregate(info, rows, comparisons, tables, draws, seed):
    bench = info["benchmark"]
    metrics = (*COST, *GAME[bench])
    for partner, sample in {"ALL": rows, **group(rows, "partner")}.items():
        label = dict(run=info["run"], benchmark=bench, partner=partner)
        for arm, arm_rows in group(sample, "arm").items():
            valid = [r for r in arm_rows if r["status"] == "valid"]
            counts = Counter(r["status"] for r in arm_rows)
            base = dict(**label, arm=arm, planned=len(arm_rows), valid=len(valid))
            statuses = ("missing", "error", "invalid_score", "invalid_trace", "invalid_task", "duplicate")
            tables["arms"].append({**base, **{s: counts[s] for s in statuses},
                                   **{k: fmean(r[k] for r in valid) if valid else None for k in ("score", *metrics)}})
            # Usage from completed rows includes parse failures. Retry charges stay in the journal.
            spent = {k: sum(r.get(k) or 0 for r in arm_rows) for k in (*BUDGET, "elapsed_s", *JOURNAL)}
            if spent["requests"] == spent["unpriced"]:
                spent["known_usd"] = None
            tables["usage"].append({**base, "journal_present": info["journal_present"],
                                    "error_rows": sum(r["error_rows"] for r in arm_rows),
                                    "unique_completed": sum(r["completed_rows"] == 1 for r in arm_rows),
                                    **spent})
        grid = {p: {r["arm"]: r for r in g} for p, g in group(sample, "pair_key").items()}
        for baseline, arm in comparisons:
            ids = dict(**label, baseline=baseline, arm=arm)
            good, reasons = [], Counter()
            for pair_key, g in grid.items():
                a, b = g[baseline], g[arm]
                status = {a["status"], b["status"]} - {"valid"}
                pair = dict(**ids, item_id=a["item_id"], seat=a["seat"], repeat=a["repeat"], pair_key=pair_key,
                            baseline_status=a["status"], arm_status=b["status"], baseline_score=a.get("score"),
                            arm_score=b.get("score"), delta=b["score"]-a["score"] if not status else None)
                if partner != "ALL":
                    tables["pairs"].append(pair)
                if status:
                    reasons.update(status)
                else:
                    good.append(pair)
            stats = score_stats(good, draws, seed)
            tables["comparisons"].append(dict(**ids, planned=len(grid), excluded=len(grid)-len(good),
                missing=reasons["missing"], error=reasons["error"], duplicate=reasons["duplicate"],
                invalid_score=reasons["invalid_score"], invalid_trace=reasons["invalid_trace"],
                invalid_task=reasons["invalid_task"],
                baseline_mean=fmean(p["baseline_score"] for p in good) if good else None,
                arm_mean=fmean(p["arm_score"] for p in good) if good else None, **stats))
            for item, subset in group(good, "item_id").items():
                tables["items"].append(dict(**ids, item_id=item, n=len(subset),
                                            mean_delta=fmean(p["delta"] for p in subset)))
            for metric in metrics:
                x, y = (sum(grid[p["pair_key"]][alias][metric] for p in good) for alias in (baseline, arm))
                n = len(good)
                tables["paired_metrics"].append(dict(**ids, metric=metric, n=n,
                    baseline_mean=x/n if n else None, arm_mean=y/n if n else None,
                    delta=(y-x)/n if n else None, ratio=y/x if x else None))


def write_csv(path, rows, fallback):
    keys = list(dict.fromkeys(k for r in rows for k in r)) or fallback
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=keys)
        writer.writeheader()
        writer.writerows(rows)


def compare(roots, out_dir, *, aliases=None, pairs=None, draws=5000, seed=1701):
    roots = [Path(root).resolve() for root in roots]
    require(len(set(roots)) == len(roots) and roots and draws >= 40, "Use distinct runs and at least 40 draws")
    names = Counter(root.name for root in roots)
    reports, matched = [], set()
    tables = defaultdict(list)
    for root in roots:
        name = root.name if names[root.name] == 1 else root.as_posix()
        info, rows, events, turns = read_run(root, aliases or {}, name)
        labels = list(info["aliases"].values())
        requested = pairs or list(combinations(labels, 2))
        selected = [(x, y) for x, y in requested if x in labels and y in labels]
        matched.update(selected)
        info["comparisons"] = selected
        reports.append(info)
        tables["episodes"].extend(rows)
        tables["issues"].extend(r for r in rows if r["status"] != "valid" or r["error_rows"] or r["failed_requests"])
        tables["turns"].extend(turns)
        if events:
            tables["rhs_rounds" if info["benchmark"] == "rhs" else "hanabi_moves"].extend(events)
        aggregate(info, rows, selected, tables, draws, seed)
    require(not pairs or set(pairs) <= matched, f"Pairs not present within any run: {set(pairs or []) - matched}")
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    for name in ("episodes", "issues", "turns", "rhs_rounds", "hanabi_moves", "arms", "usage",
                 "comparisons", "pairs", "items", "paired_metrics"):
        fallback = list(dict.fromkeys(k for r in tables["episodes"] for k in r)) if name == "issues" else ["run", "benchmark"]
        write_csv(out_dir / (name + ".csv"), tables[name], fallback)
    report = dict(runs=reports, draws=draws, seed=seed, direction="arm minus baseline",
                  valid=sum(r["status"] == "valid" for r in tables["episodes"]), planned=len(tables["episodes"]))
    (out_dir / "summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--run", action="append", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--alias", action="append", default=[], metavar="METHOD=LABEL")
    parser.add_argument("--pair", action="append", default=[], metavar="BASELINE:ARM")
    parser.add_argument("--draws", type=int, default=5000)
    parser.add_argument("--seed", type=int, default=1701)
    parser.add_argument("--strict", action="store_true", help="Exit 1 after export if any slot is unusable")
    args = parser.parse_args(argv)
    aliases, pairs = {}, []
    for s in args.alias:
        method, _, label = s.partition("=")
        if not method or not label or method in aliases:
            parser.error(f"Invalid alias {s}")
        aliases[method] = label
    for s in args.pair:
        x, _, y = s.partition(":")
        if not x or not y or x == y or (x, y) in pairs:
            parser.error(f"Invalid pair {s}")
        pairs.append((x, y))
    result = compare(args.run, args.out_dir, aliases=aliases, pairs=pairs, draws=args.draws, seed=args.seed)
    print(json.dumps(dict(out_dir=str(args.out_dir), planned=result["planned"], valid=result["valid"],
                          runs={r["run"]: r["statuses"] for r in result["runs"]}), ensure_ascii=False))
    return int(args.strict and result["planned"] != result["valid"])


if __name__ == "__main__":
    raise SystemExit(main())
