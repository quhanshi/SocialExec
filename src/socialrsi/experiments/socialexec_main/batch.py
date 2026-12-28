"""Paired campaign scheduler. Reads conditions, never baseline scores, during play."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import nullcontext
import json
import time

from socialrsi.workspace.policy_file import decode
from socialrsi.experiments.socialexec_loop import gateway, ledger
from .author import docs, messages
from .budget import ROOT, requests
from .episode import run
from .native import OUT, FILES, DOCS, read, dump, save, pair, require, plan, decision, sha
from .free import free_requests


def conditions():
    items = json.loads((OUT/"conditions.json").read_bytes())
    require(len(items) == len({r["pair_key"] for r in items.values()}) == 208
            and all(pair(r) == r["pair_key"] for r in items.values()), "condition drift")
    return items


def selected(game):
    folder = OUT/"frozen"/game
    data = read(folder)
    choice = json.loads((OUT/"screen"/(game+".json")).read_bytes())
    require(sha(dump(data)) == choice["hashes"][choice["winner"]] and read(folder, DOCS) == docs(game),
            "initial workspace changed")
    return data


def subset(key):
    return {"F":"extra", "R":"extra", "C":"boards", "S":"roles"}.get(key[0], "paired")


def free_case(key):
    # Allocate whole two-seat openings. Provider assignment does not depend on scores.
    # After sustained 429s, keep the three started openings per game on Sybil.
    return subset(key) == "extra" and (int(key[1:])-1)//2 in (0, 4, 8)


def choose(group, shard, ids=None):
    cases = conditions()
    if ids:
        require(set(ids) <= set(cases), "unknown condition")
        return {k: cases[k] for k in ids}
    def accept(k):
        if group != "all" and subset(k) != group:
            return False
        return shard == "all" or free_case(k) == (shard == "free")
    return {k: cases[k] for k in sorted(cases, key=lambda s: (0 if subset(s)=="paired" else 1,
            int(s[1:]) if s[0].isupper() else int(s[-2:]), s)) if accept(k)}


class Text:
    def __init__(self, game, ask):
        self.game, self.ask = game, ask
        self.rule = (docs(game)["rules.md"]+"\n"+decision.MOVE[game]+
            ' Maximize your final payoff. Use only the public rules and your visible information. '
            'Return a JSON object {"move": <one exact legal action object>, "basis":"brief reason"}.')
    def close(self):
        pass
    def settle(self, step):
        pass
    def decide(self, obs, initial, policy, turns):
        data = dict(view=obs["state"])
        if "round_history" not in obs["state"]:
            data["public_history"] = obs["history"]
        t = len(turns)+1
        for attempt in range(5):
            msg = messages(self.rule, data)
            raw = self.ask(t, attempt, msg)
            try:
                obj = decode(raw)
                if attempt == 4:
                    from .controller import recover_envelope
                    nested = recover_envelope(obj, self.game, obs["state"])
                    if nested is not obj:
                        return nested["move"], dict(basis=str(nested.get("basis", ""))[:240],
                                                    requests=attempt+1, recovered_envelope=True)
                if decision.legal(self.game, obs["state"], obj.get("move")):
                    return obj["move"], dict(basis=str(obj.get("basis", ""))[:240], requests=attempt+1)
            except (ValueError, RecursionError):
                pass
            data["issue"] = "Invalid action or JSON. " + decision.MOVE[self.game]
        raise ValueError("no valid text move")


def episode(arm, key, row, ask, *, progress=None):
    g = row["benchmark"]
    def call(turn, i, msg):
        require(0 <= i < 5, "turn request limit")
        return ask(f"{arm}/{key}/r{i}", turn, msg)
    if arm == "text":
        return run(row, agent=Text(g, call), progress=progress)
    files = selected(g)
    agent = None
    if arm != "program":
        from .controller import SocialExec
        agent = SocialExec(g, files, docs(g), call, mode="full" if arm=="recheck" else arm)
    return run(row, files, agent, progress=progress)


def schedule(arm, cases, route, workers, *, verify=False):
    plan.check_images()
    require(cases and 1 <= workers <= 16, "empty batch or invalid workers")
    dest = ROOT/"episodes"/arm
    online = arm != "program" and not verify
    require(not online or route in {"galaxy","second","pair","sybil"}, "select route")
    if online and route=="pair":
        require((arm=="scope" and set(cases)<=set(choose("extra","paid"))) or
                (arm=="recheck" and all(r["benchmark"]=="ct" for r in cases.values())),
                "follow-up only covers scope and CT")
    if online and arm in ("text","full","intent","scope"):
        require(all(free_case(k) == (route == "sybil") for k in cases),
                "Use --shard free for Sybil and --shard paid for the metered routes.")
    if online:
        cm = free_requests() if route == "sybil" else requests(route)
    elif verify and arm != "program":
        cm = requests()
    else:
        cm = nullcontext((None, lambda *_:None, None))
    todo = [k for k in cases if verify or not (dest/(k+".json")).exists()]
    if not todo:
        return dict(already_done=len(cases))
    print("start", arm, route, len(todo), "workers", workers, flush=True)
    with cm as (ask, store, meter):
        begin = time.monotonic()
        def one(key):
            row = cases[key]
            if meter and meter.stop:
                raise ledger.Halt(meter.stop)
            if not verify:
                time.sleep(max(0., begin + min(workers-1, todo.index(key))*.52 - time.monotonic()))
            target = dest/(key+".json")
            def progress(step):
                if not verify:
                    folder = ROOT/"progress"/arm
                    folder.mkdir(exist_ok=True, parents=True)
                    (folder/(key+".json")).write_text(dump(dict(turn=step["turn"], t=time.time(),
                            route=route, auto=step.get("auto"))),encoding="utf8")
            if verify:
                saved = json.loads(target.read_bytes())
                from .free import offline
                response = offline if saved["route"] == "sybil" else ask
                result = episode(arm, key, row, response)
                require(dump(result) == dump(saved["record"]), "replay differs " + key)
            else:
                result = episode(arm, key, row, ask, progress=progress)
                save(target, dict(route=route, record=result))
                store(arm+"/"+key, arm+"/"+row["benchmark"], dict(pair=result["pair"],
                      score=result["score"], digest=sha(dump(result))))
            return len(result["turns"])
        failed = []
        with ThreadPoolExecutor(workers) as pool:
            jobs = {pool.submit(one,k):k for k in todo}
            for i, f in enumerate(as_completed(jobs),1):
                try:
                    n = f.result()
                    print("complete", i, len(todo), arm, jobs[f], n, flush=True)
                except Exception as exc:
                    failed.append((jobs[f],type(exc).__name__))
                    if len(failed) <= 10:
                        print("failed", jobs[f], type(exc).__name__, str(exc)[:180], flush=True)
                    if isinstance(exc, ledger.Halt) or len(failed)>=6:
                        for other in jobs:
                            other.cancel()
                        break
        if failed:
            raise RuntimeError("incomplete, rerun to resume: "+str(failed[:10]))
    return dict(already_done=len(cases)-len(todo), completed=len(todo))
