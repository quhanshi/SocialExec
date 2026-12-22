"""Describe recorded estimates separately from actions. No gateway or saved program execution."""
from math import isclose
from statistics import mean

from reports.SocialExec_20261220.p60.verify import HERE, STUDY, check, p, read, write
from socialrsi.workspace.feedback import TARGETS


def responded(game, seat, seq, at):
    own = seq[at]
    if game == "rhs":
        return own["hider_action" if seat == "seeker" else "seeker_action"]
    if at + 1 >= len(seq) or seq[at+1]["kind"].endswith("_terminal"):
        return None
    next_event = seq[at + 1]
    check(next_event["player"] != seat, "Invalid response")
    return next_event["outcome"] if game == "ct" else next_event["move"]["action_type"]


def estimate(r, t, events):
    game, seat = r["benchmark"], r["evaluated_seat"]
    a = t["audit"]
    selection = a.get("action_comparison")
    if not selection:
        return {}
    entry, = [e for e in a["bash_audit"] if e["call"] == selection["call"] and e.get("comparison")]
    table = entry["comparison"]
    check(table["version"] == selection["version"] and entry["result_delivered"], "Undelivered comparison")
    result = dict(version=table["version"], automatic=bool(entry.get("scheduled_check")),
                  selected=selection["selected"], candidates=len(table["rows"]))
    means = [x["expected"] for x in table["rows"]]
    high = max(means)
    leaders = [i for i,x in enumerate(means) if isclose(x, high, abs_tol=1e-9)]
    chosen = selection["selected"]
    result.update(tie=len(leaders)>1, picked_top=chosen in leaders)
    if chosen is None:
        return result
    check(entry.get("comparison_committed") == chosen and
          table["rows"][chosen]["action"] == a["submitted_action"]["payload"], "Wrong committed row")
    idx = table["cursor"]
    check(idx < len(events) and (game == "rhs" or events[idx]["player"] == seat), "Unexpected cursor")
    target = responded(game, seat, events, idx)
    if target is None or table["rows"][chosen]["terminal"]:
        return result
    dist = {k: v for k, v, _ in table["rows"][chosen]["responses"]}
    labels = TARGETS[game][1]
    loss = sum((dist.get(k, 0) - int(k == target))**2 for k in ((1,) if game == "rhs" else labels))
    result.update(observed=target, p_actual=dist.get(target,0), brier=loss)
    if game == "rhs":
        evt = events[idx]
        check(evt["round"] == t["turn_idx"] and evt[seat+"_action"] == a["submitted_action"]["payload"]["action"],
              "RHS registration drift")
        result.update(p_one=dist.get(1,0), actual_hit=evt["eval_payoff"] == 1)
        if len(leaders) == 1:
            leader = table["rows"][leaders[0]]["action"]["action"]
            result.update(lead=leader, top_hit=(leader == target) == (seat == "seeker"))
            draft = a.get("decision_review", {}).get("draft")
            if draft is not None:
                result["draft_hit"] = (draft["action"] == target) == (seat == "seeker")
    return result


def program_rows(r, trace, stage):
    versions = {}
    for turn in trace["turns"]:
        a = turn["audit"]
        c = estimate(r,turn,trace["events"])
        feedback = a.get("adaptation", {})
        edits, writes, deletions = set(), set(), set()
        for e in a.get("bash_audit", []):
            for path in e.get("deleted", []):
                versions.pop(path,None)
                deletions.add(path)
            for path, digest in e.get("changed", {}).items():
                if path.endswith((".py",".sh")):
                    if path in versions and versions[path] != digest:
                        edits.add(path)
                    versions[path] = digest
                    writes.add(path)
        alarmed = {path for kind,path in (("comparison","compare.py"),("rule","auto.py"))
                   if feedback.get(kind,{}).get("review_due")}
        check(bool(alarmed) == bool(feedback.get("review_due")), "Unknown feedback")
        yield dict(stage=stage, game=r["benchmark"], item=r["item_id"], other=r["other_roles"],
                   seat=r["evaluated_seat"], decision=turn["turn_idx"], review_changed=a["decision_review"]["changed"],
                   alarm=bool(alarmed), alarm_script_changed=bool(alarmed & (edits | deletions)),
                   scripts_written=" ".join(sorted(writes)), edits=" ".join(sorted(edits)),
                   script_removed=any(x.endswith((".py",".sh")) for x in deletions),
                   scheduled=sum(bool(e.get("scheduled_check")) for e in a.get("bash_audit", [])),
                   **{k:c.get(k) for k in ("version","automatic","candidates","selected","tie","picked_top",
                                       "observed","p_actual","brier","p_one","lead","top_hit","draft_hit","actual_hit")})


def paired_programs(stages):
    for stage in stages:
        root = STUDY / f"stage{stage}"
        for r in sorted(p.read_jsonl(root / "episodes.jsonl"), key=lambda x:x["record_key"]):
            if r["arm_alias"] == "SocialExec":
                yield list(program_rows(r,read(root/r["trace"]),stage))


def summarize_programs(episodes):
    for game in ("ct","hanabi","rhs"):
        for steps in episodes:
            if not steps or steps[0]["game"] != game:
                continue
            tables = [t for t in steps if t["version"]]
            diff = [t for t in tables if t["top_hit"] is not None]
            probs = [t["p_one"] for t in tables if t["p_one"] is not None]
            losses = [t["brier"] for t in tables if t["brier"] is not None]
            yield dict(**{k:steps[0][k] for k in ("stage","game","item","seat","other")}, decisions=len(steps),
                       tables=len(tables), versions=len({t["version"] for t in tables}),
                       confirmed_choices=sum(t["selected"] is not None for t in tables),
                       picked_top=sum(t["picked_top"] for t in tables),
                       scheduled=sum(s["scheduled"] for s in steps), automatic_tables=sum(t["automatic"] for t in tables),
                       updates=sum(bool(t["edits"]) for t in steps),
                       alerts=sum(t["alarm"] for t in steps), immediate_updates=sum(t["alarm_script_changed"] for t in steps),
                       distinct_p1=len(set(probs)) if probs else None, scored=len(losses),
                       brier=mean(losses) if losses else None, unique_rhs_top=len(diff) if game=="rhs" else None,
                       rhs_top_hits=sum(t["top_hit"] for t in diff) if diff else None,
                       rhs_draft_hits=sum(t["draft_hit"] for t in diff) if diff and
                                      all(t["draft_hit"] is not None for t in diff) else None,
                       rhs_actual_hits=sum(t["actual_hit"] for t in diff) if diff else None,
                       rhs_corrected=sum(not t["top_hit"] and t["actual_hit"] for t in diff) if diff else None,
                       rhs_lost=sum(t["top_hit"] and not t["actual_hit"] for t in diff) if diff else None)


def report(stages):
    folder = HERE if len(stages)==2 else HERE/f"stage{stages[0]}"
    programs = list(paired_programs(stages))
    detail = [x for steps in programs for x in steps]
    summary = list(summarize_programs(programs))
    check(len(summary) == sum(12 if i==1 else 36 for i in stages), "Incomplete program coverage")
    write(folder/"programs.csv", summary)
    write(folder/"evidence.csv", detail)
    print("Workspaces", len(summary), "decisions", len(detail), "tables", sum(x["tables"] for x in summary),
          "alerts", sum(x["alerts"] for x in summary))


if __name__ == "__main__":
    report([1,2])
