"""Offline P57 audit. Replay CT, never execute guest text or make model requests."""
from decimal import Decimal
from hashlib import sha256
import re

from reports.SocialExec_20261220.audit import csv_report
from reports.SocialExec_20261220.p55 import audit as old
from reports.SocialExec_20261220.p56 import audit as previous
from socialrsi.runtime.accounting import _accumulate, _empty
from . import diagnostics, preflight, stats
from .run import (
    CONCURRENCY, HERE, LIMITS, REVISIONS, RUN, base, check, example_command, p, read, rhs, sha,
)


def comparisons(entries, detail, tag, out):
    """A saved program, a delivered comparison, and a ranking are separate observations."""
    source = example_command().split("\n",1)[1].removesuffix("PY")
    example = sha256(source.encode()).hexdigest()
    scores = old.scores_for(tag["case"])
    best = max(scores.values())
    attempts = []
    for e in entries:
        command = e["command"].strip()
        table = e.get("comparison")
        rejected = bool(e.get("comparison_error"))
        submitted = bool(re.match(r"^python3?\s+-m\s+w\s+compare\b",command))
        rerun = command in ("python compare.py","python3 compare.py")
        if not (submitted or rerun or rejected or table):
            continue
        item = dict(**tag, call=e["call"], install=int(submitted), rerun=int(rerun), rejected=int(rejected),
                    delivered=int(bool(table and e["result_delivered"])), copied=int(command==example_command()))
        if item["delivered"]:
            rows = table["rows"]
            values = [row["expected"] for row in rows]
            top = max(values)
            gap = top-min(values)
            winners = [i for i,v in enumerate(values) if top-v<=1e-8]
            selected = e.get("comparison_committed")
            zeros = all(u==0 for row in rows for _,_,u in row["responses"])
            best_rows = [i for i,row in enumerate(rows) if "offer" in row["action"] and
                         scores[old.compact(row["action"]["offer"])]==best]
            item.update(version=table["version"], copied=int(table["version"]==example),
                        candidates=len(rows), zero_utilities=int(zeros), range_ev=gap, non_tied=int(gap>1e-8),
                        top_count=len(winners), matched=int(selected is not None),
                        strict_top=int(len(winners)==1 and selected==winners[0]),
                        best_in_table=int(bool(best_rows)),
                        best_ranked_first=int(len(winners)==1 and winners[0] in best_rows))
        attempts.append(item)
    out.setdefault("attempts",[]).extend(attempts)
    tables = [x for x in attempts if x["delivered"]]
    ranked = [x for x in tables if x["non_tied"]]
    check(len(tables)==detail["valid_tables"] and sum(x["matched"] for x in tables)==detail["matched"]
          and int(any(x["best_in_table"] for x in tables))==detail.get("best_in_table",0), "comparison drift")
    return dict(attempts=len(attempts), tried=int(bool(attempts)), rejected=sum(x["rejected"] for x in attempts),
                copied=int(any(x["copied"] for x in attempts)), non_tied=int(bool(ranked)), non_tied_tables=len(ranked),
                tied_tables=len(tables)-len(ranked), zero_tables=sum(x["zero_utilities"] for x in tables),
                matched_non_tied=sum(x["matched"] for x in ranked), strict_top=sum(x["strict_top"] for x in ranked),
                best_ranked_first=int(any(x["best_ranked_first"] for x in ranked)))


def journal(tasks, m, out):
    status = read(RUN/"progress.json")
    schedule, = p.read_jsonl(RUN/"scheduling.jsonl")
    check(not status["active"] and status["state"] in ("completed","paused","incomplete")
          and status["completed"]==schedule["completed_count"] and 0<schedule["peak_concurrency"]<=CONCURRENCY,
          "invalid scheduling data")
    check(m["extra"]["limits"]==LIMITS and status["token_budget"]==LIMITS["max_tokens"]
          and status["balance"]["limit"]==LIMITS["max_balance_drop"],"budget mismatch")
    total = _empty()
    units = {t.record_key:_empty() for t in tasks}
    grouped = {k:[] for k in units}
    seen = set()
    # Journal rows are written on completion. Across workers, completion order is not dispatch order.
    journal_rows = list(p.read_jsonl(RUN/"requests.jsonl"))
    for q in journal_rows:
        key = q["record_key"]
        i = m["keys"].index(key)
        t = tasks[i]
        check(q["attempt"]==1 and q["model"]==rhs.MODEL and not base.b32.stop(units[key],{},limits=LIMITS),
              "attempt or local budget mismatch")
        if q.get("request_id"):
            check(q["request_id"] not in seen,"duplicate request")
            seen.add(q["request_id"])
        else:
            check(not q["ok"],"missing response id")
        grouped[key].append(q)
        _accumulate(total,q)
        _accumulate(units[key],q)
        out["dispatch"].append(dict(game="ct",slot=i+1,pair=t.pair,revision=t.revision,
            number=len(grouped[key]), ok=int(q["ok"]), **old.cost([q])))
    check(all(total[k]==status["usage"][k] for k in (*old.USAGE,"requests","failed_requests","unknown_usage",
          "unpriced_requests","provider_reported_usd","uncached_input_tokens")), "journal drift")
    out["ledger"].append(dict(game="ct",state=status["state"],stop=status["stop_reason"],
        completed=status["completed"],drawdown=status["balance"]["drawdown"],elapsed_s=status["elapsed_s"],
        peak_concurrency=schedule["peak_concurrency"], scheduler_s=schedule["wall_clock_s"],
        sources=len(m["hashes"]),manifest_sha256=sha(RUN/"frozen_manifest.json"),
        requests_sha256=sha(RUN/"requests.jsonl"),episodes_sha256=sha(RUN/"episodes.jsonl"),
        scheduling_sha256=sha(RUN/"scheduling.jsonl"), **old.cost(journal_rows)))
    return grouped


def collect(out):
    pr,tasks,m,out["preflight"] = preflight.inspect()
    check(m==read(RUN/"frozen_manifest.json"), "changed after preflight")
    out["ceilings"].append(old.check_actions(pr))
    view = p._trial_projection(p.SEATS["ct"](),pr.visible,"P1",pr.visible.decision)["parameters"]
    groups = journal(tasks,m,out)
    episodes = list(p.read_jsonl(RUN/"episodes.jsonl"))
    good = {ep["record_key"]:ep for ep in episodes if not ep.get("error")}
    keys = {ep["record_key"] for ep in episodes}
    check(len(episodes)==len(keys) and keys<=set(groups) and len(good)==out["ledger"][0]["completed"],
          "missing or duplicate episodes")
    for i,t in enumerate(tasks,1):
        key = t.record_key
        qs = groups[key]
        tag = dict(game="ct",slot=i,pair=t.pair,case=t.item_id,decision=pr.visible.decision,
                   arm=old.NAMES[t.arm_alias],revision=t.revision,first_revision=tasks[2*(t.pair-1)].revision)
        info = dict(**tag, status="partial" if qs else "unstarted", score=None, **old.cost(qs))
        out["trials"].append(info)
        if key not in good:
            continue
        ep = good[key]
        check(all(ep[k]==v for k,v in t.manifest_entry().items()) and ep["decisions"]==1
              and ep["trace"]=="transcripts/"+p._digest(key)[:20]+".json", "episode identity")
        trace = RUN/ep["trace"]
        raw = read(trace)
        turn, = raw.pop("turns")
        check(raw==ep and p._digest(turn["first"])==m["extra"]["opening_hashes"][key] and
              turn["audit"]["api_reference_sha256"]==
              m["workspace_variants"][t.arm][str(t.revision)]["api_reference_sha256"], "prompt drift")
        calls = turn["call_records"]
        paid = [q for q in qs if q["ok"]]
        check(0<len(calls)==len(paid)==turn["budget"]["model_calls"]==ep["model_calls"]<=5 and
              all(q["turn_idx"]==turn["turn_idx"] and q["round_no"]==turn["round_no"] for q in qs) and
              all(c["requested_effort"]==rhs.EFFORT and
                  0<c["requested_max_tokens"]<=m["budget"]["max_tokens_per_call"] and
                  all(c[k]==q["usage"][k] for k in old.USAGE[:3]) for c,q in zip(calls,paid,strict=True)) and
              all(turn["budget"][k]==ep[k]==old.count(paid)[k] for k in old.USAGE[:3]), "usage drift")
        detail = previous.verify_turn(t,pr,turn,tag,out)
        valid = bool(turn["outcome"] and not turn["used_fallback"])
        score = detail.get("score") if valid else None
        check(score==ep["score"] and valid==ep["valid"] and detail["tool_calls"]==ep["tool_calls"],"score drift")
        info.update(detail)
        info.update(comparisons(turn["audit"]["bash_audit"],detail,tag,out))
        info.update(diagnostics.inspect(turn,info,tag,view,out["offers"],out))
        head, rest = old.cost(qs[:1]), old.cost(qs[1:])
        info.update(status="complete" if score is not None else "invalid",score=score,model_calls=len(calls),
                    positive=int(score>0) if valid else None,elapsed_s=ep["elapsed_s"],trace_sha256=sha(trace),
                    first_input=head["input_tokens"],later_input=rest["input_tokens"],
                    first_tokens=head["tokens"],later_tokens=rest["tokens"],
                    first_usd=head["reported_usd"],later_usd=rest["reported_usd"],
                    first_cached=head["cached_input_tokens"],later_cached=rest["cached_input_tokens"])


def analyze():
    out = old.tables()
    collect(out)
    for name in ("requests","failed","unknown_usage","unknown_price","tokens","input_tokens","output_tokens",
                 "cached_input_tokens","uncached_input_tokens","reasoning_tokens","reported_usd"):
        totals = {sum(Decimal(str(r[name])) for r in out[k]) for k in ("ledger","trials","dispatch")}
        check(len(totals)==1, "ledger mismatch "+name)
    out["paired"] = stats.paired(out["trials"])
    out["summary"] = stats.summarize(out["trials"])
    out["choices"] = stats.choices(out["trials"])
    out["sensitivity"] = stats.sensitivity(out["paired"])
    out["phases"] = old.stats.call_costs([dict(t,arm=t["revision"]) for t in out["trials"]],
                                        out["dispatch"],{v:v for v in REVISIONS})
    for r in out["phases"]:
        r["revision"] = r.pop("arm")
    return out


if __name__=="__main__":
    tables = analyze()
    for name,rows in tables.items():
        if rows:
            columns = dict.fromkeys(k for r in rows for k in r)
            csv_report(HERE/(name+".csv"),[{**columns,**r} for r in rows])
    for r in tables["summary"]:
        print({k:r[k] for k in ("revision","decisions","tried","with_table","non_tied","strict_top","selected_best",
                                "mean_score","median_score","requests","tokens","reported_usd")})
