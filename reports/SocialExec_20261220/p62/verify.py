"""Read-only native event replay, evidence reconstruction and request reconciliation for P62."""
from __future__ import annotations

import argparse
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
import json
from math import fsum, isclose, isfinite
from types import SimpleNamespace

from reports.SocialExec_20261220.p60.verify import effects, game_statistics
from reports.SocialExec_20261220.p61 import diagnose as diag
from reports.SocialExec_20261220.p61 import verify as audit
from socialrsi.agents.social_tom.deliberation.consequences import evidence_with_horizon
from socialrsi.experiments.social_review import native_action
from socialrsi.workspace import ct_offers
from .run import (ARMS, BATCHES, BY_METHOD, HERE, MODEL, POLICY_DIGEST, ROOT, STUDY, check,
                  for_arm, p, policy_digest, read, reference, schedule, sha256_file)

CACHE = STUDY / "verified"


@contextmanager
def opening(row):
    """Rebuild a registered development game. An initial native partner action is part of the prefix."""
    game, seat = row["benchmark"],row["evaluated_seat"]
    engine = p.ADAPTERS[game]()
    state = engine.initialize(row,seed=row["env_seed"])
    try:
        spec = getattr(state,dict(ct="board_spec",rhs="seed_spec",hanabi="deck_spec")[game])
        check(spec.split == row["split"] and spec.split in ("screen","offline_dev")
              and spec.opening_sha256() == row["opening_sha256"],"Unexpected opening")
        if game == "rhs":
            check(state.seed == spec.env_seed + 1000 * row["repeat"], "RHS seed does not match repetition")
        if engine.current_actor(state) != seat:
            engine.advance_non_evaluated(state,None)
        yield engine,state
    finally:
        if hasattr(engine,"close_state"):
            engine.close_state(state)


def alternate(row,prefix,action):
    """Change one move at the same history, stopping before the focal actor can act again."""
    seat = row["evaluated_seat"]
    with opening(row) as (engine,state):
        while len(state.events) < len(prefix):
            check(engine.current_actor(state) == seat, "Unexpected counterfactual actor")
            move = p._recorded_action(engine,state,seat,prefix[len(state.events)])
            p.branch(engine,state,move)
        check(state.events == prefix and engine.current_actor(state) == seat, "Alternative prefix mismatch")
        return p.branch(engine,state,native_action(engine,state,seat,action))


def local_scores(d,before,after):
    for name,outcome in (("before",before),("after",after)):
        gain,life,critical = effects(d["game"],outcome)
        d.update({f"local_{name}":gain,f"life_{name}":life,f"critical_{name}":critical,
                  f"end_{name}":outcome["termination_reason"]})
    if d["game"] == "rhs":
        check(before["opponent_choice"] == after["opponent_choice"],"Simultaneous response drift")


def evidence(engine,state,seat,turn,action,arm, *, builder=evidence_with_horizon):
    idx = turn["turn_idx"]
    proj = engine.shell_projection(state,seat,idx)
    params = proj["parameters"]
    moves = engine.workspace_moves(state,seat)
    proj["public_moves"] = moves
    if arm == "SD":
        offers = ct_offers.catalogue(params,moves,seat) if engine.name == "ct" else None
        checks = builder(engine.name,proj,SimpleNamespace(offer_data=offers))
        diag.check_preview(checks,turn["audit"])
    return (diag.inspect_hand(params,action) if engine.name == "hanabi"
            else diag.inspect_trade(params,moves,seat,action))


def replay(row,trace,steps,common, *, builder=evidence_with_horizon):
    seat,game,arm = common["seat"],common["game"],common["arm"]
    details = []
    if game == "rhs":
        def tester(view):
            return builder("rhs", {"parameters":view}, None)
        details = list(diag.strategic(row,trace,common,tester=tester))
        check(len(details) == 50 and fsum(d["payoff"] for d in details) == row["primary_score"]
              and isclose(fsum(d["expected"] for d in details),audit.conditional_score(row,trace),abs_tol=1e-10),
              "RHS totals differ")
    with opening(row) as (engine,state):
        for t,d in zip(trace["turns"],steps,strict=True):
            view = engine.seat_view(state,seat)
            check(engine.current_actor(state) == seat and view.round_no == t["round_no"] and
                  json.dumps(view.extra_visible,ensure_ascii=False)[:600] == t["visible_evidence_summary"],
                  "Seat projection mismatch")
            act = json.loads(d["submitted"])
            prefix = list(state.events)
            draft = alternate(row,prefix,json.loads(d["draft"])) if d["changed"] else None
            if game != "rhs":
                info = evidence(engine,state,seat,t,act,arm,builder=builder)
            result = p.branch(engine,state,native_action(engine,state,seat,act))
            local_scores(d,draft or result,result)
            if game == "rhs":
                continue
            if game == "ct":
                reply = (result["reply"] or {}).get("outcome")
                info.update(resolved=result["action"]["outcome"], reply=reply, closure=None, local_vs_closure=None)
                if info["resolved"] == "propose":
                    close = "accept" if info["accept"] == info["best_certain"] else "withdraw"
                    branch = alternate(row,prefix,{"action":close})
                    check(branch["terminal"] and branch["terminal_score"] == info["best_certain"],
                          "Closure price mismatch")
                    info["closure"] = close
                    if result["terminal"]:
                        info["local_vs_closure"] = result["terminal_score"] - info["best_certain"]
                    if reply == "accept":
                        check(info["if_accepted"] == result["terminal_score"], "Accepted price mismatch")
            else:
                info.update(lost_life=result["action"]["life_lost"],critical_loss=result["action"]["critical_discard"])
                check(not info["impossible"] or info["lost_life"], "Impossible play succeeded")
            details.append(dict(**common,decision=t["turn_idx"],**info))
        actual = engine.score(state)
        check(engine.is_terminal(state) and actual["events"] == trace["events"], "Event drift")
        check(all(actual[k] == row[k] == trace["score_raw"][k] for k in
                  ("primary_score","termination_reason","effective_decisions","parse_failed")), "Score drift")
    return details


def verify_inputs(batch):
    root = STUDY / batch
    m = read(root / "frozen_manifest.json")
    tasks = schedule(batch)
    game = tasks[0].benchmark
    source = reference(game,"SD")
    check(m == read(root/"preview_manifest.json") and m["tasks"] == [t.manifest_entry() for t in tasks]
          and m["keys"] == [t.record_key for t in tasks] and m["split"] == tasks[0].split
          and m["paired_units"] == BATCHES[batch] and m["episodes"] == len(tasks), "Plan mismatch")
    cfg = m["extra"]
    check(m["model"] == MODEL and m["effort"] == "low" and m["arms"] == list(ARMS.values())
          and cfg["batch"] == batch and cfg["control_revision"] == {"A":None,"SD":17}
          and set(cfg["openings"]) == set(m["keys"]) and cfg["concurrency"] == 16
          and all(m[k] == source[k] for k in ("model","effort","budget","docker_image_id","transport_streaming"))
          and m["workspace_by_game"][game] == source["workspace_by_game"][game]
          and policy_digest(m) == POLICY_DIGEST, "Treatment drift")
    # As in P61, only archived policy code can differ. Engine and data must still match.
    audit.sources(m)
    for arm,method in ARMS.items():
        old = reference(game,arm)
        check(old["method_notes"][method] == m["method_notes"][method], "Arm changed")
        for key,value in old["extra"]["openings"].items():
            if key in cfg["openings"]:
                check(value == cfg["openings"][key], "P61 opening prompt drift")
    summary = read(root/"progress.json")
    records = list(p.read_jsonl(root/"episodes.jsonl"))
    entries = {r["record_key"]:r for r in records}
    check(len(entries)==len(records)==len(tasks) and entries.keys()==set(m["keys"])
          and summary["state"]=="completed","Missing or duplicate game")
    journal = list(p.read_jsonl(root/"requests.jsonl"))
    audit.check_ledger(summary,journal)
    requests = defaultdict(list)
    for x in journal:
        check(x["evaluated_model"]==MODEL and x["record_key"] in entries, "Unregistered request")
        requests[x["record_key"]].append(x)
    return m,entries,requests


def verify_game(root, m, task, row, requests, *, builder=evidence_with_horizon):
    check(all(row[k]==v for k,v in task.items()), "Task mismatch")
    trace = read(root / row["trace"])
    check(trace["record_key"]==row["record_key"] and not row["parse_failed"]
          and isfinite(row["primary_score"]), "Incomplete or invalid episode")
    arm = BY_METHOD[row["arm"]]
    manifest = for_arm(m,arm)
    common = dict(batch=root.name,game=row["benchmark"],item=row["item_id"],seat=row["evaluated_seat"],
                  other=row["other_roles"],seed=row["env_seed"],arm=arm)
    successful = defaultdict(list)
    for r in requests:
        if r["ok"]:
            successful[r["attempt_id"],r["turn_idx"]].append(r)
    steps = [{**common,**audit.verify_turn(t,row,manifest,successful)} for t in trace["turns"]]
    check(not successful and all(d["valid"] for d in steps)
          and [d["decision"] for d in steps]==list(range(1,len(steps)+1)), "Unresolved requests or invalid action")
    check(sum(d["token"] for d in steps)==row["input_tokens"]+row["output_tokens"]
          and sum(d["model_calls"] for d in steps)==row["model_calls"], "Usage mismatch")
    detail = replay(row,trace,steps,common,builder=builder)
    game = dict(**common,split=row["split"],repeat=row["repeat"],pair=row["pair_key"],
                opening=row["opening_sha256"],score=row["primary_score"],termination=row["termination_reason"],
                **game_statistics(row,trace),rhs_expected=audit.conditional_score(row,trace),
                turns=len(steps),**{k:sum(int(d[k]) for d in steps) for k in audit.COUNTS},
                requests=len(requests),failed=sum(not r["ok"] for r in requests),
                unpriced=sum(r["cost_usd"] is None for r in requests),
                usd=fsum(r["cost_usd"] or 0 for r in requests),
                physical_tokens=sum(sum(audit.counts(r.get("usage") or {})[:2]) for r in requests),
                trace_sha256=sha256_file(root / row["trace"]))
    extras = []
    if common["game"]=="hanabi":
        extras = [diag.team_play(row,trace,arm,detail)]
    elif arm=="SD":
        builder = diag.offer_sequences if common["game"]=="ct" else diag.pattern_checks
        extras = list(builder(row,trace))
    return dict(game=game,decisions=steps,detail=detail,
                extra=[dict(batch=root.name,seed=row["env_seed"],**x) for x in extras])


def hashes(root):
    return {k+"_sha256":sha256_file(root/(k+ext)) for k,ext in
            (("frozen_manifest",".json"),("episodes",".jsonl"),("requests",".jsonl"),("progress",".json"))}


def verify(batch):
    root = STUDY/batch
    m,entries,requests = verify_inputs(batch)
    def one(task):
        key = task["record_key"]
        return verify_game(root,m,task,entries[key],requests[key])
    with ThreadPoolExecutor(max_workers=3) as pool:
        records = list(pool.map(one,m["tasks"]))
    inputs = dict(batch=batch,episodes=len(records),policy_sha256=policy_digest(m),**hashes(root),
                  verifier=sha256_file(HERE/"verify.py"))
    p.save_snapshot(CACHE/(batch+".json"),dict(inputs=inputs,records=records))
    print("Verified",batch,len(records),"games",sum(r["game"]["turns"] for r in records),"decisions",flush=True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--batches",nargs="+",choices=tuple(BATCHES),default=list(BATCHES))
    for name in cli.parse_args().batches:
        verify(name)
