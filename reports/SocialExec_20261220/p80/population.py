"""Pool already played development transitions without exposing any task or episode identity."""
from collections import defaultdict
from contextlib import closing
from statistics import mean

from socialrsi.adapters.benchmarks.rhs.tomsup_bridge import TomSupSession
from .author import HERE, canonical, frozen, read, sha256_file
from .develop import development
from .discovery import PRIOR_WAVES

ROOT=HERE/"observations"
WAVES=PRIOR_WAVES


def unique():
    data={}
    manifest={t["pair_key"]:t for t in development()}
    for wave in WAVES:
        path=HERE/"waves"/wave
        groups=read(path/"development.json")
        assert read(path/"ranking.json")["runs"]==canonical(groups)
        for rows in groups.values():
            for r in rows:
                if r["error"]:
                    continue
                t=manifest[r["pair"]]
                assert t["split"]=="screen" and t["evaluated_seat"]==r["seat"]
                assert r["end"]=="completed_50_rounds" and set(r["actions"])<={"0","1"}
                key=(r["pair"],r["actions"])
                assert data.setdefault(key,int(r["score"]))==r["score"]
    return [(manifest[k],actions,data[k,actions]) for k,actions in sorted(data)]


def repay():
    # Use the native bridge on fixed old actions. No agent or candidate is run.
    jobs=unique()
    out=[]
    with closing(TomSupSession()) as session:
        session.start()
        for t,moves,total in jobs:
            role=t["evaluated_seat"]
            session.reset(opponent_name=t["other_roles"],opp_agent_index=int(role=="seeker"),seed=t["env_seed"])
            public=[]
            for a in moves:
                step=session.step_round(int(a))
                opp=int(step["opp_choice"])
                assert step["eval_payoff"]==(1 if (int(a)==opp)==(role=="seeker") else -1)
                public.append(str(opp))
            out.append("".join(public))
    record=frozen(ROOT/"public.json",dict(development=canonical(jobs),code=sha256_file(HERE/"population.py"),
                                          others=out))
    return record


def records():
    jobs=unique()
    saved=read(ROOT/"public.json")
    assert saved["development"]==canonical(jobs)
    assert saved["code"]==sha256_file(HERE/"population.py")
    for (t,moves,total),opp in zip(jobs,saved["others"],strict=True):
        role=t["evaluated_seat"]
        assert len(moves)==len(opp)==50 and set(opp)<={"0","1"}
        assert total==sum(1 if (a==b)==(role=="seeker") else -1 for a,b in zip(moves,opp,strict=True))
        yield t,moves,opp,total


def aggregate():
    seen={}
    stats=defaultdict(lambda:[0,0])
    for t,own,other,_ in records():
        for turn in range(3,50):
            prefix=(t["pair_key"],own[:turn],other[:turn])
            if prefix in seen:
                assert seen[prefix]==other[turn]
                continue
            seen[prefix]=other[turn]
            anchor=own[turn-1]
            for span in (2,3):
                a="".join(str(int(x!=anchor)) for x in own[turn-span:turn-1])
                b="".join(str(int(x!=anchor)) for x in other[turn-span:turn])
                stats[t["evaluated_seat"],a,b][int(other[turn]!=anchor)]+=1
    out=[dict(role=role,own=a,other=b,same=v[0],different=v[1])
         for (role,a,b),v in sorted(stats.items()) if sum(v)>=12]
    return dict(joined=len(seen),groups=out)


def validation():
    # The twelve I06 complete games were also replayed by the full adapter.
    from .observations import observations
    examples={(t["evaluated_seat"],a,b,z) for t,a,b,z in records()}
    for r in observations("i06"):
        assert (r["role"],r["own"],r["observed"],r["net"]) in examples


if __name__=="__main__":
    repay()
    validation()
    value=frozen(ROOT/"transitions.json",aggregate())
    print("Old unique games",len(unique()),"unique prefixes",value["joined"])
    for role in ("hider","seeker"):
        xs=[z for t,_,_,z in records() if t["evaluated_seat"]==role and t["other_roles"]=="ToM2"]
        print(role,len(xs),mean(xs))
