"""Post-game diagnostics using the acting seat's visible constraints before each move."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from math import fsum
import json
from types import SimpleNamespace

from reports.SocialExec_20261220.p60.diagnosis.replay_visible import play_check
from reports.SocialExec_20261220.p61.verify import HERE, STUDY, read, p, check, write
from socialrsi.experiments.social_review import native_action
from socialrsi.workspace import domain, ct_offers


def check_preview(checks, audit):
    info = audit["deliberation"]
    review = audit["decision_review"]
    check(checks.audit == info["visible_checks"] and checks.note in audit["workspace_hint"],
          "Domain evidence cannot be recovered from visible information")
    reason, _ = checks.reason(review["draft"])
    if reason:
        check(info["review_reason"] == reason, "Missed domain review trigger")
    if review["changed"]:
        check(not checks.reject(audit["submitted_action"]["payload"]), "Infeasible review change")


def inspect_hand(view, action):
    evidence = domain.hanabi_evidence(view, {"hints":True})
    live = evidence["playable"]
    _, prob, excluded = play_check(view, action, live)
    certain = [i for i, x in enumerate(live) if x == 1]
    slot = action.get("card_index")
    move = action["action_type"]
    loss = None
    if move == "PLAY":
        loss = evidence["critical_misplay"][slot]
    if move == "DISCARD":
        loss = evidence["critical_discard"][slot]
    hint = str(action.get("color", action.get("rank")))
    enabled = next((h["new_playable"] for h in evidence["hints"] if h["hint"] == hint), None)
    return dict(action=move, slot=slot, lives=view["life_tokens"], hints=view["information_tokens"],
                playable=prob, impossible=excluded, last_copy_risk=loss,
                certain=len(certain), certain_unplayed=bool(certain and (move != "PLAY" or slot not in certain)),
                available_hint=any(h["new_playable"] for h in evidence["hints"]),
                new_certain=len(enabled) if enabled is not None else None,
                newly_playable_slots=enabled)


def team_play(row, trace, arm, decisions):
    """Count actual points and immediate responses. A successful response does not prove causality."""
    seat = row["evaluated_seat"]
    moves = [e for e in trace["events"] if e["kind"] == "hanabi_move"]
    indices = [i for i, e in enumerate(moves) if e["player"] == seat]
    own = partner = total = 0
    for e in moves:
        current = sum(e["fireworks"].values())
        scored = e["move"]["action_type"] == "PLAY" and not e["life_lost"]
        check(current - total == int(scored), "Hanabi scoring move mismatch")
        if e["player"] == seat:
            own += int(scored)
        else:
            partner += int(scored)
        total = current
    check(total == trace["score_raw"]["auxiliary_metrics"]["fireworks_total"], "Fireworks mismatch")
    hints = new = followed = immediate = played = 0
    for i, d in zip(indices, decisions, strict=True):
        check(d["action"] == moves[i]["move"]["action_type"], "Misaligned focal hand")
        if d["action"] not in ("REVEAL_COLOR", "REVEAL_RANK"):
            continue
        slots = d["newly_playable_slots"]
        check(slots is not None, "Hint missing from the visible list")
        hints += 1
        new += bool(slots)
        if i+1 == len(moves):
            continue
        response = moves[i+1]
        check(response["player"] != seat, "Expected a partner move")
        followed += bool(slots)
        if response["move"]["action_type"] == "PLAY" and not response["life_lost"]:
            immediate += 1
            played += response["move"]["card_index"] in slots
    return dict(arm=arm, item=row["item_id"], seat=seat, partner=row["other_roles"],
                score=row["primary_score"], own_points=own, partner_points=partner,
                hints=hints, partner_scored_next=immediate, newly_playable_hints=new,
                newly_playable_with_reply=followed, played_new_slot_next=played)


def inspect_trade(view, history, seat, action):
    data = ct_offers.catalogue(view, history, seat)
    fixed = max(x for x in (data["withdraw"], data["accept"]) if x is not None)
    def threshold(value):
        # A two-response break-even calculation. Actual replies can include another proposal.
        return ((fixed-data["decline"])/(value-data["decline"])
                if value is not None and value > data["decline"] else None)
    candidates = data["proposals"]
    offered = next((v for a,v,_,_ in candidates if action.get("offer") == a), None)
    maximum = max((v for _, v, _, _ in candidates), default=None)
    return dict(action=action["action"], offer=json.dumps(action.get("offer")) if "offer" in action else "",
                accept=data["accept"], withdraw=data["withdraw"], best_certain=fixed, if_declined=data["decline"],
                if_accepted=offered, break_even=threshold(offered), highest_if_accepted=maximum,
                threshold_at_highest=threshold(maximum),
                proposals_above_certain=sum(v > fixed for _, v, _, _ in candidates))


def strategic(row, trace, common, *, tester=None):
    seat = row["evaluated_seat"]
    other = "seeker" if seat == "hider" else "hider"
    history = []
    events = [e for e in trace["events"] if e["kind"] == "rhs_round"]
    for t, event in zip(trace["turns"], events, strict=True):
        if common.get("arm") == "SD":
            if tester is None:
                if t["audit"]["deliberation"]["revision"] == 17:
                    from socialrsi.agents.social_tom.deliberation.consequences import Exposure as tester
                else:
                    from socialrsi.agents.social_tom.deliberation.visible import LagEvidence as tester
            prefix = [dict(my_choice=x, opponent_choice=y) for x,y in history]
            check_preview(tester(dict(round_history=prefix, role=seat)), t["audit"])
        mine, theirs = event[seat + "_action"], event[other + "_action"]
        # Test a lag conditional using revealed earlier observations only.
        matching = [history[i][1] for i in range(1, len(history)) if history[i-1][0] == history[-1][0]]
        p1 = (1 + sum(matching))/(2 + len(matching))
        q = event["q_truth"]
        condition = q if mine == int(seat == "seeker") else 1 - q
        audit = t["audit"]
        yield dict(**common, decision=t["turn_idx"], action=mine, opponent=theirs,
                   payoff=event["eval_payoff"], expected=2*condition-1,
                   lag_count=len(matching), lag_p1=p1, lag_brier=(p1-theirs)**2,
                   program=bool(audit.get("forecast")), comparison=bool(audit.get("action_comparison")),
                   scheduled=sum(bool(b.get("scheduled_check")) for b in audit.get("bash_audit", [])))
        history.append((mine, theirs))


def details(game):
    row, trace, arm = game
    name, seat = row["benchmark"], row["evaluated_seat"]
    common = dict(game=name, item=row["item_id"], seat=seat, other=row["other_roles"], arm=arm)
    if name == "rhs":
        results = list(strategic(row, trace, common))
        check(fsum(r["payoff"] for r in results) == row["primary_score"], "RHS score mismatch")
        return results
    adapter = p.ADAPTERS[name]()
    state = adapter.initialize(row, seed=row["env_seed"])
    results = []
    try:
        if adapter.current_actor(state) != seat:
            adapter.advance_non_evaluated(state, None)
        for t in trace["turns"]:
            idx = t["turn_idx"]
            check(adapter.current_actor(state) == seat and adapter.seat_view(state, seat).round_no == t["round_no"],
                  "Decision not aligned")
            projection = adapter.shell_projection(state, seat, idx)
            view = projection["parameters"]
            a = t["audit"]
            act = a["submitted_action"]["payload"]
            if arm == "SD":
                if a["deliberation"]["revision"] == 17:
                    from socialrsi.agents.social_tom.deliberation.consequences import evidence_with_horizon as evidence_for
                else:
                    from socialrsi.agents.social_tom.deliberation.visible import evidence_for
                projection["public_moves"] = adapter.workspace_moves(state, seat)
                offers = ct_offers.catalogue(view, projection["public_moves"], seat) if name == "ct" else None
                check_preview(evidence_for(name, projection, SimpleNamespace(offer_data=offers)), a)
            if name == "ct":
                info = inspect_trade(view, adapter.workspace_moves(state, seat), seat, act)
                # Post-hoc, same prefix. No inference about later play when a counter remains open.
                info.update(closure_action=None, local_vs_closure=None)
                if act["action"] == "propose":
                    close = "accept" if info["accept"] == info["best_certain"] else "withdraw"
                    with p.replay(row, list(state.events)) as (other, initial):
                        alternative = native_action(other, initial, seat, {"action":close})
                        fixed = p.branch(other, initial, alternative)
                    check(fixed["terminal"] and fixed["terminal_score"] == info["best_certain"],
                          "Replayed closing action differs from the quoted value")
                    info["closure_action"] = close
            else:
                info = inspect_hand(view, act)
            cursor = len(state.events)
            outcome = p.branch(adapter, state, native_action(adapter, state, seat, act))
            events = state.events[cursor:]
            check(events[0]["player"] == seat, "Wrong event")
            if name == "ct":
                actions = [e for e in events if e["kind"] == "ct_action"]
                info.update(reply=actions[1]["outcome"] if len(actions)>1 else None)
                value = info["if_accepted"] if info["reply"] == "accept" else info.get(info["action"])
                if value is not None:
                    check(value == row["primary_score"], "Visible trade value differs from score")
                if info["closure_action"] and outcome["terminal"]:
                    info["local_vs_closure"] = outcome["terminal_score"] - info["best_certain"]
            else:
                info.update(lost_life=events[0]["life_lost"], critical_loss=events[0]["critical_discard"])
                check(not info["impossible"] or info["lost_life"], "Impossible play succeeded")
            results.append(dict(**common, decision=idx, **info))
        score = adapter.score(state)
        check(score["events"] == trace["events"] and score["primary_score"] == row["primary_score"],
              "Native events or score changed")
    finally:
        if hasattr(adapter, "close_state"):
            adapter.close_state(state)
    return results


def collect(arm, attempt, *, partial=False):
    for method, n in (("A", 1), (arm, attempt)):
        for batch in ("interactive", "ct"):
            path = STUDY / f"{method}{n}" / batch
            if not (path / "episodes.jsonl").exists() and partial:
                continue
            entries = sorted(p.read_jsonl(path / "episodes.jsonl"), key=lambda r:r["pair_key"])
            if not partial:
                check(len(entries) == (10 if batch == "interactive" else 12), "Incomplete diagnostic")
            for row in entries:
                yield row, read(path / row["trace"]), method


def offer_sequences(row, trace):
    """Compare the displayed plans to both actual moves. Never infer use just from displaying a plan."""
    turns = trace["turns"]
    first = turns[0]["audit"]
    plans = first["deliberation"]["visible_checks"].get("plans")
    if plans is None:
        return
    start = first["submitted_action"]["payload"].get("offer")
    match = next(((i,p) for i,p in enumerate(plans,1) if p["first"] == start), None)
    rank, plan = match if match else (None, {})
    later = turns[1]["audit"]["submitted_action"]["payload"] if len(turns)>1 else {}
    agreed = None
    if match and later:
        accepted = turns[1]["audit"]["deliberation"]["visible_checks"]["accept"]
        agreed = later.get("offer") == plan["backup"]
    else:
        accepted = None
    yield dict(item=row["item_id"], seat=row["evaluated_seat"], partner=row["other_roles"],
               options=len(plans), first=start, plan_rank=rank, fallback=plan.get("backup"),
               continuation_threshold=plan.get("need_counter"), next_action=later.get("action"),
               next_offer=later.get("offer"), next_accept_net=accepted, exact_fallback=agreed,
               repeated=max(t["audit"]["deliberation"]["visible_checks"]["same_demand"] for t in turns),
               score=row["primary_score"])


def pattern_checks(row, trace):
    """Pair each forecast with its subsequent reveal and the two focal choices, in that order."""
    events = (e for e in trace["events"] if e["kind"] == "rhs_round")
    seat = row["evaluated_seat"]
    for t,e in zip(trace["turns"], events, strict=True):
        a = t["audit"]
        checks = a["deliberation"]["visible_checks"]
        predicted = checks["exact_pattern"]
        actual = e[("hider" if seat == "seeker" else "seeker")+"_action"]
        draft = a["decision_review"]["draft"]["action"]
        final = a["submitted_action"]["payload"]["action"]
        yield dict(item=row["item_id"], seat=seat, partner=row["other_roles"], decision=t["turn_idx"],
                   predicted=predicted, actual=actual, correct=None if predicted is None else predicted==actual,
                   draft=draft, final=final, changed=draft!=final, payoff=e["eval_payoff"],
                   own_brier=checks.get("own_brier"), opponent_brier=checks.get("opponent_brier"))


def domain_tables(arm, attempt):
    offers, patterns = [], []
    for row,trace,method in collect(arm,attempt):
        if method != "SD":
            continue
        if row["benchmark"] == "ct":
            offers.extend(offer_sequences(row,trace))
        if row["benchmark"] == "rhs":
            patterns.extend(pattern_checks(row,trace))
    for file,rows in (("ct_plans",offers), ("rhs_patterns",patterns)):
        if rows:
            write(HERE / f"{arm}{attempt}" / f"{file}.csv",rows)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--arm", choices=("S", "SD"), default="S")
    cli.add_argument("--attempt", choices=range(1, 11), type=int, default=1)
    args = cli.parse_args()
    with ThreadPoolExecutor(max_workers=3) as pool:
        all_steps = [step for rows in pool.map(details, collect(args.arm, args.attempt)) for step in rows]
    for name in ("ct", "rhs", "hanabi"):
        rows = [r for r in all_steps if r["game"] == name]
        write(HERE / f"{args.arm}{args.attempt}" / f"{name}_audit.csv", rows)
        print(name, len(rows), "verified steps")
    team = []
    for row, trace, arm in collect(args.arm, args.attempt):
        if row["benchmark"] == "hanabi":
            decisions = [d for d in all_steps if d["game"] == "hanabi" and d["arm"] == arm
                         and d["item"] == row["item_id"] and d["seat"] == row["evaluated_seat"]]
            team.append(team_play(row, trace, arm, decisions))
    write(HERE / f"{args.arm}{args.attempt}" / "hanabi_team.csv", team)
    if args.arm == "SD":
        domain_tables(args.arm, args.attempt)
