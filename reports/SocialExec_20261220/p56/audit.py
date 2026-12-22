"""Audit P56 fresh samples against frozen, matched P55 prompts. No guest code or model calls."""
import argparse
from dataclasses import asdict
from decimal import Decimal
import json
import re

from reports.SocialExec_20261220.audit import csv_report
from reports.SocialExec_20261220.p55 import audit as old
from socialrsi.runtime.accounting import _accumulate, _empty
from . import preflight, stats
from .run import GAMES, HERE, LIMITS, base, check, design, folder, p, read, rhs, sha, sources


def journal(root, tasks, manifest, seen, out):
    game = tasks[0].benchmark
    status = read(root/"progress.json")
    limits = LIMITS[game]
    check(not status["active"] and status["state"] in ("completed","paused","incomplete"), "batch still active")
    check(manifest["extra"]["limits"]==limits and status["token_budget"]==limits["max_tokens"]
          and status["balance"]["limit"] == limits["max_balance_drop"], "budget mismatch")
    grouped = {t.record_key:[] for t in tasks}
    total = _empty()
    last = -1
    for q in p.read_jsonl(root/"requests.jsonl"):
        i = manifest["keys"].index(q["record_key"])
        t = tasks[i]
        check(i>=last and q["attempt"]==1 and q["model"]==rhs.MODEL, "dispatch drift")
        if q.get("request_id"):
            check(q["request_id"] not in seen, "duplicate request")
            seen.add(q["request_id"])
        else:
            check(not q["ok"], "unidentified response")
        if i!=last:
            before = total.copy()
            last = i
        check(not base.b32.stop(total,before,limits=limits), "request over budget")
        grouped[t.record_key].append(q)
        out["dispatch"].append(dict(game=game,slot=i+1,pair=t.pair,revision=t.revision,
            number=len(grouped[t.record_key]),ok=int(q["ok"]),**old.cost([q])))
        _accumulate(total,q)
    check(all(total[k]==status["usage"][k] for k in (*old.USAGE,"requests","failed_requests","unknown_usage",
        "unpriced_requests","provider_reported_usd","uncached_input_tokens")), "journal drift")
    allq = [q for qs in grouped.values() for q in qs]
    out["ledger"].append(dict(game=game,state=status["state"],stop=status["stop_reason"],
        completed=status["completed"],drawdown=status["balance"]["drawdown"],elapsed_s=status["elapsed_s"],
        sources=sources(root,manifest),manifest_sha256=sha(root/"frozen_manifest.json"),
        requests_sha256=sha(root/"requests.jsonl") if allq else None,
        episodes_sha256=sha(root/"episodes.jsonl") if (root/"episodes.jsonl").is_file() else None,
        **old.cost(allq)))
    return grouped


def utility_rows(text, holding, utility):
    """Count only self-labelled own holdings or the exact two-column utility table observed in CT."""
    vec = re.escape(str(tuple(holding)))
    pattern = rf"^(?:{utility} {vec}|mineU {utility} P0U -?\d+ P0 \([0-9, ]+\) mine {vec})$"
    return len(re.findall(pattern, text, re.MULTILINE))


def printed_offers(turn, tag, view, catalogue, entries, out):
    # P55 matched list notation. The new run also printed Python tuples, sometimes for the OTHER seat.
    prices = {old.compact(v):net for v, net, _, _ in catalogue["proposals"]}
    fee = (view["actions_elapsed"]+2)*view["rules"]["action_cost"]
    for e in turn["audit"]["bash_audit"]:
        rendered = old.preview.ordinary(e)
        if not e["result_delivered"] or not rendered:
            continue
        for entry in entries:
            key = entry["offer"]
            if key not in prices:
                continue
            utility = prices[key]+view["own_initial_utility"]+fee
            raw, visible, default = (utility_rows(s, json.loads(key), utility)
                                     for s in (e["stdout"], rendered[0], rendered[1]))
            if raw or visible or default:
                check(raw >= max(visible, default), "invented price line")
                entry["holding_in_output"] |= int(visible>0)
                entry["holding_in_default"] |= int(default>0)
                out.setdefault("ct_prints", []).append(dict(**tag, call=e["call"], offer=key,
                    own_utility=utility, if_accepted=prices[key], native_score=entry["native_score"],
                    chosen=entry["chosen"], best=entry["best"], raw=raw, visible=visible,
                    default_visible=default, clipped=int(e["preview_clipped"]), receipt_sha256=e["receipt_sha256"]))


def verify_turn(t, pr, turn, tag, out):
    """Reparse and resolve one seat action, with the same procedure for P55 and P56."""
    seat, game = t.evaluated_seat, t.benchmark
    with p.replay(pr.source,pr.history) as (adapter,state):
        v = p._snapshot(adapter,state,seat)
        check(turn["turn_idx"] == v.decision and turn["round_no"]==v.view.round_no and
              turn["visible_sha256"]==p._digest(asdict(v.view))==p._digest(asdict(pr.visible.view)),
              "visible input drift")
        projection = p._trial_projection(adapter,state,seat,v.decision)
        action,error,_ = adapter.parse_action(state,seat,turn["submitted"])
        payload = (turn["audit"].get("submitted_action") or {}).get("payload")
        if turn["used_fallback"] and payload:
            action,error,_ = adapter.parse_action(state,seat,json.dumps(payload))
        check((action.payload if action else None)==payload, error or "action mismatch")
        result = p.branch(adapter,state,action) if action else None
        check(result==turn["outcome"],"native result drift")
        catalogue = None
        details = {}
        if game=="rhs":
            old.feedback_shown(turn,None,projection)
            if result:
                hit = int(result["choice"]==result["opponent_choice"])
                check(seat=="seeker" and result["payoff"]==2*hit-1 and
                      result["opponent_choice"]==pr.original["opponent_choice"], "RHS score")
                details = dict(score=result["payoff"],choice=result["choice"],hit=hit,opp=result["opponent_choice"])
        else:
            catalogue = base.ct_offers.catalogue(projection["parameters"],projection["public_moves"],seat)
            if result:
                scores = old.scores_for(t.item_id)
                entries = []
                cov = old.coverage(turn,catalogue,scores,tag,entries)
                printed_offers(turn, tag, projection["parameters"], catalogue, entries, out)
                out["offers"].extend(entries)
                cov["best_holding_in_output"] = int(any(e["best"] and e["holding_in_output"] for e in entries))
                check(result["terminal"] and scores[cov["offer"]]==result["terminal_score"]==
                      (result["focal_gain"] if result["deal_reached"] else 0)-state.actions_count, "CT score")
                details = dict(score=result["terminal_score"],choice=cov["offer"],
                               deal=int(result["deal_reached"]),**cov)
        start = len(out["previews"])
        tools = old.inspect_tools(turn,tag,projection,catalogue,payload,{},out)
        logs = out["previews"][start:]
        classes = turn["audit"]["bash_summary"]["classifications"]
        for e, kind, raw in zip(logs, classes, turn["audit"]["bash_audit"], strict=True):
            e["bash_class"] = kind
            # Post hoc sensitivity only. P55's fixed marker list misses Python namespace lookups.
            e["namespace_lookup"] = int("w.__dict__" in raw["command"])
        ordinary = [e for e in logs if e["kind"]=="ordinary" and e["delivered"] and not e["auto"]]
        inspected = [e for e in ordinary if e["inspect_interface"]]
        details.update(**tools,ordinary=len(ordinary),inspections=len(inspected),queried=int(bool(inspected)),
            other_prints=sum(e["bash_class"]=="print_history_only" and not e["inspect_interface"] for e in ordinary),
            broader_inspections=sum(bool(e["inspect_interface"] or e["namespace_lookup"]) for e in ordinary),
            compare_attempts=sum(e["compare_command"] for e in logs),
            inspect_chars=sum(e["chars"] for e in inspected),used_tool=int(tools["tool_calls"]>0),
            with_table=int(tools["valid_tables"]>0),repair=int(turn["repair_attempted"]),
            fallback=int(turn["used_fallback"]),bash_errors=sum(int(bool(e["exit_code"] or e["timed_out"])) for e in logs))
        return details


def titles(t,spec,i):
    return dict(game=t.benchmark,slot=i,pair=t.pair,case=spec["case"],decision=spec["decision"],
                arm=old.NAMES[t.arm_alias],revision=t.revision,p55_inspections=spec["r12_inspections"],
                first_revision=spec["first_revision"])


def historical(game, out):
    """Validation only. No P55 sample can enter the new contrast."""
    root = base.folder(game)
    manifest = read(root/"frozen_manifest.json")
    original = base.prefixes_for(game,manifest["upstream"])
    templates = base.task_list(game,original)
    prefixes,tasks = design(game,original,templates)
    prior = old.rows(base.HERE/"trials.csv")
    for i,t in enumerate(tasks,1):
        if t.revision!=12:
            continue
        spec = read(HERE/"selection.json")[game][t.pair-1]
        slot = spec["p55_slot"]
        orig = templates[slot-1]
        row, = [r for r in prior if r["game"]==game and int(r["slot"])==slot and r["status"]=="complete"]
        trace = root.parent/row["batch"]/"transcripts"/(p._digest(orig.record_key)[:20]+".json")
        check(sha(trace)==row["trace_sha256"], "P55 trace hash")
        turn, = [v for v in read(trace)["turns"] if v["turn_idx"]==spec["decision"]]
        check(p._digest(turn["first"])==spec["opening"],"historical prompt")
        tag = titles(t,spec,i)
        d = verify_turn(t,prefixes[t.pair],turn,tag,out)
        check(d["inspections"]==spec["r12_inspections"], "historical lookup classification")
        print("P55 only",game,t.pair,d["score"],d["inspections"],d["valid_tables"])


def collect(game, seen, out):
    root = folder(game)
    m = read(root/"frozen_manifest.json")
    check(m==read(root/"preview_manifest.json") and len(list(preflight.inspect(game)))==m["paired_units"],
          "different frozen inputs")
    original = base.prefixes_for(game,m["upstream"])
    prefixes,tasks = design(game,original,base.task_list(game,original))
    check(m["tasks"] == [t.manifest_entry() for t in tasks] and m["keys"]==[t.record_key for t in tasks],
          "task order")
    reqs = journal(root,tasks,m,seen,out)
    episodes = list(p.read_jsonl(root/"episodes.jsonl"))
    by_key = {e["record_key"]:e for e in episodes if not e.get("error")}
    check(len(episodes)==len({e["record_key"] for e in episodes}) and set(by_key)<=set(reqs) and
          len(by_key)==out["ledger"][-1]["completed"], "invalid episode keys")
    for i,t in enumerate(tasks,1):
        spec = m["extra"]["selection"][t.pair-1]
        tag = titles(t,spec,i)
        key = t.record_key
        qs = reqs[key]
        ep = by_key.get(key)
        info = dict(**tag, status="partial" if qs else "unstarted", score=None, **old.cost(qs))
        out["trials"].append(info)
        if not ep:
            continue
        check(all(ep[k]==v for k,v in t.manifest_entry().items()) and ep["decisions"]==1
              and ep["trace"]=="transcripts/"+p._digest(key)[:20]+".json", "episode identity")
        trace = root/ep["trace"]
        raw = read(trace)
        turn, = raw.pop("turns")
        check(raw==ep and p._digest(turn["first"])==m["extra"]["opening_hashes"][key] and
              turn["audit"].get("api_reference_sha256")==
              m["workspace_variants"][t.arm][str(t.revision)].get("api_reference_sha256"), "prompt drift")
        calls = turn["call_records"]
        good = [q for q in qs if q["ok"]]
        check(0<len(calls)==len(good)==turn["budget"]["model_calls"]==ep["model_calls"]<=5 and
              all(q["turn_idx"]==turn["turn_idx"] and q["round_no"]==turn["round_no"] for q in qs) and
              all(c["requested_effort"] == rhs.EFFORT and
                  0 < c["requested_max_tokens"] <= m["budget"]["max_tokens_per_call"] and
                  all(c[k]==q["usage"][k] for k in old.USAGE[:3]) for c,q in zip(calls,good,strict=True)) and
              all(turn["budget"][k]==ep[k]==old.count(good)[k] for k in old.USAGE[:3]), "usage drift")
        result = verify_turn(t,prefixes[t.pair],turn,tag,out)
        valid = bool(turn["outcome"] and not turn["used_fallback"])
        score = result.get("score") if valid else None
        check(score==ep["score"] and valid==ep["valid"] and result["tool_calls"]==ep["tool_calls"],"score drift")
        info.update(result)
        head, rest = old.cost(qs[:1]), old.cost(qs[1:])
        info.update(status="complete" if score is not None else "invalid",score=score,model_calls=len(calls),
                    elapsed_s=ep["elapsed_s"],trace_sha256=sha(trace),first_input=head["input_tokens"],
                    later_input=rest["input_tokens"],first_tokens=head["tokens"],later_tokens=rest["tokens"],
                    first_usd=head["reported_usd"],later_usd=rest["reported_usd"],
                    first_cached=head["cached_input_tokens"],later_cached=rest["cached_input_tokens"])


def analyze(games):
    out = old.tables()
    seen = set()
    for game in games:
        collect(game,seen,out)
    for name in ("requests","failed","unknown_usage","unknown_price","tokens","input_tokens","output_tokens",
                 "cached_input_tokens","uncached_input_tokens","reasoning_tokens","reported_usd"):
        totals = {sum(Decimal(str(r[name])) for r in out[k]) for k in ("ledger","trials","dispatch")}
        check(len(totals)==1, "ledger mismatch "+name)
    out["paired"] = stats.paired(out["trials"])
    out["summary"] = stats.summarize(out["trials"])
    out["sensitivity"] = stats.sensitivity(out["paired"])
    # Use the P55 split on the first physical request vs all following requests.
    versions = {12:12, 13:13}
    calls = old.stats.call_costs([dict(t, arm=t["revision"]) for t in out["trials"]], out["dispatch"], versions)
    for r in calls:
        r["revision"] = r.pop("arm")
    out["phases"] = calls
    return out


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--historical", action="store_true", help="Only validate the six P55 historical fixtures")
    parser.add_argument("--game",choices=GAMES,help="Only inspect this completed batch. Does not write tables.")
    args = parser.parse_args()
    games = (args.game,) if args.game else GAMES
    if args.historical:
        out = old.tables()
        for game in games:
            historical(game,out)
        return
    out = analyze(games)
    if not args.game:
        for name,data in out.items():
            if data:
                # Missing outcomes and game-specific fields must remain blank.
                columns = dict.fromkeys(k for r in data for k in r)
                csv_report(HERE/(name+".csv"), [{**columns, **r} for r in data])
    for r in out["summary"]:
        if r["scope"] in (*GAMES,"all"):
            print(*(r[k] for k in ("scope","revision","decisions","score","inspections","requests","tokens",
                                    "reported_usd")))


if __name__ == "__main__":
    main()
