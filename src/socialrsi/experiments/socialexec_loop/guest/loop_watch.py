"""The watcher only sees forecasts committed before the revealed public response."""
from loop_events import applicable, outcome


def summarize(rows, col):
    data = [(r[col], r["y"]) for r in rows if r["paired"]]
    if not data:
        return None
    return {"n": len(data), "brier": round(sum((p - y)**2 for p, y in data) / len(data), 6),
            "hits": sum((p > .5) == y for p, y in data if p != .5),
            "directional": sum(p != .5 for p, _ in data)}


class Watch:
    def __init__(self, benchmark):
        self.b = benchmark
        self.automatic = self.streak = 0
        self.pending = None
        self.rows = []

    def start_window(self, changed=False):
        self.automatic = self.streak = 0
        if changed:
            self.rows.clear()

    def commit(self, turn, active, previous, move, auto):
        if self.pending:
            raise ValueError("unsettled turn")
        self.pending = turn, active, previous, move, auto
        if auto:
            self.automatic += 1

    def settle(self, feedback):
        t, active, previous, move, auto = self.pending
        self.pending = None
        y = outcome(self.b, feedback)

        def scoreable(candidate):
            if (candidate and candidate["status"] != "invalid" and
                    applicable(self.b, candidate["move"], move) and y is not None):
                return candidate["p"]
            return None

        a, p = scoreable(active), scoreable(previous)
        miss = None if a in (None, .5) else (a > .5) != y
        self.streak = self.streak + 1 if auto and miss else 0
        row = dict(turn=t, auto=auto, y=y, active=a, previous=p, paired=a is not None and p is not None,
                   miss=miss, streak=self.streak, automatic=self.automatic)
        self.rows.append(row)
        return row

    def due(self):
        causes = []
        if self.streak >= 2:
            causes.append("two_misses")
        if self.automatic >= 8:
            causes.append("eight_auto")
        return causes

    def receipt(self):
        return dict(automatic=self.automatic, streak=self.streak,
                    active=summarize(self.rows, "active"), previous=summarize(self.rows, "previous"),
                    recent=[[r["turn"], r["active"], r["previous"], r["y"]] for r in self.rows[-8:]])
