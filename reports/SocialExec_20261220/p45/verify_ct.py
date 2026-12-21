"""Offline check of which public replies can appear before another CT decision."""
import json

from reports.SocialExec_20261220.p43.run import ROOT, check, p, read, window
from socialrsi.workspace import branches


def verify(case):
    label = window.CASES[case]
    m = read(window.folder(case) / "frozen_manifest.json")
    pref = p.load_prefix(label, ROOT / "runs", m["upstream"], prior_views=True)
    check(pref.metadata() == m["extra"]["cases"][label], "opening changed")
    seat = pref.visible.view.seat_name
    with p.replay(pref.source, pref.history) as (adapter, state):
        check(not adapter.is_terminal(state) and seat == adapter.evaluated_seat(state)
              and pref.visible.view.extra_visible["can_accept"], "not an open negotiation")
        moves = adapter.workspace_moves(state, seat)
        check(all(x["action"] == "propose" for x in moves), "unexpected terminal reply")
        # Only the action type and decision cursor are needed to recover visible counts.
        table = dict(benchmark="ct", cursor=len(moves), rows=[dict(action={"action": "propose"}, terminal=False)])
        table["history"] = branches.history(table, seat, moves)
        check(not branches.stress(table), "live responses should not estimate terminal probabilities")
    for kind in ("accept", "withdraw"):
        with p.replay(pref.source, pref.history) as (adapter, state):
            action, err, _ = adapter.parse_action(state, seat, json.dumps({"action": kind}))
            check(action is not None, err)
            adapter.execute_action(state, action)
            check(adapter.is_terminal(state) and adapter.workspace_moves(state, seat)[-1]["action"] == kind,
                  "did not terminate with " + kind)
    print(case, len(moves), "public moves,", sum(h["n"] for h in table["history"]),
          "past replies. Both accept and withdraw terminate.")


if __name__ == "__main__":
    for name in ("b32", "b45"):
        verify(name)
