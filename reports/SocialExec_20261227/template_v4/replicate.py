"""Independent program-only check. Prespecified after the first 48, no live calls or re-selection."""
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path

from .audit import replay, save
from .native import runtime, setup
from .results import compare, load, summarize
from .study import (MAIN, ROOT, SEEDS, HanabiDeckSpec, NativeHanabiAdapter, dump, fresh, ledger,
                    load_hanabi_decks, old, panel, plan, require, run, sha)

NS = "policy_first_utility_replication_1"
DECKS = tuple(510_000_000 + int(sha(f"{NS}/{i}")[:10],16) % 70_000_000 for i in range(48))
ARMS = (*MAIN,"sibling")
CONTRASTS = (("v4","sibling"),("sibling","split"),("sibling","free"),("v4","split"),
             ("v4","free"),("sibling","H"),("v4","H"))
WHERE = ROOT / "replication"


def jobs():
    template = panel()
    used = set(SEEDS) | set(old.SEEDS) | set(fresh.SEEDS)
    used.update(d.deck_seed for d in load_hanabi_decks())
    used.update(j.data.env_seed for j in template.values())
    require(len(set(DECKS))==48 and not set(DECKS).intersection(used),"overlapping seeds")
    result = {}
    for i in range(len(DECKS)*2):
        j = template[f"H{i%12+1:03d}"]
        k,seed = f"R{i+1:03d}",DECKS[i//2]
        unit = f"custom_{seed}"
        task = replace(j.data,item_id=unit,cluster_key=unit,env_seed=seed,item_payload={"deck_seed":seed},
                       run_mode=NS,arm="Program",arm_alias="Program",
                       opening_sha256=HanabiDeckSpec(unit,seed,"custom").opening_sha256())
        spec = dict(j.spec,condition=k,base_unit=unit,part=NS,environment_seed=str(seed),
                    opening=task.opening_sha256,pair_key=task.pair_key,online="0",arm="Program")
        result[k] = replace(j,data=task,spec=spec,scenario=k,record_key=k+"/Program",arm="Program")
    by_seat=Counter((j.spec["seat"],j.spec["partner"]) for j in result.values())
    require(len(by_seat)==12 and set(by_seat.values())=={8}
            and len({j.data.pair_key for j in result.values()})==96, "unbalanced sample")
    return result


@contextmanager
def opening(task):
    require(task.run_mode==NS and task.env_seed in DECKS and task.split=="custom","only new decks")
    game=NativeHanabiAdapter()
    state=game.initialize(dict(deck_seed=task.env_seed,evaluated_seat=task.evaluated_seat,
                              other_roles=task.other_roles),seed=task.env_seed)
    try:
        require(state.deck_spec.split=="custom" and state.deck_spec.opening_sha256()==task.opening_sha256
                and game.evaluated_seat(state)==task.evaluated_seat,"opening drift")
        if game.current_actor(state)!=task.evaluated_seat:
            game.advance_non_evaluated(state,None)
        yield game,state
    finally:
        game.close_state(state)


def main():
    plan.check_images(benchmarks=("hanabi",))
    _,bundles,info=setup()
    sample=jobs()
    protocol=dict(script=sha(Path(__file__).read_bytes()),primary=CONTRASTS[0],contrasts=CONTRASTS,
                  inputs={a:info["workspaces"][a] for a in ARMS},history=info["history"],
                  decks=DECKS,conditions={k:j.data.pair_key for k,j in sample.items()})
    def one(pair):
        k,a=pair
        j=sample[k]
        path=WHERE/f"{k}_{a}.json"
        if not path.exists():
            result=runtime.episode(j,lambda *args:dump(dict(move="run",auto=True)),opening=opening,
                         workspace_factory=lambda task:runtime.Workspace(task,files=dict(bundles[a])))
            fresh.freeze(path,result)
        return replay(j,a,run.read(path),True,opening)
    with ledger.exclusive(WHERE):
        fresh.freeze(WHERE/"manifest.json",protocol)
        work=[(k,a) for k in sample for a in ARMS]
        rows=[]
        with ThreadPoolExecutor(max_workers=4) as pool:
            for n,row in enumerate(pool.map(one,work),1):
                rows.append(row)
                if n%60==0:
                    print("replayed",n,"of",len(work),flush=True)
        table=load(rows,ARMS)
        save("replication",rows)
        save("replication_totals",summarize("replication",table,ARMS))
        differences=[compare("replication",[(d[x],d[y]) for d in table.values()],x,y) for x,y in CONTRASTS]
        save("replication_paired",differences)
        for d in differences:
            print(d["left"],d["right"],round(d["delta"],3),round(d["deck_ci_low"],3),
                  round(d["deck_ci_high"],3),d["win"],d["tie"],d["loss"])


if __name__=="__main__":
    main()
