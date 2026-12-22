"""Offline mechanism contrasts on the same registered games. No re-ranking or model calls."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from random import Random
from statistics import mean

from reports.SocialExec_20261220.p60.verify import write
from socialrsi.agents.social_tom.deliberation.coordination import Coordination

from .analyze import grouped, table
from .probe import assert_current, finish
from .run import HERE, SIZES, check


def direct(checks, view, index):
    if checks.kind == "reserve_concession":
        return dict(action="propose", offer=checks.audit["shown"][0]["holding"])
    return checks.suggestion


def price_cut(checks, view, index):
    if checks.kind == "resource_swap":
        meta = checks.meta
        firm = [r for r in checks.rows.values() if r["threshold"] is not None and not r["countered"]
                and (r["firm"] - 1)/meta["scenarios"] > r["threshold"]]
        row = max(firm, key=lambda r:(r["net"]-meta["decline"])*r["firm"],
                  default=checks.audit["shown"][0])
        return dict(action="propose", offer=row["holding"])
    return checks.suggestion


def no_recency(checks, view, index):
    # Keep the complete current card knowledge and final-turn logic. Remove only recent intent.
    if view["deck_size"] and checks.audit["touched"]:
        return Coordination(view, []).suggestion
    return checks.suggestion


def no_clue_premium(checks, view, index):
    # Change only the choice of discard slot after the discard decision is taken.
    if checks.kind == "restore_information":
        slot = min(range(len(checks.probs)),
                   key=lambda i:checks.loss[i]+.8*checks.probs[i]-.7*checks.audit["dead"][i])
        return dict(action_type="DISCARD", card_index=slot)
    return checks.suggestion


def mixed(checks, view, index, *, bits):
    return dict(action=bits[index]) if checks.kind == "anticipate_response" else checks.suggestion


def tapes():
    # Independent of environment seed, opening and role. Also test each bitwise complement.
    for k in range(4):
        rng = Random(k)
        bits = tuple(rng.randrange(2) for _ in range(50))
        yield bits
        yield tuple(1-b for b in bits)


def overrides(game):
    if game=="ct":
        return [("direct",0,direct), ("price_cut",0,price_cut)]
    if game=="hanabi":
        return [("no_recency",0,no_recency), ("no_clue_premium",0,no_clue_premium)]
    return [("lag_else_mix",i,partial(mixed,bits=bits)) for i,bits in enumerate(tapes())]


def contrast(batch,task,reference,variant):
    label, repeat, fn = variant
    check(reference["batch"] == batch, "Different opening")
    result = finish(task,contrast=fn)
    full = float(reference["score"])
    expected = float(reference["expected"]) if reference["expected"] else None
    return dict(batch=batch, pair=task["pair_key"], other=task["other_roles"], variant=label,
                repeat=repeat, full=full, reduced=result["score"], delta=full-result["score"],
                expected_delta=expected-result["expected"] if expected is not None else None)


def run(name):
    folder = HERE/name
    ref = {r["pair"]:r for r in table(folder/"script.csv")}
    rows = []
    for batch in SIZES:
        m = assert_current(name,batch)
        def one(args):
            task, variant = args
            original = ref[task["pair_key"]]
            check(original["policy"] == m["extra"]["policy_sha256"], "Different policy")
            return contrast(batch,task,original,variant)
        jobs = [(task,v) for v in overrides(batch.split("_")[1]) for task in m["tasks"]]
        with ThreadPoolExecutor(max_workers=3) as pool:
            rows.extend(pool.map(one,jobs))
        print("Contrasts",batch,len(jobs),flush=True)
    write(folder/"contrasts.csv",rows)
    stats = []
    for key,group in grouped(rows,["batch","variant"]):
        per_repeat = [mean(x["delta"] for x in subset) for _,subset in grouped(group,["repeat"])]
        stats.append(dict(**key, conditions=len({x["pair"] for x in group}), streams=len(per_repeat),
                          full=mean(x["full"] for x in group), reduced=mean(x["reduced"] for x in group),
                          delta=mean(per_repeat), minimum=min(per_repeat), maximum=max(per_repeat),
                          expected_delta=(mean(x["expected_delta"] for x in group)
                                          if group[0]["expected_delta"] is not None else None)))
    write(folder/"contrasts_summary.csv",stats)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("candidate")
    run(cli.parse_args().candidate)
