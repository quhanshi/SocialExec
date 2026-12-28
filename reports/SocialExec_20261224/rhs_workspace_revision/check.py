"""Independent standard-library checks, without running any generated code or making any requests."""
import csv,hashlib,json
from decimal import Decimal
from collections import Counter
from pathlib import Path
from statistics import fmean
from math import isclose
from itertools import product

HERE=Path(__file__).resolve().parent
def obj(filename):return json.loads((HERE/filename).read_bytes())
def lines(filename):return [json.loads(s)for s in (HERE/filename).read_text('utf8').splitlines()]
def csvrows(filename):
    with (HERE/filename).open(encoding='utf-8-sig',newline='') as h:return list(csv.DictReader(h))
def sha(data):return hashlib.sha256(data).hexdigest()
def check():
    if not __debug__:raise SystemExit('Use ordinary Python without -O.')
    audit=obj('data/audit.json')
    snap=obj('data/manifest.json')
    if (HERE/'proof.csv').exists():
        known=csvrows('proof.csv')
        for r in known:
            path=(HERE/r['file']).resolve()
            assert path.is_relative_to(HERE)
            b=path.read_bytes()
            assert len(b)==int(r['bytes']) and sha(b)==r['sha256'],r['file']
    assert sha(json.dumps(snap,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode())==obj('CLOSED')['pin']
    for f,digest in snap['sources'].items():
        if f=='gateway_fixed.py':continue
        possible=[HERE/f,HERE/'component'/f,HERE/'protocol'/(f+'.txt')]
        assert any(x.is_file()and sha(x.read_bytes())==digest for x in possible),f
    raw=lines('data/games.jsonl')
    native=[g for g in raw if g['kind']=='native']
    fixed=[g for g in raw if g['kind']=='fixed']
    assert len(native)==24 and len(fixed)==64 and audit['missing']==[]
    baseline=lines('data/baseline.jsonl')
    assert len(baseline)==12
    tally=Counter()
    for g in native+baseline:
        name=g.get('arm','P03')
        assert len(g['turns'])==50
        role=g['evaluated_seat']
        total=0
        for i,t in enumerate(g['turns'],1):
            e=t['event']
            a=t.get('action',e['my_choice'])
            assert a==e['my_choice'] and e['round']==i
            val=1 if (a==e['opponent_choice'])==(role=='seeker') else -1
            assert val==e['my_payoff']
            total+=val
            if name=='C':
                x=t['packet']
                if x['move'] is not None and a!=x['base_action']:tally['help'if val>0 else 'hurt']+=1
                if t.get('change',{}).get('result')in('install','reset'):tally['edits']+=1
        assert total==g['score']
        tally[name]+=total
    assert tally==Counter(B=276,C=310,P03=278,edits=20,help=27,hurt=30)
    series=lines('data/sequential.jsonl')
    assert len(series)==149
    for g in native:
        r=next(z for z in baseline if z['case']==g['case'])
        n=r['score']
        for s in series:
            if (s['case'],s['arm'])==(g['case'],g['arm']):
                assert n==s['before']
                n+=s['move_full']+s['edit_full']
                assert n==s['after_edit']
        assert n==g['score']
    assert sum(s['edit_full']for s in series)==-10
    checked=0
    inputs={z['case']:z for z in obj('pairs.json')}
    fs={(g['case'],g['branch'],g['arm']):g for g in fixed}
    assert len(fs)==64
    for key,z in inputs.items():
        s=z['s']
        for a in 'BC':
            x,y=[fs[key,b,a]['turns']for b in ('stable','switch')]
            assert len(x)==len(y)==s+8
            assert x[:s-1]==y[:s-1]
            assert {k:v for k,v in x[s-1].items()if k!='event'}=={k:v for k,v in y[s-1].items()if k!='event'}
            for i,(u,v)in enumerate(zip(x,y),1):
                assert u['event']['my_choice']==v['event']['my_choice']==z['focal'][i-1]
                assert (u['event']['opponent_choice']^v['event']['opponent_choice'])==int(i>=s)
    fx=csvrows('tables/fixed_summary.csv')
    for b,a in product(('stable','switch'),'BC'):
        means=[]
        draws=[]
        for key,z in inputs.items():
            for age in (2,4,6,8):
                i=z['s']+age
                t=fs[key,b,a]['turns'][i-1]
                y=t['event']['opponent_choice']
                target=int(z['focal'][i-2])^int(z['mode'])^int(b=='switch')
                q=(1-z['noise']) if target else z['noise']
                p=t['p1']
                assert 0<=p<=1 and y==z[b][i-1]
                means.append((p-q)**2)
                draws.append((p-y)**2)
                checked+=1
        r=next(r for r in fx if r['group']==b and r['noise']==r['age']=='all')
        assert len(means)==64 and isclose(fmean(means),float(r[a+'_mse']),abs_tol=5.1e-9)
        assert isclose(fmean(draws),float(r[a+'_brier']),abs_tol=5.1e-9)
    receipt=lines('data/receipts.jsonl')
    paid=[r for r in receipt if r['state']=='ok']
    assert len(paid)==311 and all(r['model']=='deepseek-v4.1-flash-1214'for r in paid)
    assert len(receipt)==312 and receipt[249]['transport']=='RemoteProtocolError'
    assert receipt[249]['sig']==receipt[309]['sig'] and receipt[249]['c']==receipt[309]['c']
    ok={(r['c'],r['sig']) for r in paid}
    each=[('/'.join([g['kind'],g['case'],g['arm']]),h)for g in raw for t in g['turns']for h in t.get('attempts',[])]
    assert len(ok)==311 and ok==set(each) and len(each)-len(ok)==69
    billing=obj('data/reconciled.json')
    assert abs(sum(Decimal(r['expected_usd'])for r in paid)+Decimal(billing['prior_difference'])-Decimal(billing['usd']))<Decimal('0.00000001')
    assert Decimal(billing['usd'])<3 and obj('data/meter.json')['max_active']<=16
    assert sum(len(g['turns'])for g in raw)==audit['turns']==2928
    assert obj('data/guest_replay.json')==dict(baseline_turns=600,paths=100,reviews=378,shadow_predictions=792,turns=2928)
    print('OK | native pairs 12 | fixed pairs 16 | predictions',checked,'| 2928 turns | USD',format(Decimal(billing['usd']),'.8f'))
if __name__=='__main__':check()
