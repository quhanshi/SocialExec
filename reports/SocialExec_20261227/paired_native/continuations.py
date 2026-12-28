"""Offline only. Attribute the paired gap using the same frozen policy after each choice."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from .native import (RUN, Policy, decision, dump, freeze, games, opening, panel, plan, prompt,
                     require, sha)
from .run import selected
from .billing import GW, ledger
from .summarize import write


def trace(key, row, social):
    """V(t) follows the online prefix through turn t and the frozen program thereafter.

    V(t)-V(t-1) compares two actions at the same observed state. Equal actions have
    zero contribution. Compute only the next divergent prefix on each native replay.
    """
    base = json.loads((RUN/"pure"/(key+".json")).read_bytes())
    steps = social["turns"]
    name, seat = row["benchmark"], row["evaluated_seat"]
    files = selected(name)
    require(base["pair"] == social["pair"] == row["pair_key"], "different pair")
    require(base["initial"] == social["initial"] == sha(files["rules.py"]), "different policy")
    require(all(s["version"] == s["version_before"] == social["initial"][:16] for s in steps),
            "program changed during play")
    path = RUN/"continuations"/(key+".json")
    tag = sha(dump([social, base, files]))
    if path.exists():
        cached = json.loads(path.read_bytes())
        require(cached["inputs"] == tag, "stale continuation")
        return cached["rows"]

    rows = []
    prefix = 0
    with Policy(files) as policy:
        while True:
            fork = None
            with opening(row) as (game, state):
                t = 0
                while not game.is_terminal(state):
                    t += 1
                    require(t <= 100 and game.current_actor(state) == seat, "bad turn")
                    obs = prompt.observation(game, state, seat, t)
                    if t == 1:
                        initial = obs["state"]
                    if fork is None:
                        require(t <= len(steps), "longer than actual game")
                        step = steps[t-1]
                        require(sha(dump(obs)) == step["visible_sha"], "wrong prefix")
                    if t <= prefix:
                        move = step["move"]
                    else:
                        move = policy.compute(obs, initial)
                        if fork is None:
                            advice = step["suggestion"]
                            require(advice is None or move == advice, "different advice")
                            if move != step["move"]:
                                fork = dict(key=key, game=name, turn=t, advice_shown=int(advice is not None),
                                            program_move=dump(move), model_move=dump(step["move"]))
                    require(decision.legal(name, obs["state"], move), "illegal continuation")
                    games.advance(game, state, seat, move)
                result = game.score(state)
                score = result["primary_score"]
                require(score is not None and not result.get("parse_failed"), "invalid end")
                if not prefix:
                    require(score == base["score"] and t == len(base["turns"]) and
                            result["termination_reason"] == base["termination"], "wrong program endpoint")
                else:
                    rows[-1].update(model_then_program=score, delta=score-rows[-1]["program_then_program"])
                if not fork:
                    require(t == len(steps) and score == social["score"] and
                            result["termination_reason"] == social["termination"], "wrong social endpoint")
                    break
                fork["program_then_program"] = score
                rows.append(fork)
                prefix = fork["turn"]
    require(sum(r["delta"] for r in rows) == social["score"]-base["score"], "sum mismatch")
    freeze(path, dict(inputs=tag, rows=rows))
    print(key, len(rows), "differences, total", sum(r["delta"] for r in rows), flush=True)
    return rows


def main():
    plan.check_images()
    panel_rows = panel()
    todo = []
    with closing(ledger.open_db(GW, True)) as db:
        for key, row in panel_rows.items():
            receipt = RUN/"verified"/(key+".json")
            if not receipt.exists():
                continue
            payload = db.execute("SELECT payload FROM done WHERE scenario=?", (key,)).fetchone()[0]
            require(sha(payload) == json.loads(receipt.read_bytes())["hash"], "verification")
            todo.append((key, row, json.loads(payload)))
    with ThreadPoolExecutor(6) as pool:
        cases = list(pool.map(lambda args: trace(*args), todo))
    rows = [r for group in cases for r in group]
    if len(cases) == len(panel_rows):
        # Describe actual decisions using only the view that was sent and public feedback.
        episodes = {key: social for key, _, social in todo}
        with closing(ledger.open_db(GW, True)) as db:
            for r in rows:
                r.update(lives_before=None, misfire=None)
                if r["game"] != "hanabi":
                    continue
                step = episodes[r["key"]]["turns"][r["turn"]-1]
                text = db.execute("SELECT body FROM req WHERE state='ok' AND scenario=? AND turn=?",
                                  ("online/"+r["key"]+"/1", r["turn"])).fetchone()[0]
                msg = json.loads(text)["messages"]
                require(sha(dump(msg)) == step["attempts"][0]["prompt"], "different first request")
                r.update(lives_before=json.loads(msg[1]["content"])["view"]["life_tokens"],
                         misfire=int(bool(step["feedback"][0].get("misfire"))))
        write("continuations.csv", rows)
    print("verified episodes", len(cases), "different moves", len(rows))


if __name__ == "__main__":
    main()
