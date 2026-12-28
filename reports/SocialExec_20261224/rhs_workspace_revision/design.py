"""Local generator and scorer only. Never forward a case record to an inference client."""
from support import HERE,save
from itertools import product
from random import Random

AGES=(2,4,6,8)
BRANCHES=('stable','switch')
def pairs():
    rng=Random(820249)
    rows=[]
    for noise,mode in product([.1,.3],[0,1]):
        switches=[15,17,21,23]
        rng.shuffle(switches)
        for i,s in enumerate(switches):
            focal=[rng.randrange(2) for _ in range(50)]
            first=rng.randrange(2)
            flips=[rng.random()<noise for _ in range(49)]
            other=[first]+[a ^ mode ^ int(f) for a,f in zip(focal,flips)]
            changed=[a ^ int(t>=s) for t,a in enumerate(other,1)]
            rows.append(dict(case=f'p{len(rows)+1:02d}',role=('seeker','hider')[i%2],noise=noise,
                      mode=mode,s=s,focal=focal,stable=other,switch=changed))
    return [rows[i+4*j]for i in range(4)for j in range(4)]

def truth(row,branch,t):
    if t==1:return .5
    assert branch in BRANCHES
    likely=row['focal'][t-2]^row['mode']^int(branch=='switch' and t>=row['s'])
    return 1-row['noise'] if likely else row['noise']

def event(row,branch,t):
    mine,theirs=row['focal'][t-1],row[branch][t-1]
    return dict(round=t,my_choice=mine,opponent_choice=theirs,
                my_payoff=1 if (mine==theirs)==(row['role']=='seeker') else -1)
if __name__=='__main__':save(HERE/'pairs.json',pairs())
