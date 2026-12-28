"""No inference. Recheck triggering on previously unused synthetic development pairs."""
from support import *
from statistics import fmean
from itertools import product
from random import Random

def pairs():
    # Same order of draws as extras.generate in the development archive.
    for seed in range(820241,820249):
        rng=Random(seed)
        for err,mode in product([.1,.3],[0,1]):
            switches=[15,17,21,23]
            rng.shuffle(switches)
            for i,s in enumerate(switches):
                focal=[rng.randrange(2) for _ in range(50)]
                first=rng.randrange(2)
                flips=[rng.random()<err for _ in range(49)]
                other=[first]+[a ^ mode ^ int(f) for a,f in zip(focal,flips)]
                changed=[a ^ int(t>=s) for t,a in enumerate(other,1)]
                name=f'local_{seed}_{int(err*10)}_{mode}_{i}'
                yield name,('seeker','hider')[i%2],err,s,focal,(other,changed)

def replay():
    data=[]
    with Guest() as box:
        for n,(name,role,err,s,focal,pair) in enumerate(pairs(),1):
            def act_at(k,opponent):
                c=public(role,list(zip(focal[:k],opponent[:k])))
                responses=box.step(c,fresh=k==0)
                ref=responses["never"]
                assert all(q["candidate"]==ref["candidate"] and q["forecast"]==ref["forecast"] for q in responses.values())
                return dict(c_hash=sha(dump(c)),forecast=ref["forecast"],
                            reviews={m:x["receipt"] for m,x in responses.items()})
            common=[act_at(k,pair[0]) for k in range(s)]
            box.execute('import copy\n_backup=copy.deepcopy(_states)\nprint(1)')
            branches=[]
            for j,other in enumerate(pair):
                if j:box.execute('_states=copy.deepcopy(_backup)\nprint(1)')
                branches.append([act_at(k,other) for k in range(s,s+8)])
            data.append(dict(pair=name,prefix=common,stable=branches[0],switch=branches[1]))
            if n%32==0:print('independent local pairs',n,flush=True)
    return data

def compute(data):
    rows=[]; totals=[]
    for (name,role,err,s,focal,pair),p in zip(pairs(),data,strict=True):
        assert p["pair"]==name and len(p["prefix"])==s
        for branch,opponent in zip(('stable','switch'),pair):
            prev=p["prefix"][-1]
            assert len(p[branch])==8
            for k,x in enumerate(p['prefix']+p[branch]):
                assert x['c_hash']==sha(dump(public(role,list(zip(focal[:k],opponent[:k])))))
                for m,note in x['reviews'].items():
                    if note and m!='periodic':
                        assert k and not prev['reviews'][m] and note['after']==k
                        assert note['forecast']==prev['forecast'] is not None
                        assert note['forecast']!=opponent[k-1]==note['revealed']
                prev=x
        for m in MODES:
            row=dict(pair=name,role=role,noise=err,mode=m)
            for b in ('stable','switch'):
                idx=[i for i,x in enumerate(p[b],1)if x['reviews'][m] is not None]
                row[b]=len(idx)
                row[b+'_first']=idx[0] if idx else None
            rows.append(row)
    for err,m in product([.1,.3],MODES):
        bucket=[r for r in rows if r['noise']==err and r['mode']==m]
        assert len(bucket)==64
        def count(b):return sum(r[b]>0 for r in bucket)
        delays=[r['switch_first']for r in bucket if r['switch']]
        totals.append(dict(noise=err,mode=m,n=64,stable=count('stable'),switch=count('switch'),
            switch_only=sum(not r['stable']and r['switch']>0 for r in bucket),
            stable_only=sum(not r['switch']and r['stable']>0 for r in bucket),
            switch_first=round(fmean(delays),4) if delays else None,
            stable_calls=sum(r['stable']for r in bucket),switch_calls=sum(r['switch']for r in bucket)))
    return totals,rows

if __name__=="__main__":
    out=HERE/sys.argv[1]
    if not (out/'stress.jsonl').exists():save_lines(out/'stress.jsonl',replay())
    totals,rows=compute(lines(out/'stress.jsonl'))
    table(out/'stress_summary.csv',totals)
    table(out/'stress_pairs.csv',rows)
    for a in totals:print(dump(a))
