"""Reproduce the P46 results locally from native events and request journals. No model or guest execution."""
from collections import defaultdict
from hashlib import sha256
import json
from statistics import mean

from reports.SocialExec_20261220.audit import csv_report
from reports.SocialExec_20261220.p41.verify import sources
from .run import A, V, REFERENCE, p, base, cross, directory, planned, initialize
from .groups import HERE, MODEL, SIDES, rows, check, locked, read, sha256_file

USAGE = ("input_tokens", "output_tokens", "reasoning_tokens", "cached_input_tokens")


def count(requests):
    # Token columns add only reported counts. An accepted response with missing usage
    # adds one to unknown_usage, so consumers know the observed total is a lower bound.
    unknown = sum(any((q.get("usage") or {}).get(k) is None for k in USAGE[:2]) for q in requests)
    u = {k:sum((q.get("usage") or {}).get(k, 0) or 0 for q in requests) for k in USAGE}
    check(0 <= u["cached_input_tokens"] <= u["input_tokens"] and
          0 <= u["reasoning_tokens"] <= u["output_tokens"], "token subcounts")
    return dict(requests=len(requests), failed=sum(not q["ok"] for q in requests), unknown_usage=unknown,
                **u, uncached_input_tokens=u["input_tokens"]-u["cached_input_tokens"],
                tokens=u["input_tokens"]+u["output_tokens"],
                latency_s=sum(q.get("latency_s") or 0 for q in requests))


def replay(task, root, record, manifest, requests, opening):
    key = task.record_key
    check(all(record[k] == v for k, v in task.manifest_entry().items()), "episode identity")
    check(record["trace"] == "transcripts/" + sha256(key.encode()).hexdigest()[:20] + ".json", "trace path")
    trace = read(root / record["trace"])
    seat = task.evaluated_seat
    check(trace["record_key"] == key and not trace["partner_calls"], "wrong trace or partner")
    adapter, state = initialize(task)
    pending = defaultdict(list)
    for q in requests:
        if q["ok"]:
            pending[q["turn_idx"]].append(q)
    tools = comparisons = auto = matches = repairs = 0
    for idx, t in enumerate(trace["turns"], 1):
        if adapter.current_actor(state) != seat:
            adapter.advance_non_evaluated(state, None)
        check(adapter.current_actor(state) == seat, "out-of-turn action")
        v = cross.safe_view(adapter, state, seat, idx)
        check(idx == t["turn_idx"] and v.view.round_no == t["round_no"] and
              t["visible_evidence_summary"] == json.dumps(v.view.extra_visible, ensure_ascii=False)[:600],
              "seat information changed")
        if idx == 1:
            system, msgs = adapter.render_turn_prompt(state, seat)
            check(opening["user"] == msgs[0]["content"] and opening["system"].startswith(system), "native opening")
            if task.arm_alias == A:
                check(not opening["tools"] and opening["system"] == system, "text contamination")
            else:
                check([tool["name"] for tool in opening["tools"]] == ["bash"], "unexpected tool")
        a, b = t["audit"], t["budget"]
        check(not t["used_fallback"] and not a.get("program_submitted"), "action substitution")
        check(all(b[k] <= manifest["budget"]["max_"+k+"_per_turn"] for k in ("model_calls","tool_calls")),
              "decision cap")
        calls = pending.pop(idx)
        u = count(calls)
        check(u["requests"] == b["model_calls"] == len(t["call_records"])
              and all(q["round_no"] == t["round_no"] for q in calls)
              and all(u[k] == b[k] for k in USAGE[:3]), "per-turn journal")
        check(all(c["requested_effort"] == manifest["effort"] and
                  0 < c["requested_max_tokens"] <= manifest["budget"]["max_tokens_per_call"]
                  for c in t["call_records"]), "model protocol")
        tools += b["tool_calls"]
        repairs += int(t["repair_attempted"])
        for item in a.get("bash_audit", []):
            auto += int(bool(item.get("scheduled_check")))
            comparisons += int("comparison" in item)
            if item.get("comparison_committed") is not None:
                row = item["comparison"]["rows"][item["comparison_committed"]]
                check(item["result_delivered"] and row["action"] == a["submitted_action"]["payload"], "branch match")
                matches += 1
        submitted = a["submitted_action"]
        if submitted is None:
            check(record["parse_failed"] and idx == len(trace["turns"]), "missing action")
            adapter.record_parse_failure(state, seat, t["error_msg"] or t["error_category"])
            break
        action, error, _ = adapter.parse_action(state, seat, json.dumps(submitted["payload"]))
        check(action and action.payload == submitted["payload"], error or "changed action")
        adapter.execute_action(state, action)
    if not adapter.is_terminal(state) and adapter.current_actor(state) != seat:
        adapter.advance_non_evaluated(state, None)
    score = adapter.score(state)
    check(adapter.is_terminal(state) and score["events"] == trace["events"] and not pending, "native replay mismatch")
    check(all(score[k] == record[k] == trace["score_raw"][k] for k in
              ("primary_score", "termination_reason", "parse_failed", "effective_decisions")), "score mismatch")
    check(record["tool_calls"] == tools and (task.arm_alias != A or not (tools or auto or comparisons)), "tools")
    valid = not record["parse_failed"]
    terminal = trace["events"][-1]
    check(terminal["kind"] == "ct_terminal" and terminal["actions_count"] == len(trace["events"])-1, "CT terminal")
    if valid:
        check(record["primary_score"] == terminal["evaluated_final_utility"] -
              state.initial_utilities[state.evaluated_seat_id] - terminal["actions_count"], "net score")
    result = dict(status="complete" if valid else "invalid", score=int(record["primary_score"]) if valid else None,
                  termination=record["termination_reason"], deal=int(terminal["agreement_reached"]) if valid else None,
                  actions=terminal["actions_count"], decisions=len(trace["turns"]), tools=tools, auto=auto,
                  comparison_tables=comparisons, matched=matches, repairs=repairs, elapsed_s=record["elapsed_s"],
                  trace_sha256=sha256_file(root / record["trace"]))
    return result


def verify_slot(row, seen, *, technical=False):
    if technical:
        from .technical import FOLDER, original
        original_row, src = original()
        check(row == original_row, "technical condition changed")
        root = FOLDER
    else:
        root = directory(row["slot"])
    progress = read(root / "progress.json")
    m = read(root / "frozen_manifest.json")
    expected = read(root / "preview_manifest.json")
    if technical:
        check(m["extra"]["technical_only"] and not m["transport_streaming"] and
              m["extra"]["original_requests"] == sha256_file(src/"requests.jsonl") and
              read(root/"openings.json") == read(src/"openings.json"), "wrong technical check")
    check(all(m[k] == v for k, v in expected.items()) and
          not (m.keys()-expected.keys()-{"transport_streaming", "transport_retry_stream_disconnect"}),
          "preview drift")
    check(progress["state"] in ("completed", "paused", "incomplete") and not progress["active"], "still running")
    check(m["extra"]["reference_sha256"] == sha256_file(REFERENCE) and
          m["extra"]["selection_sha256"] == sha256_file(HERE / "selection.json") and
          m["extra"]["p46_slot"] == int(row["slot"]), "selection drift")
    tasks = planned(row)
    check(m["tasks"] == [t.manifest_entry() for t in tasks] and m["budget"] == read(REFERENCE)["budget"],
          "plan drift")
    openings = read(root / "openings.json")
    check({k:p._digest(o) for k, o in openings.items()} == m["extra"]["opening_hashes"]
          and len({o["user"] for o in openings.values()}) == 1, "opening drift")
    requests = list(p.read_jsonl(root / "requests.jsonl"))
    usage = count(requests)
    check(all(usage[k] == progress["usage"][k] for k in (*USAGE, "requests", "uncached_input_tokens"))
          and usage["failed"] == progress["usage"]["failed_requests"]
          and usage["unknown_usage"] == progress["usage"]["unknown_usage"],
          "journal drift")
    check(usage["requests"] <= base.MAX_REQUESTS and count(requests[:-1])["tokens"] < base.LIMITS["max_tokens"],
          "request after cap")
    by_task = defaultdict(list)
    order = []
    for q in requests:
        check(q["model"] == MODEL and q["record_key"] in m["keys"], "unexpected request")
        if q.get("request_id"):
            check(q["request_id"] not in seen, "duplicate request")
            seen.add(q["request_id"])
        else:
            check(not q["ok"], "missing successful request ID")
        by_task[q["record_key"]].append(q)
        if not order or order[-1] != q["record_key"]:
            order.append(q["record_key"])
    check(order == m["keys"][:len(order)], "arm order")
    episodes = list(p.read_jsonl(root / "episodes.jsonl"))
    records = {e["record_key"]:e for e in episodes}
    check(len(records) == len(episodes) and set(records) <= set(m["keys"]), "unexpected record")
    result = []
    for task in tasks:
        key = task.record_key
        reqs = by_task[key]
        entry = dict(slot=int(row["slot"]), group=row["group"], item=row["item"], seat=row["seat"],
                     other=row["other"], arm=task.arm_alias, historical=float(row["mean"]), **count(reqs))
        rec = records.get(key)
        if rec and "error" not in rec:
            entry.update(replay(task, root, rec, m, reqs, openings[key]))
        else:
            errors = [e["error_type"] for e in p.read_jsonl(root/"attempt_errors.jsonl") if e["record_key"] == key]
            entry.update(status="error" if rec else "partial" if reqs else "unstarted", score=None,
                         termination=errors[-1] if errors else progress["stop_reason"] or progress["state"],
                         deal=None, actions=None, decisions=None, tools=None, auto=None, comparison_tables=None,
                         matched=None, repairs=None, elapsed_s=None, trace_sha256=None)
        result.append(entry)
    check(progress["completed"] == sum(r["status"] in ("complete","invalid") for r in result), "coverage")
    batch = dict(slot=int(row["slot"]), item=row["item"], state=progress["state"], stop=progress["stop_reason"],
                 completed=progress["completed"], **usage, elapsed_s=progress["elapsed_s"],
                 unpriced=progress["usage"]["unpriced_requests"], source_count=sources(root, m, snapshot=True))
    for f in ("frozen_manifest.json", "requests.jsonl", "episodes.jsonl"):
        batch[f.split(".")[0]+"_sha256"] = sha256_file(root/f) if (root/f).exists() else None
    return result, batch


def paired(arms, bounds):
    groups = defaultdict(dict)
    for r in arms:
        check(r["arm"] not in groups[r["slot"]], "duplicate arm")
        groups[r["slot"]][r["arm"]] = r
    comparisons = []
    for slot, items in sorted(groups.items()):
        a, v = items[A], items[V]
        check(all(a[k] == v[k] for k in ("group", "item", "seat", "other", "historical")), "mismatched conditions")
        valid = a["status"] == v["status"] == "complete"
        upper = bounds[a["item"], a["seat"], a["other"]]
        check(all(r["score"] is None or r["score"] <= upper for r in (a, v)), "unexpected new upper bound")
        comparisons.append(dict(slot=slot, group=a["group"], item=a["item"], seat=a["seat"], other=a["other"],
                                historical=a["historical"], base=a["score"], v45=v["score"], paired=int(valid),
                                upper=upper, base_change=a["score"]-a["historical"] if a["score"] is not None else None,
                                v45_minus_base=v["score"]-a["score"] if valid else None,
                                base_tokens=a["tokens"] if not a["unknown_usage"] else None,
                                v45_tokens=v["tokens"] if not v["unknown_usage"] else None,
                                unknown_usage=a["unknown_usage"]+v["unknown_usage"],
                                token_delta=v["tokens"]-a["tokens"] if valid and not (a["unknown_usage"] or v["unknown_usage"]) else None,
                                base_requests=a["requests"], v45_requests=v["requests"],
                                base_s=a.get("elapsed_s"), v45_s=v.get("elapsed_s")))
    return comparisons


def aggregate(arms, comparisons):
    complete = {r["slot"] for r in comparisons if r["paired"]}
    out = []
    for side in (*SIDES, "all"):
        for arm in (A, V):
            cases = [r for r in arms if (side == "all" or r["group"] == side) and r["arm"] == arm]
            paired_cases = [r for r in cases if r["slot"] in complete]
            out.append(dict(group=side, arm=arm, planned=len(cases),
                            completed=sum(r["status"] == "complete" for r in cases), pairs=len(paired_cases),
                            mean_score=mean(r["score"] for r in paired_cases) if paired_cases else None,
                            **{k:sum(r[k] for r in paired_cases) for k in
                               ("deal", "decisions", "requests", "tools", "auto", "comparison_tables", "matched",
                                "repairs", *USAGE, "uncached_input_tokens", "tokens", "elapsed_s")},
                            attempted_requests=sum(r["requests"] for r in cases),
                            attempted_tokens_reported=sum(r["tokens"] for r in cases),
                            attempted_unknown_usage=sum(r["unknown_usage"] for r in cases)))
    return out


def main():
    locked()
    arms, batches, seen = [], [], set()
    for row in rows(HERE / "pilot.csv"):
        result, batch = verify_slot(row, seen)
        arms.extend(result)
        batches.append(batch)
    bounds = {(r["item"], r["seat"], r["other"]):int(r["upper"]) for r in rows(HERE/"ct_opportunity.csv")}
    comparisons = paired(arms, bounds)
    totals = aggregate(arms, comparisons)
    check(len(batches) == len(comparisons) == 4 and len(arms) == 8, "coverage")
    for field in ("requests", "failed", "unknown_usage", *USAGE, "tokens"):
        check(sum(r[field] for r in arms) == sum(r[field] for r in batches), "accounting " + field)
    for name, data in (("episodes", arms), ("batches", batches), ("pairs", comparisons), ("summary", totals)):
        csv_report(HERE / (name + ".csv"), data)
    for r in totals:
        print(*(r[k] for k in ("group","arm","pairs","mean_score","tokens","attempted_tokens_reported","requests","tools")))
    print("Verified", sum(b["requests"] for b in batches), "requests across", len(batches), "batches")
    from .technical import FOLDER
    if (FOLDER/"progress.json").exists() and read(FOLDER/"progress.json")["state"] in ("completed","paused","incomplete"):
        extra, batch = verify_slot(rows(HERE/"pilot.csv")[-1], seen, technical=True)
        csv_report(HERE/"technical_episodes.csv", extra)
        csv_report(HERE/"technical_batch.csv", [batch])
        csv_report(HERE/"technical_pair.csv", paired(extra, bounds))
        print("Separate transport check", batch["state"], batch["requests"], batch["tokens"])


if __name__ == "__main__":
    main()
