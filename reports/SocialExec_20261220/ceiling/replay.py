"""Post-hoc ceilings at frozen P41 openings. No model, guest code or held-out games."""
import argparse
from contextlib import contextmanager
from copy import deepcopy
import csv
from itertools import product
import json
from pathlib import Path
from unittest.mock import patch

from reports.SocialExec_20261220.audit import csv_report
from reports.SocialExec_20261220.p41 import run as study
from reports.SocialExec_20261220.p41.replies import visible_risks
from socialrsi.adapters.benchmarks.hanabi import adapter as hle
from socialrsi.workspace import domain

HERE = Path(__file__).resolve().parent
check, p = study.check, study.p


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def opening(case):
    root = study.folder(case)
    file = root / "frozen_manifest.json"
    m = study.read(file)
    check(study.read(root / "verified.json")["manifest_sha256"] == study.sha(file), "unverified opening")
    label = study.CASES[case]
    pref = p.load_prefix(label, study.ROOT / "runs", m["upstream"], prior_views=True)
    check(pref.metadata() == m["extra"]["cases"][label], "opening changed")
    return pref


def key(move):
    return json.dumps(move, sort_keys=True, separators=(",", ":"))


def apply_move(adapter, state, seat, move):
    action, error, _ = adapter.parse_action(state, seat, key(move))
    check(action is not None and action.payload == move, error or "changed action")
    return p.branch(adapter, state, action)


def ct(case):
    pref = opening(case)
    view = pref.visible.view
    seat, c = view.seat_name, view.extra_visible
    results = []
    with p.replay(pref.source, pref.history) as (adapter, start):
        check(adapter.seat_view(start, seat) == view and c["can_accept"], "unexpected CT opening")
        params = adapter.shell_projection(start, seat, pref.visible.decision)["parameters"]
        for vec in product(*(range(x + 1) for x in c["total_chip_pool"])):
            # Count the two canonical immediate terminal actions once each.
            h = list(vec)
            if h == c["own_initial_chips"]:
                move = {"action": "withdraw"}
            elif h == c["incoming_offer_for_me"]:
                move = {"action": "accept"}
            else:
                move = {"action": "propose", "offer": h}
            state = deepcopy(start)
            out = apply_move(adapter, state, seat, move)
            check(out["terminal"], "a second decision is possible, this bound is incomplete")
            row, = domain.query("ct", params, dict(holdings=[h]))["rows"]
            value = row["gain"] if out["deal_reached"] else 0
            check(out["focal_gain"] == row["gain"] and out["terminal_score"] == value - state.actions_count,
                  "native score or route mismatch")
            results.append(dict(case=case, move=key(move), holding=key(h), gain_if_accepted=row["gain"],
                                reply=(out["reply"] or {}).get("outcome", ""), deal=int(out["deal_reached"]),
                                fees=state.actions_count, score=int(out["terminal_score"])))
    best = max(r["score"] for r in results)
    for r in results:
        if r["score"] == best:
            with p.replay(pref.source, pref.history) as (adapter, state):
                out = apply_move(adapter, state, seat, json.loads(r["move"]))
                check(out["terminal_score"] == best, "unreproducible maximum")
    print(case, len(results), "distinct allocations, best", best, flush=True)
    return results


@contextmanager
def one_worker():
    # Keep the isolated process only. Every adapter initialization still constructs
    # a fresh seeded HLE environment, partner and episode state via session.reset.
    session = hle.HLEDockerSession()
    session.start()
    try:
        with patch.object(hle, "HLEDockerSession", return_value=session), patch.object(session, "close", return_value=None):
            yield
    finally:
        session.close()


def deltas(out):
    return dict(points=out["focal_points"] + (out["partner_points"] or 0), life_delta=out["life_delta"],
                info_delta=out["info_delta"], critical=out["critical_discards"])


def play_prob(action, risks):
    # Preserve all eight decimals of the domain calculation before checking for 1.
    if action["action_type"] == "PLAY":
        return str(risks["playable"][action["card_index"]])
    return None


def hanabi(case):
    pref = opening(case)
    view = pref.visible.view
    seat = view.seat_name
    refs = {x["move"]: x for x in rows(study.HERE / case / "all_replies.csv")}
    check(set(refs) == {key(a) for a in view.extra_visible["legal_moves"]}, "missing legal move")
    risks = visible_risks(view)
    check(risks == study.read(study.HERE / case / "visible_risks.json"), "visible estimates changed")
    results = []
    for move, ref in refs.items():
        first = json.loads(move)
        with p.replay(pref.source, pref.history) as (adapter, state):
            check(adapter.seat_view(state, seat) == view, "not the same hand")
            one = apply_move(adapter, state, seat, first)
            check(not one["terminal"] and adapter.current_actor(state) == seat, "unexpected early end")
            check(all(int(ref[k]) == v for k, v in deltas(one).items()) and key(one["reply"]["move"]) == ref["reply"],
                  "first branch differs from P41")
            next_view = adapter.seat_view(state, seat)
        next_risks = visible_risks(next_view)
        for second in next_view.extra_visible["legal_moves"]:
            with p.replay(pref.source, pref.history) as (adapter, state):
                check(apply_move(adapter, state, seat, first) == one and adapter.seat_view(state, seat) == next_view,
                      "partner response changed after reset")
                two = apply_move(adapter, state, seat, second)
                total = {k: v + deltas(two)[k] for k, v in deltas(one).items()}
                after = (two["reply"] or two["action"])
                check(total["points"] == sum(after["fireworks"].values()) - sum(view.extra_visible["fireworks"].values())
                      and total["life_delta"] == after["life_tokens"] - view.extra_visible["life_tokens"]
                      and total["info_delta"] == after["information_tokens"] - view.extra_visible["information_tokens"],
                      "two-turn accounting mismatch")
                results.append(dict(case=case, first=move, second=key(second),
                                    p_first_play=play_prob(first, risks), p_second_play=play_prob(second, next_risks),
                                    **total))
    print(case, len(results), "two-decision paths, max score gain", max(r["points"] for r in results), flush=True)
    return results


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("game", choices=("ct", "hanabi"))
    game = cli.parse_args().game
    if game == "ct":
        data = ct("b32") + ct("b45")
    else:
        with one_worker():
            data = hanabi("d06") + hanabi("d07")
    csv_report(HERE / (game + ".csv"), data)


if __name__ == "__main__":
    main()
