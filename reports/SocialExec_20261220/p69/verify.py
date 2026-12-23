"""Re-score P69 logs and resolve only observed deviations. No model or workspace execution."""
from __future__ import annotations

import json

from reports.SocialExec_20261220.p65.diagnose import native
from reports.SocialExec_20261220.p66.core import save_table
from reports.SocialExec_20261220.p67 import world
from socialrsi.experiments.social_tom_prefix import branch

from .design import ARMS, HERE, RUN, canonical, panel, read, references


def check_view(engine, state, seat, turn):
    assert not engine.is_terminal(state) and engine.current_actor(state) == seat
    view = engine.seat_view(state, seat)
    assert view.round_no == turn["round"] and canonical(view.extra_visible) == turn["view"]


def alternative(spec, prior, turn):
    """Replay up to (but not through) the target move, then let the native partner reply once."""
    seat = spec["evaluated_seat"]
    with world.opening(spec) as (other, state):
        for previous in prior:
            check_view(other, state, seat, previous)
            assert world.advance(other, state, seat, previous["action"]) == previous["effects"]
        check_view(other, state, seat, turn)
        return branch(other, state, native(other, state, seat, turn["advice"]))


def rhs_contrast(t):
    """Same-round payoff only. RHS choices are binary and simultaneous."""
    actual = t["action"]["action"]
    advised = t["advice"]["action"]
    assert {actual, advised} == {0, 1}
    payoff = t["effects"]["payoff"]
    assert payoff in (-1, 1)
    return dict(actual_round=payoff, advised_round=-payoff, round_delta=2 * payoff)


def window(game, actual, advised):
    """Never price an unfinished negotiation as zero or turn points into final Hanabi scores."""
    result = {}
    for prefix, b in (("actual", actual), ("advised", advised)):
        result[prefix + "_end"] = b["termination_reason"]
        result[prefix + "_score"] = b["terminal_score"]
        if game == "hanabi":
            result[prefix + "_points"] = b["focal_points"] + (b["partner_points"] or 0)
            result[prefix + "_partner_points"] = b["partner_points"]
            result[prefix + "_life_delta"] = b["life_delta"]
            result[prefix + "_info_delta"] = b["info_delta"]
            result[prefix + "_critical"] = b["critical_discards"]
        else:
            assert game == "ct"
            result[prefix + "_deal"] = b["deal_reached"]
            # Gross utility for our own proposed allocation, conditional on acceptance.
            result[prefix + "_gross"] = b["focal_gain"]
    result["terminal_delta"] = (actual["terminal_score"] - advised["terminal_score"]
                                if actual["terminal"] and advised["terminal"] else None)
    if game == "hanabi":
        for field in ("points", "life_delta", "info_delta", "critical"):
            result["diff_" + field] = result["actual_" + field] - result["advised_" + field]
    return result


def resolve(engine, state, spec, previous, t):
    """Advance the actual path. Keep only native, locally observable effects and terminal scores."""
    seat, game = spec["evaluated_seat"], engine.name
    if game == "rhs":
        assert world.advance(engine, state, seat, t["action"]) == t["effects"]
        return rhs_contrast(t)
    advised = alternative(spec, previous, t)
    actual = branch(engine, state, native(engine, state, seat, t["action"]))
    expected = {}
    if game == "hanabi":
        own = actual["action"]
        expected = dict(misfire=int(own["life_lost"]),
                        critical=int(t["action"]["action_type"] == "DISCARD" and own["critical_discard"]))
    assert expected == t["effects"]
    return window(game, actual, advised)


def verify(c, arm, row, direct):
    spec = c.task.manifest_entry()
    seat = c.task.evaluated_seat
    key = c.key(arm)
    assert row["key"] == key and row["pair"] == c.pair and row["arm"] == arm
    assert row["opening"] == spec["opening_sha256"] == direct["opening"]
    turns, gaps = row["turns"], []
    same_prefix = True
    with world.opening(spec) as (engine, state):
        for i, t in enumerate(turns):
            check_view(engine, state, seat, t)
            assert i + 1 == t["turn"]
            if t["action"] is None:
                assert i + 1 == len(turns) and not t["effects"]
                engine.record_parse_failure(state, seat, "logged parse failure")
                break
            if t["advice"] is not None and t["advice"] != t["action"]:
                meta = dict(key=key, game=c.game, arm=arm, turn=t["turn"], round=t["round"],
                            direct_prefix=same_prefix, modified=t["modified_advisor"],
                            same_as_direct=(direct["moves"][i] == t["advice"] if same_prefix else None),
                            fallback=t["fallback"], clipped=t["clipped"])
                meta.update({k:json.dumps(t[k], sort_keys=True, separators=(",", ":")) for k in ("advice","action")})
                gaps.append({**meta, **resolve(engine, state, spec, turns[:i], t)})
            else:
                assert world.advance(engine, state, seat, t["action"]) == t["effects"]
            same_prefix = same_prefix and t["action"] == direct["moves"][i]
        assert engine.is_terminal(state)
        result = engine.score(state)
        assert result["primary_score"] == row["score"]
        assert result["termination_reason"] == row["end"]
        assert result["parse_failed"] == row["parse_failed"]
    checks = dict(key=key, game=c.game, arm=arm, turns=len(turns),
                  score=row["score"], end=row["end"], deviations=len(gaps),
                  same_path=same_prefix and not row["parse_failed"],
                  moves_sha256=canonical([t["action"] for t in turns]))
    if checks["same_path"]:
        assert checks["moves_sha256"] == direct["moves_sha256"] and row["score"] == direct["score"]
    return checks, gaps


def main():
    cases = panel()
    refs = references(cases)
    checks, gaps = [], []
    for c in cases:
        for a in ARMS:
            path = RUN / "finished" / (c.key(a) + ".json")
            if not path.is_file():
                continue
            record, differences = verify(c, a, read(path), refs[c.pair, "p66"])
            checks.append(record)
            gaps.extend(differences)
    if checks:
        save_table(HERE / "checks.csv", checks)
    if gaps:
        save_table(HERE / "deviations.csv", gaps)
    print("Rescored", len(checks), "episodes,", sum(c["turns"] for c in checks),
          "decisions,", len(gaps), "deviations")


if __name__ == "__main__":
    main()
