"""Native one-reply Hanabi hint replacements. No gateway, hidden-state policy or rollout."""
from __future__ import annotations

import argparse
import csv
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from statistics import mean

from reports.SocialExec_20261220.p60.verify import write
from socialrsi.experiments.social_review import native_action
from socialrsi.workspace.domain import hanabi_evidence

from .analyze import verified
from .run import BY_METHOD, HERE, SOURCE_INPUTS, STUDY, check, p, prev, read, reference, sha256_file

HINTS = ("REVEAL_RANK", "REVEAL_COLOR")


def games(prior_only):
    """Separate the selection panel and the new decks, keeping the original histories."""
    with SOURCE_INPUTS.open(encoding="utf-8-sig", newline="") as f:
        files = {x["arm"]: x["episodes_sha256"] for x in csv.DictReader(f) if x["batch"] == "interactive"}
    with (prev.HERE / "SD2/hanabi_team.csv").open(encoding="utf-8-sig", newline="") as f:
        counts = {(x["arm"], x["item"]): x for x in csv.DictReader(f)}
    for arm, name in (("A", "A1"), ("SD", "SD2")):
        root = prev.STUDY / name / "interactive"
        keys = reference("hanabi", arm)["keys"]
        check(sha256_file(root / "episodes.jsonl") == files[name], "Old episode index changed")
        for row in p.read_jsonl(root / "episodes.jsonl"):
            if row["benchmark"] == "hanabi":
                check(row["record_key"] in keys and arm == BY_METHOD[row["arm"]], "Old panel changed")
                yield "P61", root, row, counts[arm, row["item_id"]]
    if not prior_only:
        batch = "hanabi_dev"
        records = verified(batch)["records"]
        expected = {(r["game"]["arm"], r["game"]["item"]): r["extra"][0] for r in records}
        for row in p.read_jsonl(STUDY / batch / "episodes.jsonl"):
            yield "P62", STUDY / batch, row, expected[BY_METHOD[row["arm"]], row["item_id"]]


def restart(engine, base, seat):
    """Reuse the process, resetting both HLE and the partner's local state for every branch."""
    state = deepcopy(base, {id(base.session): base.session})
    state.snapshot = base.session.reset({
        "colors": 5, "ranks": 5, "players": 2, "hand_size": 5, "max_information_tokens": 8,
        "max_life_tokens": 3, "observation_type": 1, "seed": base.seed, "random_start_player": False,
    })
    check(state.snapshot == base.snapshot, "HLE did not restore the original opening")
    if engine.current_actor(state) != seat:
        engine.advance_non_evaluated(state, None)
    return state


def label(move):
    return str(move.get("color", move.get("rank")))


def opportunity(evidence, tokens):
    """Exclusive reasons in order. A playable card can already be known without a new clue."""
    if not evidence["partner_playable"]:
        return "none_playable"
    if set(evidence["partner_playable"]) <= set(evidence["partner_clue_playable"]):
        return "already_known"
    if not tokens:
        return "no_token"
    if not any(h["new_playable"] for h in evidence["hints"]):
        return "no_single_clue"
    return "available"


def possible_clues(hand):
    """Clue contents from the visible two-player hand. They are legal only with a token."""
    for field, kind in (("rank", "REVEAL_RANK"), ("color", "REVEAL_COLOR")):
        for value in sorted({card[field] for card in hand}):
            yield {"action_type": kind, field: value, "target_offset": 1}


def options(view, action):
    evidence = hanabi_evidence(view, {"hints": True})
    hints = evidence["hints"]
    legal = [m for m in view["legal_moves"] if m["action_type"] in HINTS]
    check([label(m) for m in legal] == [h["hint"] for h in hints], "Visible hint mapping changed")
    candidates = [(m, h["new_playable"]) for m, h in zip(legal, hints, strict=True)]
    reason = opportunity(evidence, view["information_tokens"])
    possible = list(possible_clues(view["partner_hand"]))
    possible_hints = hints
    if view["information_tokens"]:
        check(len(possible) == len(legal) and all(m in legal for m in possible), "Unexpected clue content")
    else:
        check(not legal, "Legal hint without a token")
        if reason == "no_token":
            # A pure constraint calculation, never sent to HLE as an action.
            hypothetical = dict(view, information_tokens=1, legal_moves=possible)
            possible_hints = hanabi_evidence(hypothetical, {"hints": True})["hints"]
    slots = sorted({i for h in possible_hints for i in h["new_playable"]})
    taken_slots = next((new for move, new in candidates if move == action), [])
    certain = [i for i, probability in enumerate(evidence["playable"]) if probability == 1]
    check((reason == "available") == any(slots for _, slots in candidates), "Inconsistent clue status")
    return candidates, dict(action=action["action_type"], tokens=view["information_tokens"],
                            own_certain=len(certain), partner_playable=len(evidence["partner_playable"]),
                            already_known=len(evidence["partner_clue_playable"]), status=reason,
                            taken=bool(taken_slots), blocked_by_tokens=bool(slots and not view["information_tokens"]),
                            potential_slots=slots, taken_slots=taken_slots)


def attach_ids(status, ids):
    """Only count the same physical partner card once, even when other slots move."""
    for key in ("potential", "taken"):
        status[key + "_cards"] = " ".join(ids[i] for i in status[key + "_slots"])


def cards(states):
    by_card = defaultdict(list)
    fields = ("panel", "arm", "item", "seat", "partner")
    for s in states:
        ids = s["potential_cards"].split()
        check(len(ids) == len(set(ids)) and set(s["taken_cards"].split()) <= set(ids), "Bad card history")
        for card in ids:
            by_card[tuple(s[k] for k in fields), card].append(s)
    for (key, card), rows in by_card.items():
        used = [s["decision"] for s in rows if card in s["taken_cards"].split()]
        yield dict(**dict(zip(fields, key, strict=True)), card=card, first=rows[0]["decision"],
                   last=rows[-1]["decision"], chances=len(rows), legal=sum(s["tokens"] > 0 for s in rows),
                   times_chosen=len(used), first_chosen=used[0] if used else None)


def result(move, new, response, chosen):
    reply = response["reply"]
    points = response["partner_points"]
    check((points is None) == (reply is None) and points in (0, 1, None), "Invalid teammate score")
    act = reply["move"] if reply else {}
    used = points == 1 and act.get("card_index") in new
    return dict(hint=label(move), chosen=chosen, new_slots=" ".join(map(str, new)),
                reply=act.get("action_type"), slot=act.get("card_index"), points=points, used_new=used)


def compare(branches):
    """Weight hints within a decision uniformly, then give each eligible decision unit weight."""
    actual, = (r for r in branches if r["chosen"])
    others = [r for r in branches if not r["chosen"]]
    check(len({r["hint"] for r in branches}) == len(branches), "Duplicate legal hint")
    check(all((r["points"] is None) == (actual["points"] is None) for r in others), "Changed reply timing")
    eligible = actual["points"] is not None and bool(others)
    baseline = mean(r["points"] for r in others) if eligible else None
    return dict(chosen=actual["hint"], new=bool(actual["new_slots"]), used_new=actual["used_new"],
                points=actual["points"], others=len(others), eligible=eligible, other_mean=baseline,
                advantage=actual["points"] - baseline if eligible else None,
                better_exists=bool(eligible and any(r["points"] > actual["points"] for r in others)),
                worse_exists=bool(eligible and any(r["points"] < actual["points"] for r in others)))


def replay(task):
    panel, root, row, expected = task
    seat = row["evaluated_seat"]
    info = dict(panel=panel, arm=BY_METHOD[row["arm"]], item=row["item_id"], seat=seat, partner=row["other_roles"])
    trace = read(root / row["trace"])
    check(trace["record_key"] == row["record_key"], "Trace mismatch")
    actions = [t["audit"]["submitted_action"]["payload"] for t in trace["turns"]]
    engine = p.ADAPTERS["hanabi"]()
    base = engine.initialize(row, seed=row["env_seed"])

    def step(state, act):
        check(engine.current_actor(state) == seat, "Not a live decision")
        return p.branch(engine, state, native_action(engine, state, seat, act))

    branches, decisions, pending, states, missed = [], [], [], [], []
    try:
        check(base.deck_spec.opening_sha256() == row["opening_sha256"], "Opening changed")
        state = restart(engine, base, seat)
        for i, act in enumerate(actions):
            candidates, status = options(engine.seat_view(state, seat).extra_visible, act)
            attach_ids(status, state.hand_entity_ids[1-state.evaluated_seat_id])
            states.append(dict(**info, decision=i+1, **status))
            is_hint = act["action_type"] in HINTS
            forgone = status["status"] == "available" and not status["taken"]
            if not is_hint and not forgone:
                step(state, act)
                continue
            cursor = len(state.events)
            observed = step(state, act)
            pending.append((i, cursor, candidates, observed, is_hint, forgone))
        check(engine.is_terminal(state) and state.events == trace["events"]
              and engine.score(state)["primary_score"] == row["primary_score"] == float(expected["score"]),
              "Original path changed")
        for i, cursor, candidates, observed, is_hint, forgone in pending:
            common = dict(**info, decision=i+1)
            rows = []
            for move, new in candidates:
                if not is_hint and not new:
                    continue
                chosen = move == actions[i]
                if chosen:
                    response = observed
                else:
                    state = restart(engine, base, seat)
                    for act in actions[:i]:
                        step(state, act)
                    check(state.events == trace["events"][:cursor], "Alternative history mismatch")
                    response = step(state, move)
                branch = result(move, new, response, chosen)
                if forgone and new:
                    original = observed["focal_points"] + (observed["partner_points"] or 0)
                    points = response["focal_points"] + (response["partner_points"] or 0)
                    missed.append(dict(**common, actual=actions[i]["action_type"],
                                       already_certain=states[i]["own_certain"], own_points=observed["focal_points"],
                                       partner_points=observed["partner_points"], **branch, combined_delta=points-original,
                                       life_delta=response["life_delta"]-observed["life_delta"]))
                if is_hint:
                    rows.append(dict(**common, **branch))
            if is_hint:
                decisions.append(dict(**common, **compare(rows)))
                branches.extend(rows)
    finally:
        engine.close_state(base)
    for key, n in (("hints", len(decisions)), ("partner_scored_next", sum(d["points"] or 0 for d in decisions)),
                   ("newly_playable_hints", sum(d["new"] for d in decisions)),
                   ("played_new_slot_next", sum(d["used_new"] for d in decisions))):
        check(n == int(expected[key]), "Teammate statistics changed")
    check(sum(s["taken"] for s in states) == int(expected["newly_playable_hints"]), "Clue use mismatch")
    check({m["decision"] for m in missed} ==
          {s["decision"] for s in states if s["status"] == "available" and not s["taken"]},
          "Missed an available hint")
    return branches, decisions, states, missed


def main(prior_only=False):
    tasks = sorted(games(prior_only), key=lambda t:(t[0], BY_METHOD[t[2]["arm"]], t[2]["item_id"]))
    check(len(tasks) == len({(panel, r["arm"], r["item_id"]) for panel, _, r, _ in tasks})
          == (8 if prior_only else 16), "Unexpected game count")
    branches, decisions, states, missed = [], [], [], []
    with ThreadPoolExecutor(max_workers=2) as pool:
        for task, (b, d, s, m) in zip(tasks, pool.map(replay, tasks), strict=True):
            branches.extend(b)
            decisions.extend(d)
            states.extend(s)
            missed.extend(m)
            print(task[0], task[2]["item_id"], task[2]["arm"], len(d), "hints", len(b)-len(d),
                  "alternatives", flush=True)
    for panel, arm in sorted({(r["panel"], r["arm"]) for r in decisions}):
        rows = [r for r in decisions if (r["panel"], r["arm"]) == (panel, arm) and r["eligible"]]
        print(panel, arm, len(rows), "eligible", {k: round(mean(r[k] for r in rows), 4)
              for k in ("points", "other_mean", "advantage")}, flush=True)
    if not prior_only:
        individual = list(cards(states))
        write(HERE / "hanabi_hint_branches.csv", branches)
        write(HERE / "hanabi_hint_decisions.csv", decisions)
        write(HERE / "hanabi_opportunities.csv", states)
        write(HERE / "hanabi_cards.csv", individual)
        write(HERE / "hanabi_forgone.csv", missed)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--prior-only", action="store_true", help="Inspect P61 without writing tables")
    main(cli.parse_args().prior_only)
