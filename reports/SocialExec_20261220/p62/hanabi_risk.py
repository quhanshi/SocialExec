"""Post-game replay of uncertain plays against a low estimated loss discard at the same history."""
from __future__ import annotations

from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from reports.SocialExec_20261220.p60.verify import write
from socialrsi.agents.social_tom.deliberation.consequences import PlayHorizon
from socialrsi.experiments.social_review import native_action

from .hanabi_hints import games, restart
from .run import HERE, check, p, read


def ceiling(view, copies):
    """Reachable stack heights ignoring time, coordination, lives, and distribution of the remaining cards."""
    removed = Counter((c["color"], c["rank"]) for c in view["discard_pile"])
    return sum(next((r for r in range(top, len(copies)) if removed[color, r] >= copies[r]), len(copies))
               for color, top in view["fireworks"].items())


def lowest_discard(view, losses):
    slots = [m["card_index"] for m in view["legal_moves"] if m["action_type"] == "DISCARD"]
    return min(slots, key=lambda i: (losses[i], i), default=None)


def outcome(engine, state, seat, act, before, prefix):
    """Keep the immediate loss of ceiling separate from any loss on the subsequent partner action."""
    copies = before["rank_copies"]
    upper = ceiling(before, copies)
    start = sum(before["fireworks"].values())
    cursor = len(state.events)
    engine.execute_action(state, native_action(engine, state, seat, act))
    after = state.snapshot["player_views"][str(state.evaluated_seat_id)]
    drop = upper - ceiling(after, copies)
    gain = sum(after["fireworks"].values()) - start
    life = before["life_tokens"] - after["life_tokens"]
    check(drop >= 0 and (drop == 0 or state.events[cursor]["critical_discard"]),
          "Ceiling changed without loss of the last copy")
    if not engine.is_terminal(state):
        engine.advance_non_evaluated(state, None)
    end = state.snapshot["player_views"][str(state.evaluated_seat_id)]
    return {prefix + "_" + field: x for field,x in dict(own_point=gain, life_lost=life, drop=drop,
            combined_points=sum(end["fireworks"].values()) - start,
            combined_lives_lost=before["life_tokens"] - end["life_tokens"],
            combined_drop=upper - ceiling(end, copies), terminal=engine.is_terminal(state)).items()}


def replay(task):
    panel, root, row, _ = task
    trace, seat = read(root / row["trace"]), row["evaluated_seat"]
    acts = [t["audit"]["submitted_action"]["payload"] for t in trace["turns"]]
    results, alternatives = [], []
    engine = p.ADAPTERS["hanabi"]()
    base = engine.initialize(row, seed=row["env_seed"])

    def step(state, act):
        check(engine.current_actor(state) == seat, "Wrong actor")
        p.branch(engine, state, native_action(engine, state, seat, act))

    try:
        state = restart(engine, base, seat)
        for i, act in enumerate(acts):
            if act["action_type"] != "PLAY":
                step(state, act)
                continue
            view = engine.seat_view(state, seat).extra_visible
            evidence = PlayHorizon(view)
            slot = act["card_index"]
            check(ceiling(view, view["rank_copies"]) == sum(evidence.audit["ceiling"].values()),
                  "Visible ceiling mismatch")
            if evidence.probs[slot] == 1:
                step(state, act)
                continue
            alt = lowest_discard(view, evidence.loss)
            record = dict(panel=panel, item=row["item_id"], seat=seat, partner=row["other_roles"],
                          arm="A" if row["arm"] == "text_base" else "SD", decision=i+1, lives=view["life_tokens"],
                          tokens=view["information_tokens"], deck=view["deck_size"], played=slot,
                          play_probability=evidence.probs[slot], expected_drop=evidence.audit["lost_by_play_error"][slot],
                          discard=alt, discard_expected_drop=evidence.loss[alt] if alt is not None else None)
            cursor = len(state.events)
            record.update(outcome(engine, state, seat, act, view, "play"))
            if alt is not None:
                alternatives.append((i, cursor, record))
            results.append(record)
        check(state.events == trace["events"] and engine.is_terminal(state), "Original HLE trajectory changed")
        for i, cursor, record in alternatives:
            state = restart(engine, base, seat)
            for act in acts[:i]:
                step(state, act)
            check(state.events == trace["events"][:cursor], "Alternative prefix mismatch")
            view = engine.seat_view(state, seat).extra_visible
            alternative = dict(action_type="DISCARD", card_index=record["discard"])
            record.update(outcome(engine, state, seat, alternative, view, "discard"))
    finally:
        engine.close_state(base)
    return results


def main():
    with ThreadPoolExecutor(max_workers=2) as pool:
        rows = [r for group in pool.map(replay, games(False)) for r in group]
    keys = list(dict.fromkeys(k for r in rows for k in r))
    rows = sorted(({k:row.get(k) for k in keys} for row in rows),
                  key=lambda r:(r["panel"], r["arm"], r["item"], r["decision"]))
    write(HERE / "hanabi_risk.csv", rows)
    for panel in ("P61", "P62"):
        for arm in ("A", "SD"):
            group = [r for r in rows if r["panel"] == panel and r["arm"] == arm]
            compared = [r for r in group if r["discard"] is not None]
            print(panel, arm, len(group), "uncertain", len(compared), "compared",
                  {k:sum(r[k] for r in compared) for k in
                   ("play_own_point", "play_life_lost", "play_drop", "discard_drop",
                    "play_combined_points", "discard_combined_points")})


if __name__ == "__main__":
    main()
