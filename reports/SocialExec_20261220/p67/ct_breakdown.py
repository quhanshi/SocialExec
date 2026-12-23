"""CT score attribution from every paired action history, using only own reachability and public results."""
from __future__ import annotations

from argparse import ArgumentParser
from concurrent.futures import ProcessPoolExecutor

from reports.SocialExec_20261220.p66.core import save_table
from socialrsi.adapters.benchmarks.ct.upstream import load_upstream_modules
from .analysis import exported
from .design import HERE
from .world import advance, opening, outcome


def route(board, goal, chips):
    """Best raw utility under the rule in the visible prompt. Also record goal reachability."""
    stack = [(2, 2, tuple(chips))]
    visited = set()
    start_distance = abs(2 - goal[0]) + abs(2 - goal[1])
    reached = False
    best = -10000
    while stack:
        row, col, left = stack.pop()
        if (row, col, left) in visited:
            continue
        visited.add((row, col, left))
        gap = abs(row - goal[0]) + abs(col - goal[1])
        reached |= gap == 0
        best = max(best, 100 * (start_distance - gap) + 50 * sum(left) + 500 * int(gap == 0))
        for i, j in ((row-1, col), (row+1, col), (row, col-1), (row, col+1)):
            if 0 <= i < 5 and 0 <= j < 5:
                color = int(board[i][j])
                if left[color] > 0:
                    reduced = list(left)
                    reduced[color] -= 1
                    stack.append((i, j, tuple(reduced)))
    return best, int(reached)


def measure(input_pair):
    case, entry = input_pair
    task = case["task"]
    seat = task["evaluated_seat"]
    with opening(task) as (engine, state):
        view = engine.seat_view(state, seat).extra_visible
        replies = []
        for move in entry["moves"]:
            visible = engine.seat_view(state, seat).extra_visible
            incoming = visible["incoming_offer_for_me"]
            if incoming is not None:
                replies.append(route(view["board"], view["own_goal"], incoming)[1])
            advance(engine, state, seat, move)
        assert outcome(engine, state) == (entry["score"], entry["end"])
        score = engine.score(state)["auxiliary_metrics"]
        own = state.final_chips[state.evaluated_seat_id]
        chips = load_upstream_modules()["Game_ct"].convert_code(own, state.game.bin_max)
        initial = view["own_initial_chips"]
        board, goal = view["board"], view["own_goal"]
        # Upstream resolves some submitted proposals as withdrawals or acceptances.
        proposals = [route(board, goal, h["offer_for_actor"])[1] for h in state.public_history
                     if h["outcome"] == "propose" and h["player"] == seat]
        last = state.public_history[-1]
        assert len(state.public_history) == score["actions_count"]
        assert (last["outcome"] == "accept") == (entry["end"] == "deal_accepted")
        initial_best, before = route(board, goal, initial)
        final_best, after = route(board, goal, chips)
        gain = score["evaluated_final_utility_raw"] - score["evaluated_initial_utility"]
        cost = score["actions_count"]
        assert entry["score"] == gain - cost
        return dict(panel=case["wave"] or ("grid" if case["panel"] == "new" else "archive"),
                    pair=entry["pair"], item=task["item_id"], moves_sha256=entry["moves_sha256"],
                    seat=seat, other=task["other_roles"], arm=entry["arm"],
                    score=entry["score"], gain=gain, cost=cost, end=entry["end"],
                    last_actor=last["player"], resolved_as=last["outcome"],
                    start_reachable=before, final_reachable=after, new_reachable=after-before,
                    first_reply=entry["moves"][0]["action"] if entry["moves"] else "none",
                    proposals=len(proposals), any_proposal_reaches=int(any(proposals)),
                    first_proposal_reaches=proposals[0] if proposals else None,
                    last_proposal_reaches=proposals[-1] if proposals else None,
                    any_incoming_reaches=int(any(replies)),
                    utility_matches=int(initial_best == score["evaluated_initial_utility"] and
                                        final_best == score["evaluated_final_utility_raw"]))


def run(entries, cases):
    index = {c["task"]["pair_key"]: c for c in cases if c["task"]["benchmark"] == "ct"}
    jobs = [(index[r["pair"]], r) for r in entries if r["pair"] in index]
    rows = []
    with ProcessPoolExecutor(max_workers=4) as pool:
        for i, row in enumerate(pool.map(measure, jobs), 1):
            rows.append(row)
            if i % 80 == 0:
                print("CT utility checks", i, "/", len(jobs), flush=True)
    return rows


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--from-runs", action="store_true",
                        help="Allow the CT analysis once all 40 text pairs and 384 other CT records are ready")
    if parser.parse_args().from_runs:
        from .collect import collect
        data = collect()
        assert sum(r["pair"].startswith("ct::") for r in data[0]) == 424
    else:
        data = exported()
    rows = run(*data)
    save_table(HERE / "ct_breakdown.csv", rows)
    for arm in ("p66", "text", "p65", "r18"):
        group = [r for r in rows if r["arm"] == arm and r["panel"] == "core"]
        print(arm, len(group), {key:sum(r[key] for r in group) for key in (
            "cost", "gain", "start_reachable", "final_reachable", "utility_matches")})
        if arm in ("text", "p66"):
            print([(r["item"], r["seat"], r["gain"], r["final_reachable"]) for r in group
                   if r["item"] in ("ct_b07", "ct_b25")])


if __name__ == "__main__":
    main()
