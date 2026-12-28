"""Matched action-change probability placebo. Offline only. No model or credentials."""
from pathlib import Path
from random import Random
from fractions import Fraction
from statistics import fmean, median
from itertools import product
import csv, json, sys

HERE=Path(__file__).resolve().parent
ROOT=HERE.parent
sys.path.insert(0,str(ROOT))
from support import Guest, MODES, view, lines, save_lines, save, table, dump, sha
from native import cases, act, decide
from replay import resettable

N=32
RATES={'miss':Fraction(29,85),'three':Fraction(4,14),'periodic':Fraction(12,60)}


def draws(slot,rep):
    rng=Random(f'local-rate-check-v1|{rep}|{slot}')
    return [rng.random()for _ in range(50)]


def simulate(box,reset,base,slot,rep,m):
    numbers=draws(slot,rep)
    asked=[]
    flipped=[]
    payload=[]
    if any(t['review'][m]for t in base['turns']):
        state=reset(base)
        for i in range(50):
            c=view(state)
            w=box.step(c,[m],fresh=i==0)[m]
            def placebo(public,receipt):
                # The gate is the original seat script. This replaces the reviewer only.
                asked.append(i+1)
                flip=numbers[i]<float(RATES[m])
                if flip:flipped.append(i+1)
                return w['candidate']['action']^int(flip)
            choice=decide(w,placebo,c)
            payload.append(act(state,choice))
    else:
        payload=[t['event']for t in base['turns']]
    if not flipped:
        assert payload==[t['event']for t in base['turns']]
    return dict(mode=m,case=base['case'],slot=slot,rep=rep,asked=asked,flipped=flipped,
                score=sum(t['my_payoff']for t in payload),
                own=''.join(str(t['my_choice'])for t in payload),
                other=''.join(str(t['opponent_choice'])for t in payload))


def run(out):
    base=lines(ROOT/'dev/native_baseline.jsonl')
    assert [g['case'] for g in base]==list(dict(cases()))
    runs=[]
    with Guest() as box,resettable() as reset:
        for m in MODES[1:]:
            for rep in range(N):
                p=out/'batches'/f'{m}_{rep}.json'
                if not p.exists():
                    save(p,[simulate(box,reset,g,i,rep,m)for i,g in enumerate(base)])
                games=json.loads(p.read_bytes())
                assert len(games)==12 and all((g['mode'],g['rep'])==(m,rep)for g in games)
                runs.extend(games)
                if rep%8==7:print(m,'blocks',rep+1,'mean',
                    round(fmean(r['score']for r in runs if r['mode']==m),4),flush=True)
    save_lines(out/'trajectories.jsonl',runs)


def compute(path):
    base=lines(ROOT/'dev/native_baseline.jsonl')
    entries=lines(path)
    regs={(r['mode'],r['rep'],r['slot']):r for r in entries}
    assert len(entries)==len(regs)==N*12*3
    for m,j,slot in product(RATES,range(N),range(12)):
        g=regs[m,j,slot]; b=base[slot]
        assert g['case']==b['case'] and len(g['own'])==len(g['other'])==50
        assert set(g['own']+g['other'])<=set('01')
        assert g['asked']==sorted(set(g['asked'])) and set(g['asked'])<=set(range(1,51))
        u=draws(slot,j)
        assert [t for t in g['asked']if u[t-1]<float(RATES[m])]==g['flipped']
        wins=sum((a==o)==(b['evaluated_seat']=='seeker')for a,o in zip(g['own'],g['other']))
        assert 2*wins-50==g['score']
        if not g['flipped']:assert g['score']==b['score']
        if m=='periodic':assert g['asked']==[9,18,27,36,45]
    def lookup(name):
        with (ROOT/'dev'/(name+'.csv')).open(encoding='utf-8-sig',newline='')as f:
            return {(r['group'],r['mode']):r for r in csv.DictReader(f)}
    ref=lookup('native_summary'); coin=lookup('coin_summary')
    summary=[]; blocks=[]
    for m in RATES:
        allrow=ref['all',m]
        assert RATES[m]==Fraction(int(allrow['changed']),int(allrow['asks']))
        for group in ['all','WSLS','ToM2','seeker','hider']:
            indexes=[i for i,b in enumerate(base)if group in ('all',b['other_roles'],b['evaluated_seat'])]
            original=fmean(base[i]['score']for i in indexes)
            target=ref[group,m]
            gain=int(target['total_delta'])
            value=original+gain/len(indexes)
            assert abs(value-float(target['score']))<1e-6
            group_rows=[]
            for j in range(N):
                data=[regs[m,j,idx]for idx in indexes]
                group_rows.append(dict(mode=m,group=group,rep=j,score=fmean(x['score']for x in data),
                                   asks=sum(len(x['asked'])for x in data),changed=sum(len(x['flipped'])for x in data)))
            blocks.extend(group_rows)
            avg=fmean(r['score']for r in group_rows)
            asks=fmean(r['asks']for r in group_rows);changed=fmean(r['changed']for r in group_rows)
            scores=sorted(r['score']for r in group_rows)
            summary.append(dict(group=group,mode=m,starts=len(indexes),repeats=N,
                 p_change=round(float(RATES[m]),6),actual_rate=round(changed/asks,6)if asks else None,
                 program=round(original,6),model=round(value,6),coin=float(coin[group,m]['mean']),
                 matched=round(avg,6),model_minus_matched=round(value-avg,6),
                 min=round(min(scores),6),median=round(median(scores),6),max=round(max(scores),6),
                 model_calls=target['asks'],model_changed=target['changed'],
                 matched_asks=asks,matched_changed=changed,
                 at_or_above_model=sum(x>=value-1e-8 for x in scores)))
    return summary,blocks


if __name__=='__main__':
    folder=HERE/sys.argv[1] if len(sys.argv)>1 else HERE
    file=folder/'trajectories.jsonl'
    if not file.exists():run(folder)
    summary,blocks=compute(file)
    table(folder/'summary.csv',summary);table(folder/'blocks.csv',blocks)
    for r in summary:
        if r['group'] in ('all','ToM2'):print(dump(r))
