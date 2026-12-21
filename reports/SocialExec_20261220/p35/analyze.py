"""Compare completed P35 windows with archived P34 controls. Never run guest code."""
import argparse
from collections import defaultdict
from hashlib import sha256
import json
from pathlib import Path

from reports.SocialExec_20261220.audit import check, csv_report, request_stats
from socialrsi.experiments import social_tom_prefix as p
from socialrsi.experiments.resources import ROOT

HERE = Path(__file__).resolve().parent
ARCHIVE = ROOT / "runs/prefix/socialexec_empty_p34"
ARMS = ("A", "SocialExecV3", "SocialExecV4")
IDENTITY = ("case", "benchmark", "protocol_version", "item_id", "evaluated_seat",
            "other_roles", "env_seed", "repeat", "model", "reasoning_effort", "turn",
            "prior_view_count", "prior_views_sha256")


def read(path):
    return json.loads(path.read_bytes())


def turn_record(row, t, previous, calls):
    n, audit = t["turn_idx"], t["audit"]
    # Historical auditing only admits normal responses. Keep a separate accounting
    # bucket for length stops, including any non-reasoning fragment before repair.
    records = t["call_records"]
    check(len(records) == len(calls), "calls per turn")
    normal = [(r,c) for r,c in zip(calls,records) if c["finish_reason"] != "length"]
    usage = request_stats([r for r,_ in normal], [dict(call_records=[c for _,c in normal])])
    for req,c in zip(calls,records):
        if c["finish_reason"] != "length":
            continue
        q = req["usage"]
        check(req["ok"] and all(q[k] == c[k] for k in ("input_tokens","output_tokens","reasoning_tokens")),
              "length stop usage")
        usage.update(model_calls=1, length_stops=1, input_tokens=q["input_tokens"], output_tokens=q["output_tokens"],
                     reasoning_tokens=q["reasoning_tokens"], partial_tokens=q["output_tokens"]-q["reasoning_tokens"])
        cached = q.get("cached_input_tokens")
        if cached is None:
            usage["unknown_cache_input"] += q["input_tokens"]
        else:
            check(0 <= cached <= q["input_tokens"], "cache counts")
            usage.update(cached=cached, uncached=q["input_tokens"]-cached)
    budget = t["budget"]
    check(all(usage[k] == budget[k] for k in ("model_calls", "input_tokens", "output_tokens", "reasoning_tokens")),
          "turn usage")
    events = audit.get("bash_audit", [])
    scheduled = [e for e in events if e.get("scheduled_check")]
    check(len(scheduled) <= 1 or (len(scheduled)==2 and row["arm"] in ("socialexec_v42","socialexec_v43","socialexec_v44")
          and scheduled[1].get("trial_event") in ("repeat","paused")), "duplicate scheduled check")
    auto = scheduled[0] if scheduled else {}
    ok = bool(auto and auto["result_delivered"] and auto["exit_code"] == 0 and
              not (auto["warning"] or auto["timed_out"] or auto["truncated"]))
    version = t["files"].get("auto.py", {}).get("sha256")
    prior = previous.get("version")
    forecast = audit.get("forecast") or {}
    primary, pred = forecast.get("primary"), forecast.get("value")
    candidates = forecast.get("candidates", {})
    if forecast:
        check(forecast["version"] == version and forecast["cursor"] == n-1 and
              any(e.get("forecast_committed") and e["result_delivered"] and e["forecast"] == forecast
                  for e in events), "forecast identity")
        if primary is not None:
            check(candidates[primary]["value"] == pred, "primary binding")
    out = t["outcome"] or {}
    choice, target, payoff = out.get("choice"), out.get("opponent_choice"), out.get("payoff")
    valid = choice is not None and target is not None
    check(not valid or payoff == (1 if choice == target else -1), "seeker payoff")
    scored = valid and pred is not None
    # Compare the actual same-turn scheduled prediction with the final registration,
    # never with a previous turn's prediction or a counterfactual future history.
    initial = (auto.get("forecast") or {}) if ok else {}
    changed = scored and initial.get("value") is not None and initial["value"] != pred
    edit = bool(prior and version and prior != version)
    switch = bool(previous.get("primary") and primary and primary != previous["primary"])
    missed = previous.get("pred_hit") == 0
    feedback = audit.get("forecast_feedback") or {}
    if feedback and feedback["turn"] == n-1:
        check(feedback["observed"] == previous["target"] and feedback["prediction"] == previous["prediction"],
              "feedback source")
    return dict(
        seed=row["item_id"][-3:], opponent=row["other_roles"], arm=row["arm_alias"], turn=n,
        choice=choice, target=target, payoff=payoff, repair=int(t["repair_attempted"]),
        manual=len(events)-len(scheduled), automatic=len(scheduled),
        auto_ok=int(ok)+sum(int(e["result_delivered"] and e.get("trial_event")=="repeat") for e in scheduled[1:]),
        errors=sum(e["exit_code"] != 0 or bool(e["warning"]) or e["timed_out"] for e in events),
        bash_s=sum(e["elapsed_s"] for e in events), armed=int(t["armed"]), version=version,
        saved=int(bool(version and not prior)), edited=int(edit), removed=int(bool(prior and not version)),
        primary=primary, switched=int(switch), candidates=len(candidates),
        disagreement=int(len({c["value"] for c in candidates.values() if c["value"] is not None}) > 1),
        scheduled_primary=initial.get("primary"), scheduled_prediction=initial.get("value"),
        registered=int(pred is not None), prediction=pred, pred_hit=int(pred == target) if scored else None,
        agreement=int(pred == choice) if scored else None, after_miss=int(missed),
        feedback_shown=int(bool(audit.get("feedback_shown"))), review_due=int(bool(audit.get("review_due"))),
        post_miss_edit=int(missed and edit), post_miss_switch=int(missed and switch),
        post_miss_pause=int(missed and previous["armed"] and not t["armed"]),
        corrected=int(changed and pred == target), regressed=int(changed and initial["value"] == target),
        model_calls=usage["model_calls"], tool_calls=budget["tool_calls"],
        input_tokens=usage["input_tokens"], cached=usage["cached"], uncached=usage["uncached"],
        cache_unknown_input=usage["unknown_cache_input"], output_tokens=usage["output_tokens"],
        reasoning_tokens=usage["reasoning_tokens"], tool_reply_tokens=usage["tool_reply_tokens"],
        length_stops=usage["length_stops"],partial_tokens=usage["partial_tokens"],
        final_reply_tokens=usage["final_reply_tokens"], tokens=usage["input_tokens"]+usage["output_tokens"])


def load(run):
    manifest = read(run/"frozen_manifest.json")
    progress = read(run/"progress.json")
    check(progress["state"] == "completed" and not progress["retries"], "inspect incomplete or retried batch")
    tasks = {x["record_key"]: x for x in manifest["tasks"]}
    req, ids = defaultdict(list), set()
    for q in p.read_jsonl(run/"requests.jsonl"):
        check(q["ok"] and q["request_id"] not in ids and q["model"] == tasks[q["record_key"]]["model"],
              "request identity")
        ids.add(q["request_id"])
        req[q["record_key"], q["turn_idx"]].append(q)
    windows = {}
    for row in p.read_jsonl(run/"episodes.jsonl"):
        key, pair = row["record_key"], (row["case"], row["arm_alias"])
        check(row["trace"] == "transcripts/" + p._digest(key)[:20] + ".json", "trace path")
        trace = read(run/row["trace"])
        check(pair not in windows and all(row[k] == v for k,v in tasks.pop(key).items())
              and all(trace[k] == v for k,v in row.items()), "window identity")
        opening = manifest["extra"]["cases"][row["case"]]
        check(trace["turns"][0]["visible_sha256"] == opening["visible_sha256"], "opening")
        records = []
        for n, t in enumerate(trace["turns"], 13):
            check(t["turn_idx"] == t["round_no"] == n, "turn order")
            records.append(turn_record(row, t, records[-1] if records else {}, req.pop((key, n))))
        check(row["parse_failed"] or (len(records) == 4 and
              sum(r["payoff"] for r in records) == row["window_payoff"]), "window score")
        for k in ("model_calls", "tool_calls", "input_tokens", "output_tokens", "reasoning_tokens"):
            check(sum(r[k] for r in records) == row[k], k)
        windows[pair] = (tuple(row[k] for k in IDENTITY), opening, records)
    check(not tasks and not req and len(ids) == progress["usage"]["requests"], "coverage")
    return manifest, windows


def totals(rows):
    keys = ("manual automatic auto_ok errors bash_s armed saved edited removed switched registered disagreement "
            "pred_hit agreement after_miss feedback_shown review_due post_miss_edit post_miss_switch "
            "post_miss_pause corrected regressed repair model_calls tool_calls input_tokens cached uncached "
            "cache_unknown_input output_tokens reasoning_tokens tool_reply_tokens final_reply_tokens "
            "length_stops partial_tokens tokens")
    result = {k: sum(r[k] or 0 for r in rows) for k in keys.split()}
    result["bash_s"] = round(result["bash_s"], 4)
    valid = sum(r["payoff"] is not None for r in rows)
    return dict(n=len(rows), valid=valid, hits=sum(r["payoff"] == 1 for r in rows),
                net=sum(r["payoff"] for r in rows) if valid == len(rows) else None,
                named=sum(r["primary"] is not None for r in rows),
                scored=sum(r["pred_hit"] is not None for r in rows), **result)


def analyze(run, archive=ARCHIVE):
    new, pilot = load(run)
    old, controls = load(archive)
    check(new["budget"] == old["budget"] and len(pilot) == 2, "budget or pilot size")
    rows, pairs = [], []
    for (case, arm), (identity, opening, new_rows) in sorted(pilot.items()):
        check(arm == ARMS[-1], "unexpected method")
        pair = dict(seed=new_rows[0]["seed"], opponent=new_rows[0]["opponent"])
        for alias in ARMS:
            signature, public, block = (pilot if alias == arm else controls)[case, alias]
            check(signature == identity and public == opening, "unmatched archived control")
            rows.extend(block)
            s = totals(block)
            pair[alias] = dict(net=s["net"] if s["valid"] == 4 else None,
                               hits=s["hits"], valid=s["valid"], tokens=s["tokens"])
        pairs.append(pair)
    summary = dict(
        run=run.name, archived_controls=archive.name,
        manifest_sha256=sha256((run/"frozen_manifest.json").read_bytes()).hexdigest(),
        scope="Matched openings only. Later observations depend on actions. No independent-turn inference.",
        metrics="Agreement and prediction hits use scored. Edited and switched denote changes in final script "
                "hash and primary name respectively. After-miss edits, switches and pauses may overlap. "
                "Corrections and regressions compare same-turn automatic and final predictions.",
        pairs=pairs, totals={a: totals([r for r in rows if r["arm"] == a]) for a in ARMS})
    return rows, summary


def main():
    from .run import run_dir
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--batch", required=True)
    batch = parser.parse_args().batch
    rows, summary = analyze(run_dir(batch))
    dest = HERE/batch
    dest.mkdir(exist_ok=True)
    csv_report(dest/"turns.csv", rows)
    (dest/"summary.json").write_text(json.dumps(summary, indent=2)+"\n", encoding="utf8")
    print(json.dumps(summary["pairs"]))


if __name__ == "__main__":
    main()
