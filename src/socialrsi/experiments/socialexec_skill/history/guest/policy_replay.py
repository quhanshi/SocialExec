"""Pair two outputs on one observed prefix. Never simulate the next state or another player."""
from loop_events import applicable, same

SIDES = ("old", "new")


def compare(x, actual, y, old, new):
    game = x["game"]
    rows = dict(old=old, new=new)
    status = {k: r["status"] for k, r in rows.items()}
    # A review is a request for a human/model decision, not an executable recommendation.
    ready = all(v not in ("review", "invalid") for v in status.values())
    different = ready and not same(old["move"], new["move"])
    points = error = None
    if ready and y is not None:
        if game == "rhs":
            role = x["state"]["role"]
            if role not in ("seeker", "hider") or y not in (0, 1):
                raise ValueError("unknown role or event")
            # The moves are simultaneous. Hold the recorded prefix fixed for THIS round only.
            points = {k: 1 if ((r["move"]["action"] == y) == (role == "seeker")) else -1
                      for k, r in rows.items()}
        if all(applicable(game, r["move"], actual) for r in rows.values()):
            error = {k: (r["p"] - y) ** 2 for k, r in rows.items()}
    return dict(ready=ready, different=different, points=points, error=error, status=status)


def summarize(rows):
    payoff = [r["points"] for r in rows if r["points"] is not None]
    changes = [r["points"] for r in rows if r["different"] and r["points"] is not None]
    errors = [r["error"] for r in rows if r["error"] is not None]
    return dict(
        turns=len(rows), action_pairs=sum(r["ready"] for r in rows),
        different=sum(r["different"] for r in rows), score_pairs=len(payoff),
        net={k: sum(v[k] for v in payoff) for k in SIDES} if payoff else None,
        wins_on_changes={k: sum(v[k] == 1 for v in changes) for k in SIDES} if changes else None,
        forecast_pairs=len(errors),
        brier={k: round(sum(v[k] for v in errors) / len(errors), 6) for k in SIDES} if errors else None,
        **{status: {k: sum(r["status"][k] == status for r in rows) for k in SIDES}
           for status in ("invalid", "review", "delegate")},
    )


def receipt(rows):
    return {"all": summarize(rows), "last8": summarize(rows[-8:])}


def replay(frames, active, draft, evaluate):
    # evaluate is the same guest-only runner used for real moves, including base fallback,
    # card rank conversion, strict legality checks, per-call copies and instruction bounds.
    rows = []
    for x, actual, y in frames:
        old = evaluate(x, active)
        new = evaluate(x, draft)
        rows.append(compare(x, actual, y, old, new))
    return receipt(rows)
