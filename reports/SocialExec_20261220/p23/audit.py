"""Offline four-arm audit. Run as python -m reports.SocialExec_20261220.p23.audit."""
import argparse
from collections import Counter, defaultdict
from dataclasses import asdict
import hashlib
import json
from pathlib import Path

from reports.SocialExec_20261220.audit import check, csv_report, request_stats, work_stats
from reports.SocialExec_20261220.p23.slots import group_receipts, verify_hand
from socialrsi.agents.social_tom.workspace_c import domain_metrics
from socialrsi.analysis.social_tom_work import audit_turns
from socialrsi.experiments import social_tom_prefix as p
from socialrsi.experiments.resources import ROOT
from socialrsi.workspace import domain

HERE = Path(__file__).resolve().parents[1]
ARMS = ("A", "DomainTools", "SocialExec", "SocialExec+Domain")
COMPARISONS = ((1, 0), (3, 2), (2, 0), (3, 1))
METRICS = ("model_calls", "uncached", "output_tokens", "reasoning_tokens", "tool_calls", "elapsed_s")


def read(path):
    return json.loads(path.read_bytes())


def verify(prefix, r, turns, slots):
    """Rebuild each seat view before replaying a query. Never replay model shell code."""
    seat = r["evaluated_seat"]
    with p.replay(prefix.source, prefix.history) as (adapter, state):
        for i, t in enumerate(turns):
            view = adapter.seat_view(state, seat)
            check(adapter.current_actor(state) == seat and (i or view == prefix.visible.view), "opening")
            check(t["turn_idx"] == prefix.visible.decision + i and t["round_no"] == view.round_no, "timing")
            if "window_payoff" in r:
                check(t["visible_sha256"] == p._digest(asdict(view)), "window observation")
            params = adapter.shell_projection(state, seat, t["turn_idx"])["parameters"]
            if adapter.name == "hanabi" and group_receipts(t):
                verify_hand(params, t["audit"]["domain_audit"])
                combined = domain.query("hanabi", params, {"all_slots": True})
                slots.append(dict(case=r["case"], arm=r["arm_alias"], **group_receipts(t, combined)))
            for entry in t["audit"].get("domain_audit", []):
                try:
                    answer = domain.query(adapter.name, params, entry["args"])
                except ValueError as exc:
                    check(not entry["ok"] and entry["error"] == str(exc), "domain rejection")
                    continue
                check(entry["ok"] and json.loads(json.dumps(answer)) == entry["evidence"], "domain answer")
                if adapter.name == "ct":
                    game = state.game
                    table = game.utility_function[game.locations[state.evaluated_seat_id]]
                    holdings = answer.get("holdings_and_utility") or [
                        (row["holding"], row["utility"]) for row in answer.get("rows", [])]
                    for h, u in holdings:
                        check(int(table[type(game).convert_chips(list(h), game.bin_max)]) == u, "CT score")
            if t["audit"]["submitted_action"] is None:
                check(r["parse_failed"] and i == len(turns) - 1, "missing action")
                break
            raw = t["audit"]["submitted_action"]["payload"]
            action, error, _ = adapter.parse_action(state, seat, json.dumps(raw))
            check(action is not None, error)
            check(p.branch(adapter, state, action) == t.get("outcome", r.get("outcome")), "native response")


def usage(r, turns, attempts):
    success = [a for a in attempts if a["ok"]]
    counts = request_stats(success, turns)
    counts.update(work_stats(turns))
    counts.update(domain_metrics([e for t in turns for e in t["audit"].get("domain_audit", [])]))
    counts.update(elapsed_s=r["elapsed_s"], tool_calls=r["tool_calls"], requests=len(attempts),
                  failed_requests=len(attempts) - len(success), parse_failed=int(r["parse_failed"]),
                  repairs=sum(t["repair_attempted"] for t in turns))
    for k in ("cached", "uncached", "unknown_cache_input", "scripts_created", "scripts_changed",
              "tool_reply_tokens", "final_reply_tokens", "clipped", "bash_s", "queue_s"):
        counts.setdefault(k, 0)
    for k in ("input_tokens", "output_tokens", "reasoning_tokens", "model_calls", "bash_calls",
              "domain_calls", "domain_evidence_delivered", "domain_errors"):
        check(counts[k] == r.get(k, 0), "usage mismatch " + k)
    check(counts["known_cache_calls"] == counts["model_calls"], "partial cache coverage")
    return counts


def decision(r, t, w, metadata):
    audit = t["audit"]
    arm = r["arm_alias"]
    bash, queries = audit.get("bash_audit", []), audit.get("domain_audit", [])
    check(not bash or arm in ARMS[2:], "unauthorized Bash")
    check(not queries or arm in (ARMS[1], ARMS[3]), "unauthorized domain")
    check(t["budget"]["tool_calls"] <= 8 and t["budget"]["model_calls"] <= 9, "turn budget")
    check(not audit.get("program_submitted") and not audit.get("smoke_probe"), "unexpected action path")
    outcome = t.get("outcome", r.get("outcome")) or {}
    action = (audit.get("submitted_action") or {}).get("payload")
    fields = {k: outcome.get(k) for k in (
        "terminal_score", "deal_reached", "focal_gain", "other_gain", "choice", "opponent_choice", "payoff",
        "focal_points", "partner_points", "life_delta", "info_delta", "critical_discards")}
    return dict(case=r["case"], arm=arm, turn=t["round_no"],
                visible_sha256=t.get("visible_sha256", metadata["visible_sha256"]),
                action=json.dumps(action, separators=(",", ":")), **fields,
                model_calls=t["budget"]["model_calls"], bash=w["bash_calls"], **domain_metrics(queries),
                error_calls=w["error_calls"], reminder=w["work_reminder_turns"], note_write=w["note_write_calls"],
                reuse=w["verified_script_reuse_turns"], automatic=w["scheduled_checks"],
                post_exec_changed=audit.get("post_exec_action_changed"))


def contrasts(by_case):
    rows = []
    for label, group in by_case.items():
        if set(group) != set(ARMS) or any(v["parse_failed"] for v in group.values()):
            continue
        x = [group[arm] for arm in ARMS]
        for a, b in COMPARISONS:
            rows.append(dict(case=label, arm=ARMS[a], baseline=ARMS[b],
                             **{k: x[a][k] - x[b][k] for k in METRICS}))
    return rows


def audit(batch, native):
    dest = HERE / f"p{batch}"
    run = ROOT / "runs/prefix" / f"socialexec_controls_p{batch}"
    manifest = read(run / "frozen_manifest.json")
    check(manifest == read(run / "preview_manifest.json"), "changed preflight")
    reference = "socialexec_unified_p21" if batch == 23 else "socialexec_rhs_p22"
    old = read(run.parent / reference / "frozen_manifest.json")
    cases = manifest["extra"]["cases"]
    check(old["extra"]["cases"] == cases and manifest["split"] == "screen", "changed cases")
    check(all(old[k] == manifest[k] for k in ("budget", "model", "effort", "docker_image_id", "upstream")),
          "protocol mismatch")
    steps = manifest["extra"].get("steps", 1)
    tasks = {t["record_key"]: t for t in manifest["tasks"]}
    check(len(tasks) == len(cases) * 4 and len(tasks) * steps == 24, "plan size")
    check({(t["case"], t["arm_alias"]) for t in tasks.values()} ==
          {(label, arm) for label in cases for arm in ARMS}, "design")
    requests = defaultdict(list)
    for req in p.read_jsonl(run / "requests.jsonl"):
        check(req["record_key"] in tasks, "unknown request")
        requests[req["record_key"]].append(req)
    done = {}
    for r in p.read_jsonl(run / "episodes.jsonl"):
        if r.get("error"):
            continue
        key = r["record_key"]
        check(key in tasks and key not in done, "unexpected or duplicate episode")
        done[key] = r
    totals, groups = defaultdict(Counter), defaultdict(dict)
    prefixes, decisions, records, query_rows, slots = {}, [], [], [], []
    for key, task in tasks.items():
        if key not in done:
            continue
        r = done[key]
        arm, label = r["arm_alias"], r["case"]
        check(r["trace"] == "transcripts/" + p._digest(key)[:20] + ".json", "trace path")
        trace = read(run / r["trace"])
        check(all(trace[k] == r[k] == v for k, v in task.items()), "identity")
        turns = trace["turns"]
        check((r["parse_failed"] or len(turns) == steps) and 1 <= len(turns) <= steps, "turn count")
        if steps > 1 and not r["parse_failed"]:
            check(sum(t["outcome"]["payoff"] for t in turns) == r["window_payoff"], "window score")
        if steps == 1:
            check(r["outcome"] == trace["outcome"], "duplicate outcome")
        if native:
            if label not in prefixes:
                prefixes[label] = p.load_prefix(label, ROOT / "runs", manifest["upstream"], prior_views=True)
                check(prefixes[label].metadata() == cases[label], "prefix")
            verify(prefixes[label], r, turns, slots)
        counts = usage(r, turns, requests[key])
        totals[arm].update(counts)
        groups[label][arm] = counts
        records.append(dict(case=label, arm=arm, window_payoff=r.get("window_payoff"), **counts))
        for t, w in zip(turns, audit_turns(turns), strict=True):
            decisions.append(decision(r, t, w, cases[label]))
            for i, e in enumerate(t["audit"].get("domain_audit", []), 1):
                query_rows.append(dict(case=label, arm=arm, turn=t["round_no"], query=i,
                                       args=json.dumps(e["args"], separators=(",", ":")), ok=e["ok"],
                                       error=e.get("error"), delivered=e["result_delivered"], seconds=e["elapsed_s"]))
    matched = contrasts(groups)
    if slots:
        csv_report(dest / "slot_receipts.csv", slots)
    for name, rows in (("usage", records), ("turns", decisions), ("queries", query_rows), ("deltas", matched),
                       ("totals", [dict(arm=arm, **totals[arm]) for arm in ARMS])):
        csv_report(dest / (name + ".csv"), rows)
    journal = [q for attempts in requests.values() for q in attempts]
    progress = read(run / "progress.json")
    summary = dict(state=progress["state"], stop_reason=progress["stop_reason"], elapsed_s=progress["elapsed_s"],
                   manifest_sha256=hashlib.sha256((run / "frozen_manifest.json").read_bytes()).hexdigest(),
                   completed=len(done), planned=len(tasks), decisions=len(decisions), complete_units=len(matched) // 4,
                   physical_requests=len(journal), failed_requests=sum(not r["ok"] for r in journal),
                   priced_requests=sum(r.get("cost_usd") is not None for r in journal),
                   retries=progress["retries"], uncompleted_requests=sum(len(requests[k]) for k in tasks if k not in done))
    p.save_snapshot(dest / "summary.json", summary)
    print(batch, summary, "native", native)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native", action="store_true")
    parser.add_argument("--batch", type=int, choices=(23, 24))
    args = parser.parse_args()
    for n in ([args.batch] if args.batch else (23, 24)):
        audit(n, args.native)
