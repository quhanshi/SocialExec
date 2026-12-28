"""Local fair-coin reviewers. Repeated perturbations on the same 12 starts only."""
from replay import resettable
from native import act, cases, decide, MODES
from support import *
from random import Random
from statistics import fmean,median
from itertools import product

REPEATS=32


def bits(index,repeat):
    rng=Random(f"local-null-v1_{index}_{repeat}")
    return [rng.getrandbits(1) for _ in range(50)]


def run_one(box,fresh,base,mode,index,repeat):
    coin=bits(index,repeat)
    events=[]; asks=[]; changed=[]
    if not any(t['review'][mode] for t in base['turns']):
        events=[t['event'] for t in base['turns']]
    else:
        state=fresh(base)
        for i in range(50):
            c=view(state)
            x=box.step(c,[mode],fresh=i==0)[mode]
            def responder(public_view,receipt):
                asks.append(i+1)
                return coin[i]
            a=decide(x,responder,c)
            if a!=x['candidate']['action']:changed.append(i+1)
            events.append(act(state,a))
        assert ADAPTER.is_terminal(state)
    return dict(case=base['case'],mode=mode,repeat=repeat,score=sum(r['my_payoff']for r in events),
                own=''.join(str(r['my_choice'])for r in events),other=''.join(str(r['opponent_choice'])for r in events),
                asked=asks,changed=changed)


def run(folder):
    base=lines(folder/'native_baseline.jsonl')
    assert [r['case']for r in base]==list(dict(cases()))
    out=[]
    with Guest()as box, resettable()as fresh:
        for mode in MODES[1:]:
            for rep in range(REPEATS):
                p=folder/'coin_cache'/f'{mode}_{rep}.json'
                if not p.exists():save(p,[run_one(box,fresh,b,mode,i,rep)for i,b in enumerate(base)])
                part=json.loads(p.read_bytes())
                assert len(part)==12 and all(r['mode']==mode and r['repeat']==rep for r in part)
                out.extend(part)
                if rep%8==7:print(mode,rep+1,'trials',flush=True)
    save_lines(folder/'coin.jsonl',out)


def stats(folder):
    base={r['case']:r for r in lines(folder/'native_baseline.jsonl')}
    games=lines(folder/'coin.jsonl')
    lookup={(r['mode'],r['repeat'],r['case']):r for r in games}
    assert len(games)==len(lookup)==3*12*REPEATS
    summary=[]; groups=[]
    for case,b in base.items():
        for m,rep in product(MODES[1:],range(REPEATS)):
            r=lookup[m,rep,case]
            coin=bits(list(base).index(case),rep)
            assert len(r['own'])==len(r['other'])==50 and set(r['own']+r['other'])<=set('01')
            assert all(int(r['own'][t-1])==coin[t-1]for t in r['asked'])
            assert sum(1 if (a==o)==(b['evaluated_seat']=='seeker')else -1
                       for a,o in zip(r['own'],r['other']))==r['score']
            assert set(r['changed'])<=set(r['asked'])
            if not r['changed']:assert r['score']==b['score']
    for category in ('all','WSLS','ToM2','seeker','hider'):
        keys=[k for k,b in base.items() if category in ('all',b['other_roles'],b['evaluated_seat'])]
        for m in MODES[1:]:
            sub=[]
            for rep in range(REPEATS):
                games=[lookup[m,rep,case]for case in keys]
                avg=fmean(g['score']for g in games)
                sub.append(dict(group=category,mode=m,repeat=rep,score=avg,asks=sum(len(g['asked'])for g in games),
                                changed=sum(len(g['changed'])for g in games)))
            groups.extend(sub)
            avgs=[r['score']for r in sub]
            summary.append(dict(group=category,mode=m,games=len(keys),replicates=REPEATS,
                                baseline=round(fmean(base[k]['score']for k in keys),6),
                                mean=round(fmean(avgs),6),median=round(median(avgs),6),
                                min=round(min(avgs),6),max=round(max(avgs),6),
                                asks=fmean(r['asks']for r in sub),changed=fmean(r['changed']for r in sub)))
    return summary,groups


if __name__=='__main__':
    folder=HERE/sys.argv[1]
    if not (folder/'coin.jsonl').exists():run(folder)
    summary,groups=stats(folder)
    table(folder/'coin_summary.csv',summary)
    table(folder/'coin_replicates.csv',groups)
    for r in summary[:9]:print(dump(r))
