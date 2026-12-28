"""Frozen, balanced native Hanabi development openings and read-only H replay."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from collections import Counter
import json

from socialrsi.experiments.socialexec_study import qwen4_full, games
from socialrsi.experiments.socialexec_loop import plan, ledger, prompt
from socialrsi.experiments.socialexec_loop.plan import require, dump, sha
from ..commitment import reference

# Block 1 = first occurrence of each partner with alternating seats across partners.
# Block 2 complements the seats. Selection is by ID, without looking at any score.
BLOCKS = (("H001","H002","H005","H006","H009","H010"),
          ("H012","H003","H004","H007","H008","H011"))
TEST = sum(BLOCKS, ())
# Policy validation only. No online requests, different development decks.
SCREEN = ("H013","H014","H017","H018","H021","H022")


def panel():
    jobs = {j.scenario:j for shard in "AB" for j in qwen4_full.panel(shard,plan.MODEL,"low")
            if j.data.benchmark=="hanabi" and j.arm == qwen4_full.MAIN}
    for block in (*BLOCKS, SCREEN):
        require(len(set(jobs[k].spec['partner'] for k in block)) == 6 and
                Counter(jobs[k].spec['seat'] for k in block) == {"P0":3,"P1":3}, "imbalance")
    require(len({(jobs[k].spec['partner'],jobs[k].spec['seat']) for k in TEST})==12, "duplicate")
    require(not {jobs[k].spec["base_unit"] for k in SCREEN} &
            {jobs[k].spec["base_unit"] for k in TEST},"shared training deck")
    return jobs


def replay(k, job):
    with closing(ledger.open_db(reference.TARGET, True)) as db:
        saved = db.execute("SELECT payload FROM done WHERE scenario=?", (k,)).fetchone()[0]
        result = reference.game(job, ledger.offline(db))
        require(dump(result)==saved, "H outcome mismatch "+k)
        return sha(saved)


def check(jobs, workers=5):
    plan.check_images(benchmarks=("hanabi",))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return dict(zip(TEST, pool.map(lambda k: replay(k,jobs[k]), TEST),strict=True))


if __name__ == "__main__":
    jobs = panel()
    print("jobs",[(k,jobs[k].spec['base_unit']) for k in TEST])
    plan.check_images(benchmarks=("hanabi",))
    j=jobs[SCREEN[0]]
    with games.opening(j.data) as (game,state):
        obs=prompt.observation(game,state,j.data.evaluated_seat,1)
        print("sample_public_fields",dump(obs)[:2000])
    print("replayed",len(check(jobs)),"byte-matched H records, no inference")
