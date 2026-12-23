"""Recover only the public actions and our own payoffs from existing development actions."""
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor

from reports.SocialExec_20261220.p66.core import save_table
from reports.SocialExec_20261220.p67 import world
from .author import HERE, canonical, read, frozen, sha256_file
from .develop import development
from .provenance import load_program


def parent_rows(name):
    job=read(HERE/"authors"/name/"request.json")
    folder=HERE/"waves"/job["wave"]
    rows=read(folder/"development.json")[name]
    assert name in read(folder/"ranking.json")["order"]
    tasks=development()
    assert len(rows)==len(tasks)==12
    for row,t in zip(rows,tasks,strict=True):
        assert t["split"]=="screen" and t["benchmark"]=="rhs"
        assert row["pair"]==t["pair_key"] and row["name"]==name
        assert row["seat"]==t["evaluated_seat"] and row["score"] is not None and not row["error"]
        assert set(row["actions"])<={"0","1"} and len(row["actions"])==50
    return list(zip(rows,tasks,strict=True))


def recover(item):
    row,t=item
    moves=[dict(action=int(m)) for m in row["actions"]]
    ep=world.replay(t,"program",moves,row["score"],row["end"])
    return "".join("+" if step["payoff"]==1 else "-" for step in ep["info"])


def observations(name):
    record=read(HERE/"observations"/(name+".json"))
    assert record["program"]==load_program(name).sha256
    items=parent_rows(name)
    assert record["development"]==canonical([r for r,_ in items])
    output=[]
    for (r,t),outcomes in zip(items,record["payoffs"],strict=True):
        assert len(outcomes)==50 and set(outcomes)<={"+","-"}
        assert outcomes.count("+")-outcomes.count("-")==r["score"]
        # Simultaneous binary choices. Both choices and our reward become public after each round.
        other="".join(bit if (sign=="+")==(r["seat"]=="seeker") else str(1-int(bit))
                      for bit,sign in zip(r["actions"],outcomes,strict=True))
        output.append(dict(role=r["seat"],own=r["actions"],observed=other,net=int(r["score"])))
    return sorted(output,key=lambda x:(x["role"],x["own"],x["observed"]))


def replay_development(name):
    items=parent_rows(name)
    with ThreadPoolExecutor(2) as pool:
        payoffs=list(pool.map(recover,items))
    frozen(HERE/"observations"/(name+".json"),dict(program=load_program(name).sha256,
           code=sha256_file(HERE/"observations.py"),development=canonical([r for r,_ in items]),payoffs=payoffs))
    public=observations(name)
    save_table(HERE/"observations"/(name+".csv"),public)
    print(name,len(public),"recovered",sum(z["net"] for z in public),"net points")


if __name__=="__main__":
    p=ArgumentParser(description=__doc__)
    p.add_argument("name")
    args=p.parse_args()
    replay_development(args.name)
