"""Seat-local handoff. Call before acting, on the next public observation only.

All data lives in the caller's per-game JSON memory. No environment, evaluator,
payoff, hidden transition or game-specific action is available to this module.
"""
MODES = ("never", "miss", "three", "periodic")


def check(memory, *, turn, version, observed, prediction, mode="miss", applies=True):
    """Return a review receipt or None. An abstention is not a prediction error.

    observed is the reply to the previous turn, or None if it was not revealed.
    For an action-conditioned forecast, pass applies=False if a different action
    was taken. An edited version, a gap, or a handoff breaks the streak.
    """
    if mode not in MODES or type(turn) is not int or turn < 1 or not version:
        raise ValueError("Expected mode, turn and rule version")
    old = memory.get("watch", {})
    if old and old["turn"] >= turn:
        raise ValueError("Restore the pre-turn memory before re-running a turn")
    if (old.get("turn") != turn - 1 or old.get("version") != version
            or old.get("mode") != mode):
        old = {}
    pending = old.get("pending")
    comparable = applies and pending is not None and observed is not None
    miss = comparable and pending != observed
    streak = old.get("misses", 0) + 1 if miss else 0
    auto = old.get("auto", 0)
    stop = ((mode == "miss" and miss)
            or (mode == "three" and streak >= 3)
            or (mode == "periodic" and auto >= 8))
    memory["watch"] = dict(turn=turn, version=version, mode=mode,
                           pending=None if stop else prediction,
                           misses=0 if stop else streak, auto=0 if stop else auto + 1)
    if not stop:
        return None
    return dict(after=turn - 1, forecast=pending if comparable else None,
                revealed=observed if comparable else None, consecutive_misses=streak)
