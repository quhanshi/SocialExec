"""Four small, hand-filled examples. No model calls, external engines or writes."""
from .episode import Episode, Forecast, Plan, Question, Request
from .starter import Program
from ..parts import splice


class Clues(Program):
    """Keep private identities by position even when two visible cards look alike."""

    def seed(self, opening):
        return [chr(65 + i) for i in range(len(opening["hand"]))]

    def update(self, memory, event_id, visible):
        if memory is None or "removed" not in visible:
            return memory
        kept = splice(memory, visible["removed"], 1)
        if kept is None or not visible["draw"]:
            return kept
        return splice(kept, len(kept), 0, ["draw-" + event_id])

    def objects(self, c):
        if c.memory is None or len(c.memory) != len(c.view["hand"]):
            return None
        return dict(zip(c.memory, c.view["hand"]))

    def matches(self, obj, action):
        for field in ("color", "rank"):
            if field in action:
                return obj[field] == action[field]
        return False

    def condition(self, c, predicate, target):
        if self.objects(c) is None:
            return None
        if predicate == "left_or_marked":
            return target not in c.memory or c.memory.index(target) in c.view["marked"]
        if predicate == "can_hint":
            return c.view["tokens"] > 0

    def suggest(self, c, rows):
        choices = [row for row in rows if row.get("hits")]
        if choices:
            return min(choices, key=lambda row: len(row["hits"]))["action"]

    def selftest(self):
        assert self.update(["A", "B", "C"], "7", {"removed": 1, "draw": True}) == ["A", "C", "draw-7"]
        assert self.matches({"color": "Y", "rank": 5}, {"rank": 5})


def clues():
    # Abbreviated visible actions. No hidden card identity or scorer label enters the view.
    card = lambda color, rank: {"color": color, "rank": rank}
    hand = [card("B", 3), card("R", 1), card("Y", 5), card("G", 4), card("Y", 2)]
    yellow, five, play = {"color": "Y"}, {"rank": 5}, {"play": 0}
    question = Question("kept", "partner", "next visible partner action", ("no", "yes"), True)
    seat = Episode(Clues, [question], legal=lambda req, a: a in req.space)
    first = Request("d1", dict(hand=hand, marked=[0], tokens=0), [play])
    seat.preview(first, first.space)
    intent = Plan("p1", "protect the yellow five", "C", "recent unmarked discards came from the left",
                  "can_hint", "left_or_marked", (yellow, five), until=2)
    seat.submit("d1", play, plan=intent)
    seat.receipt("d1", play)
    seat.observe("e1", dict(removed=1, draw=True))

    hand = [hand[0], *hand[2:], card("R", 3)]
    second = Request("d2", dict(hand=hand, marked=[0], tokens=1), [yellow, five])
    report = seat.preview(second, second.space)
    assert report["check"]["status"] == "due"
    assert [r["hits"] for r in report["rows"]] == [{"C", "E"}, {"C"}]
    # Scripted actor explicitly chooses a different acceptable clue and retires p1.
    seat.submit("d2", yellow, plan=None, note="use the other approved clue",
                forecasts=(Forecast("kept", {"no": 0.2, "yes": 0.8}, yellow),))
    seat.receipt("d2", yellow)
    assert seat.audit("d2")["scores"][0]["status"] == "pending"
    seat.observe("e2", dict(removed=1, draw=True), {("d2", "kept"): "no"})
    seat.log.close("example_end")
    return seat


class Offers(Program):
    def predict(self, c, field, given):
        p = {3: 0.8, 6: 0.3}.get(given)
        if p is not None:
            return {"no": 1 - p, "yes": p}

    def value(self, c, field, action, outcome):
        return action if outcome == "yes" else 0

    def suggest(self, c, rows):
        valued = [r for r in rows if r["values"].get("accept") is not None]
        if valued:
            return max(valued, key=lambda r: r["values"]["accept"])["action"]


def offers():
    field = Question("accept", "partner", "first response to this offer", ("no", "yes"), True)
    seat = Episode(Offers, [field])
    report = seat.preview(Request("quote", {}, [3, 6]), [3, 6])
    assert report["suggestion"] == 3
    seat.submit("quote", 6)
    seat.receipt("quote", 6)
    seat.observe("answer", {"accepted": False}, {("quote", "accept"): "no"})
    seat.log.close("terminated")
    return seat


class Repeat(Program):
    probability_of_repeat = 0.75

    def update(self, memory, event_id, visible):
        return visible if "opponent" in visible else memory

    def predict(self, c, field, given):
        if "opponent" not in c.memory:
            return None
        p = self.probability_of_repeat
        return {c.memory["opponent"]: p, 1 - c.memory["opponent"]: 1 - p}

    def value(self, c, field, action, outcome):
        return 1 if action == outcome else -1

    def selftest(self):
        assert 0 <= self.probability_of_repeat <= 1


class Switch(Repeat):
    probability_of_repeat = 0.25


def revision():
    q = Question("opponent", "other player", "simultaneous reveal", (0, 1))
    seat = Episode(Repeat, [q])

    def play(i, choice, reply):
        key = str(i)
        seat.preview(Request(key, {"round": i}, [0, 1]), [0, 1])
        seat.submit(key, choice)
        seat.receipt(key, choice)
        seat.observe("round-" + key, {"opponent": reply}, {(key, "opponent"): reply})

    for i, y in enumerate([1, 0, 1, 0], 1):
        play(i, 0, y)
    seat.test_version("switch", Switch)
    comparison = seat.compare("initial", "switch", q.field)
    assert seat.active == "initial"
    seat.activate("switch")
    play(5, 1, 0)  # Fresh observation, unavailable to either historical replay.
    seat.activate("initial")  # A rollback does not rewrite the fifth choice.
    seat.log.close("example_end")
    return seat, comparison


class Valve(Program):
    def propose(self, c, limit):
        need = (c.view["target"] - c.view["level"]) / c.view["seconds"]
        return [min(c.space["max"], max(0.0, need))]

    def predict(self, c, field, given):
        return c.view["level"] + c.view["seconds"] * given


def water():
    seat = Episode(Valve, [Question("level", "meter", "next sample", conditional=True)])
    level = 0.15
    for key, seconds in (("a", 0.3), ("b", 0.9), ("c", 0.2)):
        req = Request(key, dict(level=level, target=0.75, seconds=seconds), {"max": 1.0})
        report = seat.preview(req)
        action = seat.submit(key, report["rows"][0]["action"])
        seat.receipt(key, action)
        level += (action - 0.02) * seconds  # Outflow belongs to the simulated world.
        seat.observe("read-" + key, {"level": level}, {(key, "level"): level})
    seat.log.close("time_limit")
    return level


if __name__ == "__main__":
    a = clues().audit("d2")
    print("花火  建议", a["advice"], "实际", a["applied"], "符合计划", a["applied_option"],
          "目标保留", a["scores"][0]["observed"])
    b = offers().audit("quote")
    print("谈判  两项预测", [s["status"] for s in b["scores"]], "实际报价的 Brier", b["scores"][1]["loss"])
    seat, stats = revision()
    print("重复捉迷藏  同一批历史", stats, "新规则第 5 轮 Brier", seat.audit("5")["scores"][0]["loss"])
    print("水箱  末次水位", round(water(), 3))
