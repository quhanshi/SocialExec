"""Post-score diagnostic only. Replay frozen moves, without agent, workspace or network."""
from collections import Counter

from reports.SocialExec_20261220.p65.evaluate import opening
from reports.SocialExec_20261220.p66.core import save_table, table
from reports.SocialExec_20261220.p67 import world
from reports.SocialExec_20261220.p70 import design as d
from reports.SocialExec_20261220.p72 import evaluate as previous
from socialrsi.adapters.benchmarks.hanabi.partners import RANK_MULTIPLICITY

from .author import HERE


def loss(card, fireworks, discarded):
    """Live ignores time and clues, but requires that all missing lower ranks still exist."""
    col, rank = card["color"], int(card["rank"])
    top = fireworks[col]
    remaining = [RANK_MULTIPLICITY[i] - discarded[col, i] for i in range(top, rank+1)]
    live = bool(remaining) and min(remaining) > 0
    return dict(last=int(live and remaining[-1] == 1), live=int(live), playable=int(top == rank))


def actual_loss(state, move):
    # Ground truth is read only after every action of both trajectories has been archived.
    # Do not export card identities, other hands or deck order.
    assert move["action_type"] == "DISCARD"
    snapshot = state.snapshot["offline_truth"]
    hand = snapshot["true_hands"][int(snapshot["cur_player"])]
    pile = Counter((x["color"], x["rank"]) for x in snapshot["discard_pile"])
    return loss(hand[move["card_index"]], snapshot["fireworks"], pile)


def play(r, moves, expected, changes=None):
    init = world.opening if r["batch"] == "pilot" else opening
    seat = r["task"]["evaluated_seat"]
    reports, own = [], Counter()
    with init(r["task"]) as (engine, state):
        for turn, move in enumerate(moves, 1):
            if changes and turn in changes:
                record = changes[turn]
                assert move == record["action"] and record["base"] != move
                assert record["check"] == {"prior_exposed": True, "new_exposed": False}
                original, replacement = actual_loss(state, record["base"]), actual_loss(state, move)
                assert not replacement["last"]
                reports.append(dict(item=r["task"]["item_id"], batch=r["batch"], turn=turn,
                                    **{"old_"+k:v for k,v in original.items()},
                                    **{"new_"+k:v for k,v in replacement.items()}))
            if move["action_type"] == "DISCARD":
                own.update(actual_loss(state, move))
            info = world.advance(engine, state, seat, move)
            if changes and turn in changes:
                assert info == changes[turn]["effects"]
            own["miss"] += int(info["misfire"])
        score, end = world.outcome(engine, state)
        assert score == expected
        stats = dict(score=score, own_miss=own["miss"], own_last=own["last"],
                     own_live=own["live"], own_playable=own["playable"],
                     team_miss=state.misfires, team_critical=state.critical_discards, end=end)
    assert len(reports) == len(changes or {})
    return stats, reports


def main():
    games, actions = [], []
    for name, rows in (("development", previous.dev()), ("pilot", previous.pilot())):
        traces = d.read(HERE/(name+"_traces.json"))
        scored = {g["pair"]: g for g in table(HERE/(name+".csv")) if g["game"] == "hanabi"}
        changes = d.read(HERE/(name+"_changes.json"))["rows"]
        assert set(scored) == {r["pair"] for r in rows if r["game"] == "hanabi"}
        for r in rows:
            if r["game"] != "hanabi":
                continue
            k = r["pair"]
            g = scored[k]
            changed = {t["turn"]:t for t in changes if t["pair"] == k}
            assert len(changed) == int(g["changes"]) and not int(g["invalid"])
            if changed:
                first = min(changed)-1
                assert r["prior"][:first] == traces[k][:first]
                assert r["prior"][first] == changed[first+1]["base"]
            else:
                assert r["prior"] == traces[k]
            original, _ = play(r, r["prior"], r["base"])
            revised, audit = play(r, traces[k], float(g["score"]), changed)
            assert revised["end"] == g["end"]
            games.append(dict(item=g["item"], batch=r["batch"], changes=len(changed),
                              **{"old_"+k:v for k,v in original.items()},
                              **{"new_"+k:v for k,v in revised.items()}))
            actions.extend(audit)
            print(g["item"], len(audit), original["score"], revised["score"], flush=True)
    assert len(games) == 11 and len(actions) == 23
    save_table(HERE/"discard_audit.csv", actions)
    save_table(HERE/"outcome_audit.csv", games)


if __name__ == "__main__":
    main()
