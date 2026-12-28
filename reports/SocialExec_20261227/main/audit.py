"""Reconcile action provenance, independent conditions, per-turn receipts and triggered reviews."""
from collections import Counter, defaultdict
from contextlib import closing
from decimal import Decimal
from pathlib import Path
from statistics import fmean
import argparse
import csv
import json

from socialrsi.experiments.socialexec_main import batch, budget, native
from socialrsi.experiments.socialexec_loop import gateway, ledger
from socialrsi.experiments.socialexec_main.free import FREE, MODEL as FREE_MODEL

HERE = Path(__file__).resolve().parent
ROOT, require, dump, sha = budget.ROOT, native.require, native.dump, native.sha


def export(name, data):
    keys = dict.fromkeys(k for row in data for k in row)
    with (HERE/name).open("w", encoding="utf8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=keys, lineterminator="\n")
        w.writeheader()
        w.writerows(data)


def receipts():
    for site in budget.existing():
        with closing(ledger.open_db(ROOT/site, True)) as db:
            for a in db.execute("SELECT scenario,turn,model,sig,body,answer,ni,no,reason,usd,finish FROM req WHERE state='ok'"):
                request = json.loads(a["body"])
                require(sha(a["body"]) == a["sig"] and request["model"] == native.plan.MODEL and
                        request["max_tokens"] == 32768 and request["reasoning_effort"] == "low"
                        and "temperature" not in request and a["model"] in gateway.ALIASES, "request drift")
                yield dict(key=a["scenario"], turn=a["turn"], site=site, model=a["model"], ni=a["ni"], no=a["no"],
                           reason=a["reason"], usd=Decimal(a["usd"]), finish=a["finish"],
                           prompt=sha(dump(request["messages"])), reply=sha(a["answer"]))
    for path in sorted((FREE/"cache").rglob("*.json")):
        r = json.loads(path.read_bytes())
        require(r["model"] == FREE_MODEL, "Sybil model changed")
        yield dict(key=r["key"], turn=r["turn"], site="sybil", model=r["model"], ni=r["ni"], no=r["no"],
                   reason=r["reason"], usd=None, finish=r["finish"], prompt=None, reply=sha(r["answer"]))


def cost(group):
    return dict(requests=len(group), input_tokens=sum(a["ni"] for a in group),
                output_tokens=sum(a["no"] for a in group), reasoning_in_output=sum(a["reason"] for a in group),
                paid_quote_usd=str(sum(a["usd"] for a in group if a["usd"] is not None)) if
                any(a["usd"] is not None for a in group) else None,
                truncated=sum(a["finish"] == "length" for a in group))


def collect():
    calls, groups = {}, defaultdict(list)
    for row in receipts():
        key = row["key"], row["turn"]
        require(key not in calls, "duplicate complete request " + str(key))
        calls[key] = row
        arm, game = row["key"].split("/")[:2]
        if arm not in ("author", "repair", "commitment","judgment","pregame"):
            game = CASES[game]["benchmark"]
        groups[row["site"], arm, game].append(row)
    stages = [dict(site=site, arm=arm, benchmark=game, **cost(group))
              for (site, arm, game), group in sorted(groups.items())]
    return calls, stages


def screening():
    from socialrsi.experiments.socialexec_main import author
    ids = set((c["benchmark"], c["env_seed"]) for c in CASES.values())
    dev = native.screen()
    require(not ids.intersection((c["benchmark"], c["env_seed"]) for c in dev.values()), "selection leakage")
    out = []
    for game in native.TASKS:
        result = json.loads((HERE/"screen"/(game+".json")).read_bytes())
        for tag in author.LABELS:
            reports = [ROOT/f/game/tag/"audit.json" for f in ("rechecked", "repaired", "checked")]
            audit = json.loads(next(p for p in reports if p.is_file()).read_bytes())
            attempts = audit.get("attempts", [])
            last = attempts[-1] if attempts else {}
            scores = result["scores"].get(tag, {})
            if audit["valid"]:
                require(len(scores) == 12 and result["hashes"][tag] == audit["digest"], "screen mismatch")
                for k, v in scores.items():
                    log = json.loads((ROOT/"screen"/game/tag/(k+".json")).read_bytes())
                    require(v == log["score"] and log["pair"] == dev[k]["pair_key"]
                            and log["initial"] == audit["digest"], "screen file mismatch")
            out.append(dict(game=game, candidate=tag, passed=audit["valid"], fixes=max(0,len(attempts)-1),
                       check_frames=last.get("n"), fallback=last.get("fallback"), order_changes=last.get("different"),
                       forecast=last.get("forecast"), games=len(scores), score=result["means"].get(tag),
                       selected=tag == result["winner"], digest=audit.get("digest")))
    return out


def stats(key, arm, entry, calls):
    case = CASES[key]
    rec = entry["record"]
    require((rec["pair"], rec["opening"]) == (case["pair_key"], case["opening_sha256"]), "pair mismatch")
    if arm != "text":
        require(rec["initial"] == sha(dump(batch.selected(case["benchmark"]))), "initial version")
    online = arm not in ("text", "program")
    used, turns = [], rec["turns"]
    counter = Counter()
    errors = defaultdict(list)
    streak = count = manual_streak = 0
    for t, step in enumerate(turns, 1):
        require(step["turn"] == t, "gap")
        native.check_submission(case["benchmark"],case["evaluated_seat"],step["move"],step["feedback"])
        require(native.decision.new_feedback(case["benchmark"],step["feedback"])==step["actual"],
                "unexpected forecast target")
        n = step.get("requests", 0)
        require(0 <= n <= 5, "turn budget")
        for i in range(n):
            data = calls[f"{arm}/{key}/r{i}", t]
            used.append(data)
            if online:
                attempt = step["attempts"][i]
                require(data["reply"] == attempt["reply"] and data["prompt"] in (None, attempt["prompt"]),
                        "inexact cache")
                counter["tools"] += bool(attempt.get("tool"))
                counter["invalid_json_or_move"] += bool(attempt.get("invalid"))
                counter["recovered_envelope"] += bool(attempt.get("recovered_envelope"))
                counter["edits"] += bool(attempt.get("changed"))
                counter["comparisons"] += attempt.get("tool") == "Compare"
        if arm == "text":
            counter["recovered_envelope"] += bool(step.get("recovered_envelope"))
            require(n >= 1, "missing text call")
            continue
        counter["fallback"] += bool(step["proposal"].get("fallback"))
        y = step["actual"]
        if y is None:
            if case["benchmark"]=="ct" and step["feedback"][0]["action"]!="propose":
                counter["not_applicable"] += 1
            else:
                counter["no_response"] += 1
        p = step["program_p"] if online else step["proposal"]["p"]
        if y is not None:
            counter["observable"] += 1
            if p is not None:
                errors["program"].append((p-y)**2)
            if step.get("prediction"):
                errors["model"].append((step["prediction"]["probability"]-y)**2)
                if p is not None:
                    errors["common_model"].append(errors["model"][-1])
                    errors["common_program"].append(errors["program"][-1])
        if not online:
            continue
        why = step["reasons"]
        require(n == len(step["attempts"]) and (n > 0 or not why) and (not step["due"] or "plan" in why), "missing review")
        require(why or (t > 1 and turns[t-2]["auto"] and step["proposal"]["status"] == "ready"),
                "no authority")
        if why:
            count = streak = 0
        if "manual" in why:
            manual_streak += 1
            counter["manual_runs"] += manual_streak == 1
            counter["longest_manual_run"] = max(counter["longest_manual_run"], manual_streak)
        else:
            manual_streak = 0
        counter["chose_and_delegated"] += (bool(why) and not step["program"] and step["auto"])
        if step["conflict"]:
            require(n and step["attempts"][-1]["kind"] == "guard", "missing conflict check")
        if step["move"] != step["draft"]:
            require(step["conflict"] and not step["program"], "unreviewed change")
            count = streak = 0
        if step["program"]:
            require(step["move"] == step["proposal"]["move"], "executed other move")
            count += 1
        miss = step["program"] and p not in (None, .5) and y is not None and ((p > .5) != bool(y))
        streak = streak+1 if miss else 0
        require((count, streak) == (step["count"], step["consecutive"]), "window mismatch")
        counter.update(dict(automatic_without_request=not n, program_actions=step["program"],
                     decisions_with_request=bool(n), handoffs=bool(why) and "start" not in why and "manual" not in why,
                     manual="manual" in why, periodic="periodic" in why, forecast_trigger="forecast" in why,
                     plan_review="plan" in why, plan_only=why == ["plan"],
                     interrupted_for_plan="plan" in why and "manual" not in why,
                     trigger_true=any(r.get("trigger") is True for r in step.get("plan_checks", [])),
                     invalid_program="invalid" in why, policy_review="review" in why,
                     plans=bool(step["plan"]), retired=len(step["plan_results"]),
                     conflicts=bool(step["conflict"]), changed_on_review=step["move"] != step["draft"],
                     shadow_turns=step["shadow"], no_advice=step["proposal"]["move"] is None,
                     advice_disabled=step["proposal"]["status"] == "disabled",
                     overrides=step["proposal"]["move"] is not None and step["move"] != step["proposal"]["move"]))
    stats = dict(key=key, arm=arm, benchmark=case["benchmark"], turns=len(turns), score=rec["score"],
                 routes="+".join(sorted(set(x["site"] for x in used))) or "none", **cost(used), **counter)
    for source in ("model", "program", "common_program", "common_model"):
        stats[source+"_scored"] = len(errors[source])
        stats[source+"_brier"] = fmean(errors[source]) if errors[source] else None
    return stats


CASES = batch.conditions()


def commitments(arm, key, turns):
    """One row per registered plan. An action match is not evidence of goal attainment."""
    records = {}
    for t in turns:
        for pid in t["due"]:
            rec = records[pid]
            rec["reviews"] += 1
            rec["interrupted"] += "manual" not in t["reasons"]
            rec["plan_only"] += t["reasons"] == ["plan"]
        for check in t.get("plan_checks", ()):
            rec = records[check["id"]]
            rec["checks"] += 1
            rec["triggered"] += check["trigger"] is True
            rec["cancel_signal"] += check["cancel"] is True
            rec["target_lost"] += bool(check["lost"])
            rec["matched_action"] += bool(check["matched"])
        for end in t["plan_results"]:
            rec = records[end["id"]]
            require(rec["status"] == "open", "plan retired twice")
            rec.update(status=end["status"], retired=t["turn"], action_at_retirement=end["matched"])
        for result in t.get("plan_outcomes", ()):
            rec = records[result["id"]]
            rec.update(observed_at=t["turn"], goal_reached=result["goal_reached"])
        if t["plan"]:
            p = t["plan"]
            records[t["turn"]] = dict(arm=arm, key=key, benchmark=CASES[key]["benchmark"],
                turn=t["turn"], authorized=t["auto"], future_turns=len(turns)-t["turn"],
                deadline=p["deadline"], review_in=p.get("review_in"), field_trigger=isinstance(p["trigger"],dict),
                field_cancel=isinstance(p["cancel"],dict), goal_test=bool(p.get("goal_test")), checks=0, triggered=0,
                cancel_signal=0, target_lost=0, matched_action=0, reviews=0, interrupted=0, plan_only=0,
                status="open", retired=None, action_at_retirement=None, observed_at=None, goal_reached=None)
    for rec in records.values():
        if arm == "main":
            for col in ("checks","triggered","cancel_signal","target_lost","matched_action"):
                rec[col] = None
        if rec["status"] == "open":
            rec["status"] = "terminal"
    return list(records.values())


def detail(arms):
    # Snapshot published results before receipts so a new episode cannot race the reader.
    files = [(arm, f) for arm in arms for f in sorted((ROOT/"episodes"/arm).glob("*.json"))]
    calls, stages = collect()
    data = [stats(f.stem, arm, json.loads(f.read_bytes()), calls) for arm, f in files]
    return data, stages


def check_closed_panel(data, stages):
    """Do not silently leave out an opening, duplicated response or an abandoned prefix."""
    expected = set(CASES)
    primary = {a:{r["key"] for r in data if r["arm"]==a} for a in ("program","full","text")}
    require(all(keys == expected for keys in primary.values()), "primary panel incomplete")
    paired = set(batch.choose("paired","all"))
    def opening(arm):
        return [r for r in data if r["arm"]==arm and r["key"] in paired and r["benchmark"]=="hanabi"]
    def manual_share(group):
        return sum(r["manual"] for r in group)/sum(r["turns"] for r in group)
    base,scope = opening("full"),opening("scope")
    require(len(base)==len(scope)==24,"decision panel incomplete")
    expanded = set(batch.choose("extra","all"))
    include = (manual_share(scope)<manual_share(base) or
               sum(r["requests"] for r in scope)<sum(r["requests"] for r in base))
    plans = any(r.get("plan_review") for r in opening("intent"))
    panels = dict(main=paired, intent=paired | (expanded if plans else set()),
                  scope=paired | set(batch.choose("boards","all")) | (expanded if include else set()))
    if any(r["arm"]=="recheck" for r in data+stages):
        from .provider import cases
        panels["recheck"] = set(cases())
    for arm,expected_keys in panels.items():
        require({r["key"] for r in data if r["arm"]==arm}==expected_keys, "incomplete "+arm)
    for arm in {r["arm"] for r in data}:
        for field in ("requests","input_tokens","output_tokens","reasoning_in_output"):
            require(sum(r[field] for r in data if r["arm"]==arm) ==
                    sum(r[field] for r in stages if r["arm"]==arm), "unassigned "+arm+" "+field)
    control = list((ROOT/"commitment/decisions").glob("*.json"))
    contrasts = list((ROOT/"commitment/contrasts").glob("*.json"))
    require(len(control)==114 and len(contrasts)==96 and
            sum(len(json.loads(p.read_bytes())["attempts"]) for p in control+contrasts)==
            sum(r["requests"] for r in stages if r["arm"]=="commitment"), "incomplete plan diagnostics")
    revisions = list((ROOT/"revision").glob("*.json"))
    require(len(revisions)==49 and
            sum(len(json.loads(p.read_bytes())["attempts"]) for p in revisions)==
            sum(r["requests"] for r in stages if r["arm"]=="revision"), "incomplete revision diagnostics")
    if sum(json.loads(p.read_bytes())["adopted"] for p in revisions)<6:
        previews = list((ROOT/"preview").glob("*.json"))
        require({p.stem for p in previews}=={p.stem for p in revisions} and
                sum(len(json.loads(p.read_bytes())["attempts"]) for p in previews)==
                sum(r["requests"] for r in stages if r["arm"]=="preview"), "incomplete preview diagnostics")
    judgment = [json.loads(p.read_bytes()) for p in (ROOT/"judgment/answers").glob("*.json")]
    check_calls = sum(r["requests"] for r in stages if r["arm"]=="judgment")
    if judgment or check_calls:
        require(len(judgment)==64 and sum(len(r["data"]) for r in judgment)==1536 and
                sum(len({a["step"] for a in r["calls"]}) for r in judgment)==1216 and
                sum(len(r["calls"]) for r in judgment)==check_calls,"incomplete judgment diagnostics")
        sources = Counter(a.get("source",r["provider"]) for r in judgment for a in r["calls"])
        require(sources=={r["site"]:r["requests"] for r in stages if r["arm"]=="judgment"},
                "judgment provider mismatch")
    guard = list((ROOT/"guard_fork").glob("*/*.json"))
    pregame = list((ROOT/"pregame/candidates").glob("*/*.json"))
    if pregame or any(r["arm"]=="pregame" for r in stages):
        require(len(pregame)==9 and sum(len(json.loads(p.read_bytes())["calls"]) for p in pregame)==
                sum(r["requests"] for r in stages if r["arm"]=="pregame"),"incomplete pregame revisions")
    exposed = {r["key"] for r in data if r["arm"]=="full" and r.get("conflicts")}
    require({(p.parent.name,p.stem) for p in guard}=={(m,k) for m in ("check","omit") for k in exposed}
            and sum(len(json.loads(p.read_bytes())["issued"]) for p in guard)==
            sum(r["requests"] for r in stages if r["arm"]=="guard"), "incomplete guard continuations")
    print("validated complete panels, actions, request assignments and tokens")


def billing(stages, journals):
    """Keep the campaign's receipts separate from the entire account's balance change."""
    for site,j in journals.items():
        rows = [r for r in stages if r["site"] == site]
        charge = sum((Decimal(r["paid_quote_usd"]) for r in rows), Decimal(0))
        requests = sum(r["requests"] for r in rows)
        cap = budget.ROUTES[site][-1]
        drop = Decimal(j["drop"]) if j["drop"] is not None else None
        residual = drop-Decimal(j["estimated"]) if drop is not None else None
        yield dict(site=site, cap=cap, basis="protected_receipts" if site in budget.FOLLOWUPS else "account_and_receipts",
                   requests=requests, receipts=str(charge), account_drop=j["drop"],
                   expected_debit=j["estimated"], difference=residual,
                   receipts_assigned=(charge==Decimal(j["usd"]) and requests==j["states"].get("ok",0)),
                   within_cap=(drop is not None and max(0 if site in budget.FOLLOWUPS else drop,charge,Decimal(j["estimated"]),
                               Decimal(str(j["peak_guard"])),Decimal(str(j["protected"])))<=Decimal(str(cap))),
                   balance_matches=residual is not None and abs(residual)<=Decimal("0.000001"))


def model_intervals(points):
    """Only compare deltas. Do not export any lifetime counters or absolute balances."""
    for start,end in zip(points,points[1:]):
        def change(k):
            return Decimal(str(end[k]))-Decimal(str(start[k]))
        yield dict(start=start["label"], end=end["label"], elapsed_s=change("t"),
                   requests=change("n"), provider_requests=change("requests"),
                   input_tokens=change("ni"), provider_input=change("input"),
                   output_tokens=change("no"), provider_output=change("output"),
                   receipts_usd=change("usd"), provider_model_usd=change("amount"),
                   account_drop=change("drop"),
                   model_matches=(change("n")==change("requests") and change("ni")==change("input")
                                  and change("no")==change("output")
                                  and abs(change("usd")-change("amount"))<=Decimal("0.000001")))


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--arms", nargs="+", default=["full","main","intent","scope","text","program","recheck"])
    p.add_argument("--export", action="store_true")
    p.add_argument("--panels", action="store_true", help="Check panel coverage and request totals, report wallet discrepancies")
    p.add_argument("--final", action="store_true", help="Require complete panels and settled billing")
    args = p.parse_args()
    data, stages = detail(args.arms)
    journals = budget.report()
    costs = list(billing(stages,journals))
    if args.final or args.panels:
        check_closed_panel(data, stages)
        if "judge" in journals:
            require(Decimal(str(journals["pair"]["protected"])) +
                    Decimal(str(journals["judge"]["peak_guard"])) <= budget.ROUTES["pair"][-1],
                    "combined follow-up allocation exceeded")
        for row in costs:
            states = journals[row["site"]]["states"]
            require(not set(states)-{"ok","limit","denied","unresolved_held"}, "live or ambiguous debit")
            require(row["receipts_assigned"] and row["within_cap"], "receipt or budget mismatch")
            print(row["site"],"account minus estimated debit",row["difference"],"balance_matches",row["balance_matches"])
        if args.final:
            require(all(row["balance_matches"] for row in costs),"balance mismatch")
            print("validated paid receipts against account balances")
    for arm in args.arms:
        for g in native.TASKS:
            group = [x for x in data if x["arm"] == arm and x["benchmark"] == g]
            print(arm, g, len(group), {k:sum(r.get(k,0) for r in group) for k in
                  ("turns","requests","automatic_without_request","conflicts","changed_on_review","plans","edits")})
    if args.export:
        export("initial.csv", screening())
        export("activity.csv", data)
        export("costs.csv", stages)
        plans = []
        for row in data:
            if row.get("plans"):
                f = ROOT/"episodes"/row["arm"]/(row["key"]+".json")
                plans.extend(commitments(row["arm"], row["key"], json.loads(f.read_bytes())["record"]["turns"]))
        require(len(plans) == sum(row.get("plans", 0) for row in data), "plan count mismatch")
        export("plans.csv", plans)
        from .metrics import write
        write(data, stages)
        export("billing.csv", costs)
        observations = ROOT/"second/model_count_checks.jsonl"
        if observations.exists():
            intervals = list(model_intervals([json.loads(s) for s in observations.read_text().splitlines()]))
            if intervals:
                export("model_intervals.csv", intervals)
        (HERE/"accounting.json").write_text(dump(journals)+"\n", encoding="utf8")


if __name__ == "__main__":
    main()
