"""Independent USD ledger, frozen inputs and genuinely new paired development decks."""
from contextlib import closing, contextmanager
from dataclasses import replace
from decimal import Decimal
import os
from pathlib import Path
import tomllib

from socialrsi.adapters.benchmarks.hanabi.adapter import NativeHanabiAdapter
from socialrsi.adapters.benchmarks.hanabi.splits import HanabiDeckSpec, load_hanabi_decks
from socialrsi.experiments.socialexec_loop import ledger, gateway, plan
from socialrsi.experiments.socialexec_loop.plan import dump, require, sha
from reports.SocialExec_20261226.modular import generate as old, run
from reports.SocialExec_20261226.factorial import fresh
from reports.SocialExec_20261226.factorial.panel import SCREEN, panel
from reports.SocialExec_20261226.factorial.run import getpin

HERE = Path(__file__).resolve().parent
ROOT = old.ROOT.parent / "policy_first_20261227_v4"
GW = ROOT / "galaxy"
AMD = ROOT / "amd"
NS = "policy_first_native_v4_A"
BUDGET = 5 * gateway.UNIT
SEEDS = tuple(710_000_000 + int(sha(f"{NS}/{i}")[:10], 16) % 70_000_000 for i in range(24))
NAMES = ("A", "B", "C")
MAIN = ("H", "split", "free", "v4")


def sources():
    with closing(ledger.open_db(old.ROOT, True)) as db:
        require(dump(getpin(db, "design")) == dump(old.design()), "prior program drift")
        return run.fixed(db)


def cases():
    original = panel()
    used = {d.deck_seed for d in load_hanabi_decks()} | {j.data.env_seed for j in original.values()}
    used.update(old.SEEDS)
    used.update(fresh.SEEDS)
    require(len(set(SEEDS)) == 24 and not used.intersection(SEEDS), "reused seeds")
    jobs = {}
    for i in range(48):
        k = f"V{i+1:03d}"
        j = original[f"H{i%12+1:03d}"]
        seed = SEEDS[i//2]
        unit = f"custom_{seed}"
        task = replace(j.data, item_id=unit, cluster_key=unit, env_seed=seed,
                       item_payload={"deck_seed":seed}, run_mode=NS,
                       opening_sha256=HanabiDeckSpec(unit, seed, "custom").opening_sha256())
        spec = dict(j.spec, condition=k, base_unit=unit, part=NS,
                    environment_seed=str(seed), opening=task.opening_sha256, pair_key=task.pair_key)
        jobs[k] = replace(j, data=task, spec=spec, scenario=k, record_key=k+"/H")
    require(len({j.data.pair_key for j in jobs.values()})==48, "duplicate conditions")
    for b in range(4):
        group = list(jobs.values())[12*b:12*(b+1)]
        require(len({j.spec["base_unit"] for j in group}) == 6 and
                len({(j.spec["partner"], j.spec["seat"]) for j in group}) == 12, "unbalanced")
    return jobs


@contextmanager
def opening(task):
    require(task.run_mode==NS and task.env_seed in SEEDS and task.split=="custom", "development decks only")
    game = NativeHanabiAdapter()
    state = game.initialize(dict(deck_seed=task.env_seed, evaluated_seat=task.evaluated_seat,
                                 other_roles=task.other_roles), seed=task.env_seed)
    try:
        require(state.deck_spec.opening_sha256() == task.opening_sha256 and state.deck_spec.split=="custom"
                and game.evaluated_seat(state)==task.evaluated_seat, "opening mismatch")
        if game.current_actor(state)!=task.evaluated_seat:
            game.advance_non_evaluated(state,None)
        yield game,state
    finally:
        game.close_state(state)


def protocol():
    files = [HERE/f for f in ("study.py","workflow.py","build.py","examples.py")]
    files += [old.HERE/f for f in ("guest.py","probes.py","run.py","generate.py")]
    files += [old.LIB/f for f in ("engine.py","starter.py")]
    return dict(name=NS, model=plan.MODEL, effort="low", source={k:sha(s) for k,s in sources().items()},
                seeds=SEEDS, training=SCREEN, count=NAMES, budget=BUDGET, images=plan.IMAGES,
                build="free B plus fixed split A weights. Three paired translations and value-only reviews",
                select="valid, complete screen, max total, ties prefer translation then A B C",
                primary="v4 minus split under H with automatic delegation, plus H22 and free references",
                pure="paired programs on all 48 conditions, no interaction with a model",
                online="four arms on first 24, up to 36 if Galaxy budget permits. AMD replication on final 12",
                files={p.name:sha(p.read_bytes()) for p in files})


@contextmanager
def galaxy():
    require((old.ROOT/"CLOSED").exists(), "previous generation still active")
    with closing(ledger.open_db(old.ROOT, True)) as db:
        identity = getpin(db, "account")
    with ledger.exclusive(GW), closing(ledger.open_db(GW)) as db:
        require(not (GW/"CLOSED").exists(), "this ledger is closed")
        env = "GALAXYWAVE_API_KEY"
        previous = os.environ.get(env)
        try:
            line = Path("llm.toml").read_text(encoding="utf-8-sig").splitlines()[12]
            os.environ[env] = tomllib.loads(line.lstrip("# ").strip())["api_key"]
            require(ledger.binding(gateway.safe_account()) == identity, "wrong GalaxyWave profile")
            meter = ledger.Meter(GW, db, protocol(), cap=BUDGET)
        finally:
            if previous is None:
                os.environ.pop(env, None)
            else:
                os.environ[env] = previous
        try:
            yield meter
        finally:
            meter.client.close()
            meter.refresh()
            summary = ledger.status(db)
            ledger.log(**summary)
            require(Decimal(summary["drop"] or "0") <= 5 and meter.held <= BUDGET, "budget mismatch")
