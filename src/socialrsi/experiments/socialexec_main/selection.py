"""Screen on disjoint development episodes. Never pass evaluation logs to the author."""
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from statistics import mean

from .author import policy_api, REPAIR, LABELS, docs, messages, program
from .budget import ROOT, INPUT_BYTES, requests
from .episode import run
from .native import AFTER_MOVE, TASKS, FILES, OUT, dump, sha, read, require, save, opening, prompt, games, screen
from .policy import Policy, PolicyFailure, validate


def first_frames(game, cases):
    """A short, shared, seat-visible development history for behavior checks."""
    dest = ROOT/"probes"/(game+".json")
    if dest.is_file():
        return json.loads(dest.read_bytes())
    frames = []
    base = read(ROOT/"author"/game/"prior")
    with Policy(game, base, after_move=AFTER_MOVE[game]) as p:
        for k, r in cases.items():
            if r["benchmark"] != game:
                continue
            seat = r["evaluated_seat"]
            with opening(r) as (env, state):
                t = 0
                while not env.is_terminal(state) and len(frames) < 10:
                    t += 1
                    obs = prompt.observation(env, state, seat, t)
                    if t == 1:
                        initial = obs["state"]
                    frames.append(dict(initial=initial, obs=obs))
                    advice = p.propose(initial, obs)
                    games.advance(env, state, seat, advice["move"])
            if len(frames) >= 10:
                break
    require(frames, "no probe observations")
    save(dest, frames)
    return frames


def test(game, files, frames):
    stats = dict(n=0, fallback=0, reversed=0, different=0, forecast=0, alerts=0)
    try:
        validate(files)
        with Policy(game, files, after_move=AFTER_MOVE[game]) as p:
            p.selftest()
            for item in frames:
                x = p.propose(**item)
                alert = p.check(item["obs"]["state"], x["move"])
                stats["n"] += 1
                stats["alerts"] += bool(alert)
                stats["forecast"] += x["p"] is not None
                stats["fallback"] += x["fallback"]
                if game != "ct":
                    y = p.propose(**item, reverse=True)
                    stats["reversed"] += 1
                    stats["different"] += y["move"] != x["move"]
            if stats["fallback"] == stats["n"] or stats["different"] == stats["n"]:
                raise PolicyFailure("all decisions used fallback or followed candidate order; verify computations")
    except (ValueError, SyntaxError, TypeError, KeyError, RecursionError, AttributeError) as e:
        return dict(stats, valid=False, issue=str(e)[-320:])
    return dict(stats, valid=True)


def inspect(item, frames, ask):
    g, label = item
    key = g+"/"+label
    folder = ROOT/"checked"/key
    if (folder/"audit.json").exists():
        prev = json.loads((folder/"audit.json").read_bytes())
        if prev["valid"] or len(prev.get("attempts", [])) != 1:
            return prev
        folder = ROOT/"repaired"/key
        if (folder/"audit.json").exists():
            return json.loads((folder/"audit.json").read_bytes())
    origin = ROOT/"author"/key
    if not json.loads((origin/"complete.json").read_bytes())["valid"]:
        info = dict(valid=False, issue="author format")
    else:
        current = read(origin)
        attempts = [test(g, current, frames)]
        for i in range(2):
            if attempts[-1]["valid"] or ask is None:
                break
            data = {**docs(g), **current, "visible_checks": attempts[-1]}
            if attempts[-1].get("n", 0) and attempts[-1]["n"] < len(frames):
                data["visible_input"] = frames[attempts[-1]["n"]]["obs"]
            try:
                msg = messages(policy_api(g)+"\n"+REPAIR, data)
                from socialrsi.experiments.socialexec_loop import gateway
                gateway.wire(msg, 3, byte_limit=INPUT_BYTES)
            except RuntimeError:
                data.pop("visible_input", None)
                msg = messages(policy_api(g)+"\n"+REPAIR, data)
                try:
                    gateway.wire(msg, 3, byte_limit=INPUT_BYTES)
                except RuntimeError:
                    break
            raw = ask("repair/"+key, i, msg)
            try:
                patched = program("edit", raw, current)
                validate(patched)
                current = patched
                report = test(g, current, frames)
            except (ValueError, KeyError, SyntaxError, AttributeError, TypeError, RecursionError, RuntimeError) as e:
                report = dict(valid=False, issue="patch: "+str(e)[-220:])
            attempts.append(report)
        info = dict(valid=attempts[-1]["valid"], attempts=attempts, digest=sha(dump(current)))
        if info["valid"]:
            for name, text in current.items():
                save(folder/name, text)
    save(folder/"audit.json", info)
    print("probe", key, info["valid"], flush=True)
    return info


def probes(route, workers):
    cases = screen()
    with ThreadPoolExecutor(3) as pool:
        examples = dict(zip(TASKS, pool.map(lambda g: first_frames(g, cases), TASKS)))
    with requests(route) as (ask, _, _), ThreadPoolExecutor(workers) as pool:
        jobs = [pool.submit(inspect, (g, label), examples[g], ask if route else None)
                for label in LABELS for g in TASKS]
        return sum(f.result()["valid"] for f in as_completed(jobs))


def evaluate(item):
    k, r, label, files = item
    dest = ROOT/"screen"/r["benchmark"]/label/(k+".json")
    if dest.exists():
        result = json.loads(dest.read_bytes())
    else:
        try:
            result = run(r, files, audit=True)
        except PolicyFailure as exc:
            result = dict(score=None, initial=sha(dump(files)), error=str(exc)[-200:], pair=r["pair_key"])
        save(dest, result)
    require(result["initial"] == sha(dump(files)) and result["pair"] == r["pair_key"], "screen drift")
    return result["score"]


def select(workers):
    cases = screen()
    for g in TASKS:
        candidates, scores = {}, {}
        for label in LABELS:
            folder = ROOT/"checked"/g/label
            if (ROOT/"repaired"/g/label/"audit.json").is_file():
                folder = ROOT/"repaired"/g/label
            if (ROOT/"rechecked"/g/label/"audit.json").is_file():
                folder = ROOT/"rechecked"/g/label
            audit = json.loads((folder/"audit.json").read_bytes())
            if audit["valid"]:
                candidates[label] = read(folder)
                require(sha(dump(candidates[label])) == audit["digest"], "candidate drift")
        with ThreadPoolExecutor(workers) as pool:
            jobs = {pool.submit(evaluate, (k, r, label, f)): (label, k)
                    for k, r in cases.items() if r["benchmark"] == g for label, f in candidates.items()}
            for n, j in enumerate(as_completed(jobs), 1):
                label, k = jobs[j]
                scores.setdefault(label, {})[k] = j.result()
                if n % 12 == 0:
                    print(g, "screen", n, len(jobs), flush=True)
        means = {label: mean(v.values()) for label, v in scores.items() if len(v) == 12 and None not in v.values()}
        require(means, "no eligible program for " + g)
        best = min(means, key=lambda k: (-means[k], k != "prior", k))
        dest = OUT/"frozen"/g
        for fn, value in {**docs(g), **candidates[best]}.items():
            save(dest/fn, value)
        save(OUT/"screen"/(g+".json"), dict(winner=best, means=means, scores=scores,
            conditions={k: r["pair_key"] for k, r in cases.items() if r["benchmark"] == g},
            hashes={k: sha(dump(v)) for k, v in candidates.items()}))
        print(g, best, means, flush=True)
