"""Read-only native score verification and accounting for separately budgeted P47 arms."""
from collections import defaultdict
import json
from statistics import mean

from reports.SocialExec_20261220.audit import csv_report
from reports.SocialExec_20261220.p41.verify import sources
from reports.SocialExec_20261220.p46.audit import count, replay, USAGE
from socialrsi.experiments import social_tom_checkpoint as ck
from .select import HERE, check, read, rows, sha256_file, frozen, A, V
from .run import LIMITS, native, folder, p


def verify_prefix(root, task, opening):
    """Recover only public actions completed before the cap. Never deserialize executable state."""
    checkpoint = ck.EpisodeCheckpoint(root,task)
    if not checkpoint.path.exists():
        return [], [], None
    payload = read(checkpoint.path)
    data = payload["data"]
    check(payload["digest"] == ck._digest(data) and data["identity"] == checkpoint._identity(), "prefix digest")
    checkpoint._verify_requests(data)
    adapter,state = native.initialize(task)
    seat = task.evaluated_seat
    for i,(t,action) in enumerate(zip(data["turns"],data["actions"],strict=True),1):
        v = native.cross.safe_view(adapter,state,seat,i)
        check(t["turn_idx"] == i and t["round_no"] == v.view.round_no and
              t["visible_evidence_summary"] == json.dumps(v.view.extra_visible,ensure_ascii=False)[:600],
              "prefix seat view")
        if i == 1:
            check(opening["user"] == adapter.render_turn_prompt(state,seat)[1][0]["content"], "prefix prompt")
        check(action["payload"] == t["audit"]["submitted_action"]["payload"] and action["seat"] == seat
              and not t["used_fallback"] and not t["audit"].get("program_submitted"), "changed prefix")
        move, err, _ = adapter.parse_action(state,seat,json.dumps(action["payload"]))
        check(move and move.payload == action["payload"], err or "invalid prefix")
        step = p.branch(adapter,state,move)
        check(not step["terminal"] and adapter.current_actor(state)==seat, "terminal cannot be partial")
    check(ck._digest(state.events) == data["events_hash"], "prefix opponent response")
    return state.events, data["turns"], sha256_file(checkpoint.path)


def verify(row, task, ids, *, snapshot=False):
    root = folder(row,task)
    status = read(root/"progress.json")
    check(status["state"] in ("completed","incomplete","paused") and not status["active"], "not final")
    m = read(root/"frozen_manifest.json")
    check(m == read(root/"preview_manifest.json") and not m["transport_streaming"], "manifest drift")
    meta = m["extra"]
    check(m["keys"] == [task.record_key] and m["tasks"] == [task.manifest_entry()] and
          meta["p47_slot"] == int(row["slot"]) and meta["sample"] == int(row["sample"]) and
          meta["first_arm"] == row["first_arm"] and meta["selection_sha256"] == sha256_file(HERE/"selection.json")
          and meta["reference_sha256"] == sha256_file(native.REFERENCE) and meta["per_episode_limits"] == LIMITS
          and m["budget"] == read(native.REFERENCE)["budget"], "wrong condition, version or budget")
    check(status["total"] == 1 and status["token_budget"] == LIMITS["max_tokens"] and
          float(status["balance"]["limit"]) == float(LIMITS["max_balance_drop"]), "shared or different budget")
    check((task.arm_alias == A and not m["shell_workspaces"]) or
          (task.arm_alias == V and m["shell_workspaces"][task.arm]["revision"] == 8), "arm capabilities")
    opening = read(root/"opening.json")
    check(meta["opening_hashes"] == {task.record_key:p._digest(opening)}, "opening drift")
    reqs = list(p.read_jsonl(root/"requests.jsonl"))
    for q in reqs:
        check(q["record_key"] == task.record_key and q["model"] == m["model"], "unexpected request")
        if q.get("request_id"):
            check(q["request_id"] not in ids, "duplicate request")
            ids.add(q["request_id"])
        else:
            check(not q["ok"], "success missing request identifier")
    usage = count(reqs)
    check(all(usage[k] == status["usage"][k] for k in (*USAGE,"uncached_input_tokens","requests","unknown_usage"))
          and usage["failed"] == status["usage"]["failed_requests"], "accounting mismatch")
    check(usage["requests"] <= LIMITS["max_requests"] and count(reqs[:-1])["tokens"] < LIMITS["max_tokens"],
          "admitted past cap")
    entries = list(p.read_jsonl(root/"episodes.jsonl"))
    check(len(entries)<=1 and all(e["record_key"] == task.record_key for e in entries), "mixed ledgers")
    attempted = dict(slot=int(row["slot"]), item=task.item_id, group=row["group"], sample=int(row["sample"]),
                     seat=task.evaluated_seat, other=task.other_roles, arm=task.arm_alias, first_arm=row["first_arm"],
                     **usage)
    if entries and "error" not in entries[0]:
        check(status["completed"]==1, "missing completion")
        rec = entries[0]
        details = replay(task, root, rec, m, reqs, opening)
        trace = read(root/rec["trace"])
        events, turns = trace["events"], trace["turns"]
    else:
        check(status["completed"]==0, "inconsistent completion")
        events, turns, digest = verify_prefix(root, task, opening)
        failures = list(p.read_jsonl(root/"attempt_errors.jsonl"))
        details = dict(status="error" if entries else "partial" if reqs else "unstarted", score=None,
                       termination=failures[-1]["error_type"] if failures else status["stop_reason"] or status["state"],
                       deal=None, actions=None, decisions=None, tools=None, auto=None, comparison_tables=None,
                       matched=None, repairs=None, elapsed_s=None, trace_sha256=digest)
    ledger = dict(slot=attempted["slot"], arm=task.arm_alias, folder=root.name, start=status["started_at"],
                  elapsed_s=status["elapsed_s"], state=status["state"], stop=status["stop_reason"],
                  **usage, unpriced=status["usage"]["unpriced_requests"], source_count=sources(root,m,snapshot=snapshot))
    for name in ("frozen_manifest.json","requests.jsonl","episodes.jsonl"):
        ledger[name.split(".")[0]+"_sha256"] = sha256_file(root/name) if (root/name).exists() else None
    attempted.update(**details, verified_decisions=len(turns))
    return attempted,ledger,events,turns,opening


def enrich(record, events, limits, branches):
    bound = limits[record["item"]]
    upper = int(bound["max_score"])
    score = record["score"]
    check(score is None or int(bound["floor_bound"]) <= score <= upper, "score outside possible range")
    first = events[0] if events and events[0]["kind"]=="ct_action" else None
    part = None
    if first:
        offer = json.dumps(first["offer_for_actor"], separators=(",",":"))
        part = branches[record["item"],offer]
        answer = events[1]["outcome"] if events[1]["kind"] == "ct_action" else "none"
        check(first["player"] == "P0" and part["response"] == answer and part["exact"] == "1", "opening replay")
    remaining = int(part["upper"]) if part else upper
    check(score is None or score <= remaining, "attained beyond remaining bound")
    record.update(max_score=upper, first_offer=part["offer"] if part else None,
                  response=part["response"] if part else None, after_opening_max=remaining if part else None,
                  opening_loss=upper-remaining if part else None, later_loss=remaining-score if score is not None else None,
                  score_min=score if score is not None else int(bound["floor_bound"]),
                  score_max=score if score is not None else remaining)


def compare(data, schedule):
    result = []
    for row in schedule:
        slot = int(row["slot"])
        same = [o for o in data if o["slot"]==slot]
        check(len(same)==2 and same[0]["arm"]==row["first_arm"] and all(
            o[k] == row[k] for k in ("item","seat","other","group") for o in same), "unequal pair")
        arms = {o["arm"]:o for o in same}
        a, v = arms[A], arms[V]
        complete = a["status"] == v["status"] == "complete"
        values = dict(slot=slot, item=row["item"], group=row["group"], seat=row["seat"], other=row["other"],
                      sample=int(row["sample"]), first_arm=row["first_arm"], historical=float(row["mean"]),
                      base=a["score"], v45=v["score"], complete=int(complete),
                      delta=v["score"]-a["score"] if complete else None,
                      delta_min=v["score_min"]-a["score_max"], delta_max=v["score_max"]-a["score_min"],
                      base_status=a["status"], v45_status=v["status"], base_requests=a["requests"],
                      v45_requests=v["requests"],base_tokens_reported=a["tokens"],v45_tokens_reported=v["tokens"],
                      unknown=a["unknown_usage"]+v["unknown_usage"])
        for k in ("opening_loss","later_loss"):
            values[k+"_saved"] = a[k]-v[k] if complete else None
        check(not complete or values["delta_min"]==values["delta"]==values["delta_max"]==
              values["opening_loss_saved"]+values["later_loss_saved"], "score split")
        result.append(values)
    return result


def aggregate(data, pairs):
    complete = {r["slot"] for r in pairs if r["complete"]}
    results = []
    for item in [*dict.fromkeys(r["item"] for r in pairs), "all"]:
        subset = [r for r in pairs if item=="all" or r["item"]==item]
        deltas = [r["delta"] for r in subset if r["complete"]]
        for arm in (A,V):
            obs = [e for e in data if e["arm"]==arm and (item=="all" or e["item"]==item)]
            paired = [e for e in obs if e["slot"] in complete]
            scores = [e["score"] for e in obs if e["status"]=="complete"]
            check(len(deltas)==len(paired), "aggregating unmatched")
            row = dict(item=item,arm=arm,planned=len(obs),finished=len(scores),pairs=len(paired),
                       pair_mean=mean(e["score"] for e in paired) if paired else None,
                       paired_delta=mean(deltas) if deltas else None,
                       min_full_delta=mean(r["delta_min"] for r in subset),max_full_delta=mean(r["delta_max"] for r in subset),
                       observed_span=max(scores)-min(scores) if len(scores)>1 and item!="all" else None)
            for k in ("deal","requests","tools","auto","comparison_tables","matched","repairs",
                      *USAGE,"uncached_input_tokens","tokens","elapsed_s"):
                row["pair_"+k] = sum(e[k] for e in paired)
            for k in ("requests","failed","unknown_usage","tokens"):
                row["attempted_"+k] = sum(e[k] for e in obs)
            results.append(row)
    return results


def collect(*, snapshot=False):
    schedule = frozen()
    bounds = {r["item"]:r for r in rows(HERE/"limits.csv")}
    branches = {(r["item"],r["offer"]):r for r in rows(HERE/"branches.csv")}
    records, ledgers, ids, openings = [], [], set(), {}
    for row in schedule:
        prompt = []
        for task in native.planned(row):
            record,ledger,events,turns,opening = verify(row,task,ids,snapshot=snapshot)
            check(openings.setdefault(task.record_key,opening) == opening, "changed repeat prompt")
            prompt.append(opening["user"])
            enrich(record,events,bounds,branches)
            records.append(record)
            ledgers.append(ledger)
        check(prompt[0] == prompt[1], "unequal arm prompts")
    check(len({r["folder"] for r in ledgers}) == 8 and all(
          x["start"]<y["start"] for x,y in zip(ledgers,ledgers[1:])), "order or separate ledgers")
    pairs = compare(records,schedule)
    summary = aggregate(records,pairs)
    return dict(episodes=records, ledgers=ledgers, pairs=pairs, summary=summary)


def main():
    result = collect(snapshot=True)
    for name,records in result.items():
        csv_report(HERE/(name+".csv"),records)
    for r in result["pairs"]:
        print(r["item"],r["sample"],r["base"],r["v45"],r["delta"],r["base_tokens_reported"],r["v45_tokens_reported"])
    print(sum(r["complete"] for r in result["pairs"]), "complete pairs")
    print(sum(r["requests"] for r in result["ledgers"]),"requests",sum(r["tokens"] for r in result["ledgers"]),"reported tokens")


if __name__ == "__main__":
    main()
