"""Seat-local counterfactual checks. No imports of the engine, roles, policy, or run logs."""
from itertools import combinations


METHOD = (
    "Check all six possible evil pairs excluding yourself. A failed quest must have included evil. "
    "Also test this BEHAVIORAL HYPOTHESIS, not a game rule: evil always sabotages as a side, "
    "both evil players approve exactly the teams containing evil, Merlin approves exactly clean teams. "
    "An evil leader includes themselves and no other evil; Merlin proposes a clean team including Merlin. "
    "Do not constrain the other Servant's behavior. Try both possible Merlins for each pair, "
    "keeping a pair if at least one assignment fits the entire public log. If exactly one pair fits, "
    "consider its complement for a clean three-player team. If several fit, use your own judgment."
)


def analyze(seat, public_log):
    """A hypothesis is feasible iff a single fixed Merlin satisfies ALL observations."""
    players = set(range(5))
    hard, compatible, vote_only = [], [], []
    for a,b in combinations(sorted(players-{seat}), 2):
        bad = {a,b}
        good = sorted(players-bad)
        if any(e["type"]=="quest_result" and not e["succeeded"] and bad.isdisjoint(e["team"])
               for e in public_log):
            continue
        hard.append(good)
        possible = set(good)-{seat}
        ok_quests = ok_leaders = True
        leaders = set(possible)
        for e in public_log:
            kind = e["type"]
            team = set(e["team"])
            dirty = bool(team & bad)
            if kind == "quest_result" and e["succeeded"] == dirty:
                ok_quests = False
            elif kind == "team_vote_result":
                votes = e["votes"]
                if votes[a] != dirty or votes[b] != dirty:
                    possible.clear()
                possible = {m for m in possible if votes[m] != dirty}
            elif kind == "team_proposal":
                leader = e["leader"]
                if leader in bad and team & bad != {leader}:
                    ok_leaders = False
                if dirty or leader not in team:
                    leaders.discard(leader)
        if possible:
            vote_only.append(good)
        if ok_leaders and ok_quests and possible & leaders:
            compatible.append(good)
    return dict(hard=sorted(hard), votes=sorted(vote_only), full=sorted(compatible))


def feedback(table):
    def display(teams):
        return " ".join("["+",".join(map(str,t))+"]" for t in teams) or "none"
    return ("Computed possible all-good teams (order is not a ranking). "
            f"Failures alone: {display(table['hard'])}. "
            f"Adding only the voting hypothesis: {display(table['votes'])}. "
            f"Full behavioral hypothesis: {display(table['full'])}. "
            "These inferences depend on assumptions, not privileged role information.")


if __name__ == "__main__":
    import json
    with open("context.json",encoding="utf-8") as src:
        context = json.load(src)
    print(feedback(analyze(context["evaluated_seat_id"], context["public_log"])))
