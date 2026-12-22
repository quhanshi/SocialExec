"""P60 read-only input checks. Never calls the model or executes a saved program."""
from __future__ import annotations

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
import csv
import json
from math import fsum, isclose
from statistics import mean

from reports.SocialExec_20261220.p60.run import HERE, STUDY, MODEL, REVISION, OPTIONS, schedule, check, read, p
from socialrsi.experiments.resources import ROOT, sha256_file
from socialrsi.experiments.social_review import native_action

FIELDS = ("input_tokens", "output_tokens", "reasoning_tokens")


def write(path, records):
    path.parent.mkdir(exist_ok=True, parents=True)
    with path.open("w", encoding="utf-8-sig", newline="") as out:
        w = csv.DictWriter(out, fieldnames=list(records[0]), lineterminator="\n")
        w.writeheader()
        w.writerows(records)


def counts(obj):
    return tuple(obj.get(f) or 0 for f in FIELDS)


def verify_turn(t, row, manifest, by_turn):
    audit = t["audit"]
    budget = t["budget"]
    calls = t["call_records"]
    rev = audit["decision_review"]
    bash = audit.get("bash_audit", [])
    summary = audit.get("bash_summary", {})
    game = row["benchmark"]
    is_s = row["arm"] == "socialexec"
    step = t["turn_idx"]
    submitted = (audit.get("submitted_action") or {}).get("payload")
    draft = rev.get("draft")
    changed = bool(rev.get("changed"))
    check(not t["used_fallback"] and not audit.get("program_submitted") and not audit.get("domain_audit"),
          "Unexpected controller action or domain access")
    check(t["seat_name"] == row["evaluated_seat"] and rev["mode"] == OPTIONS.mode, "Seat or review drift")
    check(not bash or is_s, "Text arm used Bash")
    if is_s:
        ref = manifest["workspace_by_game"][game]["api_reference_sha256"]
        check(audit["api_reference_sha256"] == ref, "Missing R15 reference")
    check(changed == bool(draft and submitted and draft != submitted), "Draft mismatch")
    review = [c for c in calls if c["stage"] == "decision_review"]
    check(len(review) == int(rev["shown"]), "Review billing mismatch")
    check(len(calls) == budget["model_calls"] <= 5 and budget["tool_calls"] <= 3, "Unexpected steps")
    check(all(c.get("requested_max_tokens") == 32768 and c.get("requested_effort") == "low" for c in calls),
          f"Unexpected inference settings at {row['record_key']}, decision {step}")
    events = by_turn[t["request_attempt_id"], step]
    check([counts(e["usage"]) for e in events] == [counts(c) for c in calls] and
          all(e["round_no"] == t["round_no"] for e in events), "Turn usage mismatch")
    check(counts(budget) == tuple(sum(c.get(k) or 0 for c in calls) for k in FIELDS), "Turn meter drift")
    writes = [path for e in bash for path in (e.get("changed") or {}) if path.endswith((".py", ".sh"))]
    stats = audit.get("adaptation") or {}
    computation = summary.get("task_computation_calls", 0)
    selection = audit.get("action_comparison")
    return dict(decision=step, round=t["round_no"], valid=bool(submitted), repair=t["repair_attempted"],
                review=rev["status"], shown=rev["shown"], changed=changed,
                sensitivity=bool(rev.get("sensitivity")), disagreement="disagreement" in rev.get("triggers", []),
                threshold="mix" in rev.get("triggers", []), outside="outside_table" in rev.get("triggers", []),
                model_calls=len(calls), length=sum(c.get("finish_reason") == "length" for c in calls),
                token=budget["total_tokens"], review_token=sum(a+b for a,b,_ in map(counts, review)),
                tools=budget["tool_calls"], bash=len(bash),
                manual=sum(not e.get("scheduled_check") for e in bash),
                scheduled=sum(bool(e.get("scheduled_check")) for e in bash),
                delivered=sum(bool(e.get("result_delivered") and not e.get("exit_code") and
                                   not e.get("timed_out") and not e.get("comparison_error")) for e in bash),
                computation=computation, computation_no_table=bool(computation and not selection),
                tool_timeout=sum(bool(e.get("timed_out")) for e in bash),
                comparison_rejected=sum(bool(e.get("comparison_error")) for e in bash),
                script_write=bool(writes), reuse=bool(summary.get("cross_turn_script_reuse")),
                comparison=bool(selection), feedback=bool(stats),
                alarm=bool(stats.get("review_due")), forecast=bool(audit.get("forecast")),
                draft=json.dumps(draft, separators=(",", ":")) if draft else "",
                submitted=json.dumps(submitted, separators=(",", ":")) if submitted else "")


def effects(game, out):
    if not out:
        return None, None, None
    if game == "rhs":
        return out["payoff"], None, None
    if game == "ct":
        return out["terminal_score"], None, None
    return out["focal_points"] + (out["partner_points"] or 0), out["life_delta"], out["critical_discards"]


def game_statistics(row, trace):
    """Separate legally exhausted Hanabi lives from missing scores and distinguish both players."""
    game, seat = row["benchmark"], row["evaluated_seat"]
    aux = trace["score_raw"]["auxiliary_metrics"]
    events = trace["events"]
    fields = ("deal_reached", "joint_net_delta", "actions_count", "fireworks_total",
              "life_exhausted", "misfires", "critical_discards")
    result = {k:aux.get(k) for k in fields}
    for key in ("life_lost", "critical_discard"):
        for name, own in (("own",True), ("partner",False)):
            result[f"{name}_{key}"] = (sum(bool(e.get(key)) for e in events
                                         if e["kind"] == "hanabi_move" and (e["player"] == seat) == own)
                                      if game == "hanabi" else None)
    if game == "hanabi" and not row["parse_failed"]:
        check(result["own_life_lost"] + result["partner_life_lost"] == aux["misfires"]
              and result["own_critical_discard"] + result["partner_critical_discard"] == aux["critical_discards"],
              "Hanabi event totals differ")
        check(row["primary_score"] == (0 if aux["life_exhausted"] else aux["fireworks_total"]),
              "Hanabi team score differs")
    return result


def replay(row, trace, decisions):
    """Regenerate partner moves. Evaluate an altered draft up to the next focal turn only."""
    game, seat = row["benchmark"], row["evaluated_seat"]
    adapter = p.ADAPTERS[game]()
    state = adapter.initialize(row, seed=row["env_seed"])
    try:
        spec = getattr(state, {"ct": "board_spec", "hanabi": "deck_spec", "rhs": "seed_spec"}[game])
        check(spec.split == "screen" and spec.opening_sha256() == row["opening_sha256"], "Opening drift")
        if adapter.current_actor(state) != seat:
            adapter.advance_non_evaluated(state, None)
        for turn, detail in zip(trace["turns"], decisions, strict=True):
            view = adapter.seat_view(state, seat)
            check(adapter.current_actor(state) == seat and view.round_no == turn["round_no"] and
                  json.dumps(view.extra_visible, ensure_ascii=False)[:600] == turn["visible_evidence_summary"],
                  "Replayed view mismatch")
            before = after = None
            if detail["changed"]:
                with p.replay(row, list(state.events)) as (other, previous):
                    before = p.branch(other, previous, native_action(other, previous, seat, json.loads(detail["draft"])))
            if detail["valid"]:
                action = native_action(adapter, state, seat, json.loads(detail["submitted"]))
                after = p.branch(adapter, state, action)
                if not detail["changed"] and detail["draft"]:
                    before = after
            else:
                adapter.record_parse_failure(state, seat, turn["error_msg"] or turn["error_category"])
            if before and after and game == "rhs":
                check(before["opponent_choice"] == after["opponent_choice"], "Simultaneous move changed")
            a, b, c = effects(game, before)
            x, y, z = effects(game, after)
            detail.update(local_before=a, local_after=x, life_before=b, life_after=y,
                          critical_before=c, critical_after=z)
            for name, outcome in (("before",before), ("after",after)):
                detail[f"end_{name}"] = outcome["termination_reason"] if outcome else None
                detail[f"terminal_score_{name}"] = outcome["terminal_score"] if outcome else None
        score = adapter.score(state)
        check(adapter.is_terminal(state) and score["events"] == trace["events"], "Native events mismatch")
        check(all(score[k] == row[k] for k in ("primary_score", "termination_reason", "parse_failed",
                                                "effective_decisions")), "Native score mismatch")
    finally:
        if hasattr(adapter, "close_state"):
            adapter.close_state(state)


def audit_stage(stage, *, partial=False, native=True):
    root = STUDY / f"stage{stage}"
    m = read(root / "frozen_manifest.json")
    check(m == read(root / "preview_manifest.json"), "Preflight and live inputs differ")
    check(all(sha256_file(ROOT / path) == digest for path, digest in m["hashes"].items()),
          "Source or protocol content changed since preflight")
    tasks = schedule(stage)
    check(m["tasks"] == [t.manifest_entry() for t in tasks] and m["extra"]["control_revision"] == REVISION
          and m["extra"]["options"] == asdict(OPTIONS) and m["model"] == MODEL and m["effort"] == "low"
          and m["budget"]["max_tokens_per_call"] == 32768, "Frozen inputs changed")
    planned = {t.record_key: t.manifest_entry() for t in tasks}
    entries = list(p.read_jsonl(root / "episodes.jsonl"))
    ledger = list(p.read_jsonl(root / "requests.jsonl"))
    seen = {r["record_key"] for r in entries}
    check(len(seen) == len(entries) and seen <= planned.keys(), "Unplanned or repeated rows")
    if not partial:
        status = read(root / "progress.json")
        check(seen == set(planned) and status["state"] == "completed", "Incomplete stage")
        usage = status["usage"]
        check(len(ledger) == usage["requests"] and sum(not e["ok"] for e in ledger) == usage["failed_requests"]
              and sum(e["cost_usd"] is None for e in ledger) == usage["unpriced_requests"]
              and isclose(fsum(e["cost_usd"] or 0 for e in ledger), usage["accounted_usd"], abs_tol=1e-8)
              and all(sum((e.get("usage") or {}).get(k) or 0 for e in ledger)==usage[k] for k in FIELDS),
              "Closed journal differs from progress")
    by_task = defaultdict(list)
    for event in ledger:
        check(event["record_key"] in planned and event["evaluated_model"] == MODEL, "Request mismatch")
        by_task[event["record_key"]].append(event)
    if not partial:
        amendments = list(p.read_jsonl(root / "resource_events.jsonl"))
        if amendments:
            change = amendments[-1]
            check(change["frozen_sha256"] == sha256_file(root / "frozen_manifest.json")
                  and change["script_sha256"] == sha256_file(HERE / "resources.py"), "Resource record drift")
            resumed = {r["record_key"]:r["resumed_decisions"] for r in entries if r.get("resumed_decisions")}
            check(sum(resumed.values()) == change["saved"], "Incomplete checkpoint recovery")
            first_new = {}
            for e in ledger[change["requests"]:]:
                first_new.setdefault(e["record_key"], e["turn_idx"])
            check(len(first_new) == len(entries)-change["done"] and
                  all(first_new.get(k)==n+1 for k,n in resumed.items()), "Paid decisions repeated on resume")

    def inspect(r):
        key = r["record_key"]
        check(all(r[k] == v for k, v in planned[key].items()), "Game identity drift")
        trace = read(root / r["trace"])
        check(trace["record_key"] == key and trace["score_raw"]["primary_score"] == r["primary_score"],
              "Transcript mismatch")
        events = by_task[key]
        by_turn = defaultdict(list)
        for e in events:
            if e["ok"]:
                by_turn[e["attempt_id"], e["turn_idx"]].append(e)
        common = dict(stage=stage, game=r["benchmark"], item=r["item_id"], seat=r["evaluated_seat"],
                      other=r["other_roles"], seed=r["env_seed"], arm="S" if r["arm"] == "socialexec" else "A+")
        steps = [{**common, **verify_turn(t, r, m, by_turn)} for t in trace["turns"]]
        check([t["decision"] for t in steps] == list(range(1, len(steps)+1)), "Turn sequence mismatch")
        check(sum(d["token"] for d in steps) == r["input_tokens"] + r["output_tokens"] and
              sum(d["model_calls"] for d in steps) == r["model_calls"], "Logical episode usage drift")
        if native:
            replay(r, trace, steps)
        cost = fsum(e["cost_usd"] or 0 for e in events)
        token = sum(sum(counts(e.get("usage") or {})[:2]) for e in events)
        check(len(events) >= r["model_calls"] and token >= r["input_tokens"] + r["output_tokens"],
              "Incomplete physical accounting")
        episode = dict(**common, score=r["primary_score"], termination=r["termination_reason"],
                       **game_statistics(r,trace),
                       turns=len(steps), valid=sum(d["valid"] for d in steps), requests=len(events),
                       failed=sum(not e["ok"] for e in events), physical_tokens=token, usd=cost,
                       missing_usd=sum(e["cost_usd"] is None for e in events),
                       restored=r.get("resumed_decisions", 0), extra_requests=len(events)-r["model_calls"],
                       extra_tokens=token-r["input_tokens"]-r["output_tokens"],
                       input_tokens=r["input_tokens"], output_tokens=r["output_tokens"],
                       runtime_s=r["elapsed_s"], **{k:sum(d[k] for d in steps) for k in
                       ("model_calls","token","length","review_token","shown","changed","bash","scheduled",
                        "script_write","reuse","comparison","feedback","alarm","sensitivity")}, trace=r["trace"])
        return episode, steps

    with ThreadPoolExecutor(max_workers=3) as pool:
        games = list(pool.map(inspect, sorted(entries, key=lambda r:r["record_key"])))
    return [r for r,_ in games], [d for _,steps in games for d in steps]


def pair_rows(games):
    groups = defaultdict(dict)
    keys = ("stage", "game", "item", "seat", "other", "seed")
    for row in games:
        k = tuple(row[x] for x in keys)
        check(row["arm"] not in groups[k], "Paired task repeated")
        groups[k][row["arm"]] = row
    for group, rows in sorted(groups.items()):
        a, s = (rows.get(k, {}) for k in ("A+", "S"))
        baseline, system = a.get("score"), s.get("score")
        diff = None if baseline is None or system is None else system-baseline
        yield dict(zip(keys, group)) | dict(
            text=baseline, socialexec=system, delta=diff, text_end=a.get("termination"), s_end=s.get("termination"),
            text_steps=a.get("turns"), s_steps=s.get("turns"), text_tokens=a.get("physical_tokens"),
            s_tokens=s.get("physical_tokens"), text_usd=a.get("usd"), s_usd=s.get("usd"))


def summary(pairs):
    for game in sorted({r["game"] for r in pairs}):
        group = [r for r in pairs if r["game"] == game]
        valid = [r for r in group if r["delta"] is not None]
        score = [r["delta"] for r in valid]
        starts = sorted({r["item"] for r in valid})
        lo = [mean(r["delta"] for r in valid if r["item"] != item) for item in starts if len(starts) > 1]
        yield dict(game=game, pairs=len(group), valid=len(valid), starts=len(starts),
                   text=mean(r["text"] for r in valid) if valid else None,
                   socialexec=mean(r["socialexec"] for r in valid) if valid else None,
                   delta=mean(score) if score else None, wins=sum(x>0 for x in score), ties=score.count(0),
                   losses=sum(x<0 for x in score), omit_min=min(lo, default=None), omit_max=max(lo, default=None))


def mechanism(games, turns):
    for game, arm in sorted({(r["game"],r["arm"]) for r in games}):
        group = [r for r in games if (r["game"],r["arm"]) == (game,arm)]
        dec = [t for t in turns if (t["game"],t["arm"]) == (game,arm)]
        yield dict(game=game, arm=arm, games=len(group), completed=sum(r["score"] is not None for r in group),
                   decisions=len(dec), valid=sum(t["valid"] for t in dec),
                   reviews_ok=sum(t["review"] == "accepted" for t in dec),
                   **{field:sum(t[field] for t in dec) for field in
                      ("shown","changed","sensitivity","disagreement","threshold","outside","repair",
                       "script_write","reuse","manual","scheduled","tool_timeout","comparison_rejected",
                       "delivered","computation","computation_no_table","comparison","feedback","alarm","forecast","review_token",
                       "model_calls","length","token")},
                   **{f"games_{k}":sum(bool(r[k]) for r in group) for k in
                      ("bash","script_write","reuse","scheduled","comparison","alarm")},
                   **{field:sum(r[field] for r in group) for field in
                      ("requests","failed","extra_requests","extra_tokens","missing_usd","restored",
                       "input_tokens","output_tokens","physical_tokens","usd")})


def breakdown(pairs, field):
    """Pool stages, preserving both seats and every opponent in a start."""
    for game, key in sorted({(r["game"], r[field]) for r in pairs}):
        rows = [r for r in pairs if (r["game"], r[field]) == (game, key)]
        result, = summary(rows)
        yield {field:key, **result}


def local_effects(turns):
    """Paired, one-decision branch changes. Never score an open CT branch as zero."""
    metrics = {"ct": (("local", "terminal_score"),), "rhs": (("local", "payoff"),),
               "hanabi": (("local", "points"), ("life", "life_delta"), ("critical", "critical_discards"))}
    for game, arm in sorted({(r["game"],r["arm"]) for r in turns}):
        rows = [r for r in turns if (r["game"],r["arm"]) == (game,arm) and r["changed"]]
        for col, name in metrics[game]:
            deltas = [r[col+"_after"]-r[col+"_before"] for r in rows
                      if r[col+"_after"] is not None and r[col+"_before"] is not None]
            yield dict(game=game, arm=arm, metric=name, changed=len(rows), comparable=len(deltas),
                       higher=sum(x>0 for x in deltas), same=deltas.count(0), lower=sum(x<0 for x in deltas),
                       sum_delta=sum(deltas) if deltas else None)


def ledger_row(stage, games):
    root = STUDY / f"stage{stage}"
    status = read(root / "progress.json")
    usage = status["usage"]
    cfg = read(root / "frozen_manifest.json")["extra"]
    amendments = list(p.read_jsonl(root / "resource_events.jsonl"))
    latest = amendments[-1] if amendments else {}
    check(status["token_budget"] == latest.get("token_budget", cfg["max_tokens"]) and
          float(status["balance"]["limit"]) == float(latest.get("max_balance_drop", cfg["max_balance_drop"])),
          "Undocumented batch resource change")
    group = [r for r in games if r["stage"] == stage]
    return dict(stage=stage, games=len(group), frozen_sha256=sha256_file(root / "frozen_manifest.json"),
                initial_guard_tokens=cfg["max_tokens"], initial_guard_usd=cfg["max_balance_drop"],
                amendments=len(amendments), guard_tokens=status["token_budget"], guard_usd=status["balance"]["limit"],
                resumed_games=sum(bool(r["restored"]) for r in group), restored=sum(r["restored"] for r in group),
                calls_on_scored_path=sum(r["model_calls"] for r in group),
                tokens_on_scored_path=sum(r["token"] for r in group),
                **{key:usage[key] for key in ("requests","successful_requests","failed_requests","rate_limits",
                    "unknown_usage","input_tokens","output_tokens","reasoning_tokens","cached_input_tokens",
                    "unpriced_requests","provider_reported_usd","estimated_usd","accounted_usd")})


def report(stages):
    games, decisions = [], []
    for stage in stages:
        one, turns = audit_stage(stage)
        games.extend(one)
        decisions.extend(turns)
        print("Replayed", stage, len(one), "episodes", len(turns), "decisions", flush=True)
        if stage == 1 and len(stages) == 2:
            export([stage], one, turns, quiet=True)
    export(stages, games, decisions)


def export(stages, games, decisions, *, quiet=False):
    paired = list(pair_rows(games))
    check(len(games) == 2*len(paired) and len({tuple(r[k] for k in ("game","item","seat","other","seed"))
                                              for r in paired}) == len(paired), "Coverage mismatch")
    stats = list(summary(paired))
    metrics = list(mechanism(games,decisions))
    billing = [ledger_row(stage,games) for stage in stages]
    changes = [t for t in decisions if t["changed"]]
    out = HERE if len(stages) == 2 else HERE / f"stage{stages[0]}"
    for name, rows in (("games", games), ("decisions",decisions), ("pairs_scored",paired),
                       ("by_start",list(breakdown(paired,"item"))), ("by_partner",list(breakdown(paired,"other"))),
                       ("local_effects",list(local_effects(decisions))), ("ledger",billing),
                       ("summary",stats), ("mechanisms",metrics)):
        write(out / f"{name}.csv", rows)
    if changes:
        write(out / "changes.csv",changes)
    if quiet:
        return
    print("Native replay and ledger checks passed. Calls",sum(r["requests"] for r in games),
          "tokens",sum(r["physical_tokens"] for r in games),"reported USD",round(fsum(r["usd"] for r in games),6))
    for row in stats:
        print(row)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage", type=int, choices=(1, 2))
    args = parser.parse_args()
    report([args.stage] if args.stage else [1,2])
