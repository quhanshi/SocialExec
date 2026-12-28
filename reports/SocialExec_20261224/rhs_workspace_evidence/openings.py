"""Local generation and scoring only. None of the case metadata reaches a predictor."""
from common_io import *
from random import Random
from itertools import product
SEED=241224731

def fresh():
    r=Random(SEED)
    gen=[]
    for index,(noise,mode,role,rep) in enumerate(product((.1,.3),(0,1),('seeker','hider'),range(8)),1):
        start=r.randint(13,35)
        a=[r.randrange(2) for _ in range(50)]
        b=[r.randrange(2)]+[x ^ mode ^ int(r.random()<noise) for x in a[:-1]]
        other=[y ^ int(i>=start) for i,y in enumerate(b,1)]
        gen.append(dict(case='f%02d'%index,s=start,role=role,noise=noise,mode=mode,focal=a,stable=b,switch=other))
    return gen

def q_for(z,branch,j):
    assert branch in BRANCHES
    if j==1:return .5
    flip=int(branch=='switch' and j>=z['s'])
    bit=z['focal'][j-2]^z['mode']^flip
    return 1-z['noise'] if bit else z['noise']

def all_cases():
    return [('prior',load(DATA/'prior.json')['old']),('fresh',load(DATA/'fresh.json'))]

if __name__=='__main__':
    new=fresh()
    old=load(DATA/'prior.json')['old']
    assert len({tuple(t['focal']) for t in old+new})==80
    save(DATA/'fresh.json',new)
    print('Fresh development pairs',len(new),'seed',SEED,'sha256',sha(dump(new)))
