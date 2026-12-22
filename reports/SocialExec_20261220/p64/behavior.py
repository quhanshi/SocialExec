"""Replay recorded choices only. Expose RHS forecasts without changing any sampled action."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, nullcontext
import json

from reports.SocialExec_20261220.p62.verify import evidence, opening, p, native_action
from socialrsi.agents.social_tom.baseline_specs import FrozenProgram
from socialrsi.agents.social_tom.local_baselines import FrozenRunner, r18_suggestion
from socialrsi.experiments.social_tom_suite import _docker_image_id

from .audit import HERE, cases, digest, read, save_csv


def instrument(row):
    """Expose locals only at the final return site. Never score the instrumented version."""
    key = row["key"]
    original = FrozenProgram.read(HERE/"programs"/(key+".json"), "rhs")
    assert row["program_sha256"] == original.sha256
    p1, own = {
        "rhs-01": ("p_comb", "my_p1"),
        "rhs-02": ("p", "q1"),
        "rhs-03": ("p_next", "choose_best_prob if best_action else 1-choose_best_prob"),
    }[key]
    head, sep, tail = original.source.rpartition('return {"action": action}')
    assert sep and not tail.strip()
    text = head + 'return dict(action=action, forecast=' + p1 + ', own_p1=' + own + ')' + tail
    return FrozenProgram("rhs", text, digest(text))


def replay(job):
    task, trace, script = job
    seat, game = trace["seat"], trace["game"]
    if script:
        moves = [m["expected"] for m in trace["fixed"]]
        score = trace["script_score"]
        key = stage = "R18Script"
    else:
        moves = [m["move"] for m in trace["moves"]]
        score = trace["score"]
        key, stage = trace["key"], trace["stage"]
    if game == "rhs" and not script:
        probe = instrument(trace)
        guest = closing(FrozenRunner(probe, trace["actor_seed"], trace["image"], None))
    else:
        guest = nullcontext()
    data = []
    with guest as runner, opening(task) as (engine, state):
        for turn, payload in enumerate(moves, 1):
            assert engine.current_actor(state) == seat
            if script:
                assert payload == r18_suggestion(engine, state, seat, turn)
            meta = dict(stage=stage, key=key, pair=trace["pair"], item=trace["item"],
                        seat=seat, other=trace["other"], decision=turn)
            if game == "rhs":
                view = engine.seat_view(state, seat).extra_visible
                if runner:
                    reply, log = runner.act(view)
                    assert reply and reply["action"] == payload["action"], (meta, log)
                else:
                    reply = {}
                engine.execute_action(state, native_action(engine, state, seat, payload))
                obs = state.history[-1]
                bit, target = payload["action"], obs["opp_choice"]
                best = target ^ int(seat == "hider")
                assert obs["eval_payoff"] == (1 if bit == best else -1)
                if turn > 1 and trace["other"] == "WSLS":
                    assert best == 1-view["history"][-1]["my_choice"]
                q = reply.get("forecast", 0.5) if runner else None
                own = reply.get("own_p1", 0.5) if runner else None
                guess = None if q in (0.5, None) else int(q > 0.5)
                info = dict(action=bit, opponent=target, payoff=obs["eval_payoff"],
                            forecast_p1=q, action_p1=own, forecast_mode=guess,
                            mode_correct=None if guess is None else int(guess == target),
                            followed_mode=None if guess is None else int(bit == (guess ^ int(seat == "hider"))),
                            mode_missed_win=int(guess == target and bit != best),
                            probe_sha256=probe.sha256 if runner else None)
            else:
                info = evidence(engine, state, seat, {"turn_idx":turn}, payload, "recorded")
                outcome = p.branch(engine, state, native_action(engine, state, seat, payload))
                if game == "ct":
                    info.update(resolved=outcome["action"]["outcome"],
                                reply=(outcome["reply"] or {}).get("outcome"))
                else:
                    info.update(lost_life=outcome["action"]["life_lost"],
                                critical_loss=outcome["action"]["critical_discard"])
            data.append(dict(**meta, **info))
        assert engine.is_terminal(state) and engine.score(state)["primary_score"] == score
    return data


def main():
    rows = [json.loads(line) for line in (HERE/"traces.jsonl").read_bytes().splitlines()]
    image, = {r["image"] for r in rows}
    assert _docker_image_id(image) == image
    tasks = {t["pair_key"]: t for game in ("rhs", "ct", "hanabi") for t, _ in cases(game)}
    scripts, jobs = {}, []
    for r in rows:
        if r["score"] is None:
            continue
        t = tasks[r["pair"]]
        assert r["opening"] == t["opening_sha256"]
        assert read(HERE/r["stage"]/(r["key"]+".json"))["sha256"] == r["program_sha256"]
        existing = scripts.setdefault(r["pair"], r)
        assert [f["expected"] for f in r["fixed"]] == [f["expected"] for f in existing["fixed"]]
        jobs.append((t, r, False))
    assert len(scripts) == len(tasks) == 18
    jobs.extend((tasks[key], r, True) for key, r in scripts.items())
    with ThreadPoolExecutor(max_workers=2) as pool:
        for game in ("rhs", "ct", "hanabi"):
            targets = [j for j in jobs if j[0]["benchmark"] == game]
            details = [d for batch in pool.map(replay, targets) for d in batch]
            save_csv(game+"_replay.csv", details)
            print(game, len(targets), "verified traces,", len(details), "decisions", flush=True)


if __name__ == "__main__":
    main()
