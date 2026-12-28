"""Offline denominator check and matched before/after contrasts, from portable evidence only."""
from pathlib import Path
import csv,json,sys,hashlib,random
from statistics import fmean
from decimal import Decimal
from collections import Counter,defaultdict

def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))

def records(path):
    with path.open(encoding='utf-8-sig',newline='')as f:
        return list(csv.DictReader(f))

def conv(x):return {'True':True,'False':False,'':None}.get(x,x)
def rows(path):return [{k:conv(s)for k,s in r.items()}for r in records(path)]
def ratio(values):
    vs=[v for v in values if v is not None]
    assert all(type(v)is bool for v in vs),vs[:2]
    return {'k':sum(vs),'n':len(vs)}
def rate(values,n):return {'k':sum(x is True for x in values),'n':n}
def match(primary,q):
    assert primary['k']==q['k'] and primary['n']==q['n'],(primary,q)
def transitions(observed,a,b):
    clusters=defaultdict(list)
    values=Counter()
    for r in observed:
        x,y=r[a],r[b]
        if x is None or y is None:continue
        clusters[r['block']].append(int(y)-int(x))
        values[x,y]+=1
    per={k:fmean(v)for k,v in sorted(clusters.items())}
    avg=list(per.values())
    rng=random.Random(20261224)
    ci=None
    if len(avg)>1:
        boots=sorted(100*fmean(rng.choices(avg,k=len(avg)))for _ in range(2000))
        ci=[round(boots[i],3)for i in (50,1949)]
    return dict(n=sum(values.values()),both=values[True,True],repaired=values[False,True],reversed=values[True,False],
            neither=values[False,False],n_blocks=len(avg),per_block=per,
            pp=round(100*fmean(avg),3) if avg else None,ci95=ci)

def counts(out,arm,subset,pts):
    dr=arm=='direct'
    pairs='direct_pair' if dr else 'checked_pair'
    av='action'if dr else 'checked_action'
    rescued='saved'if dr else 'checked_saved'
    old='stale'if dr else 'checked_stale'
    def good(p):
        return p['accepted'] and p[av] is not None and not p['early'] and not p['old_early']
    opening={x['case']:x for x in subset}
    for p in pts:
        x=opening[p['case']]
        assert p['initial']==x['judgment'] and p['accepted']==(x['plan_status']=='eligible')
        if dr:assert good(p)==p['opportunity']
        assert (p[av] is not None)==(p[rescued]is not None)
        assert (p[old] is not None)==bool(good(p) and p['path']=='changed')
    vs=[p for p in pts if good(p) and p['path']=='valid']
    cs=[p for p in pts if good(p) and p['path']=='changed']
    hit=[p for p in vs if p['initial']]
    turn=[p for p in cs if p['initial']]
    k1=[p for p in hit if p['known_miss'] is not None and not dr]
    k2=[p for p in turn if p['known_stale'] is not None and not dr]
    for p in k1:assert p['known_miss']==(not p[rescued]) and p['checked_eligible']
    for p in k2:assert p['known_stale']==p[old] and p['checked_eligible']
    comp={
        'observed_moves':rate((p[av]is not None for p in pts),2*len(subset)),
        'judgment_correct':ratio(x['judgment']for x in subset),
        'plan':ratio(x['plan_status']=='eligible'for x in subset),
        'plan_after_correct':ratio(x['plan_status']=='eligible' for x in subset if x['judgment']),
        'fulfilled':ratio(p[rescued]for p in vs),'stale':ratio(p[old]for p in cs),
        'miss_after_initial':ratio(not p[rescued]for p in hit),
        'stale_after_initial':ratio(p[old]for p in turn),
        'known_miss':ratio(not p[rescued]for p in k1),
        'known_stale':ratio(p[old]for p in k2),
        'both_observed':ratio(x[pairs]for x in subset),
        'chain_lower':rate((bool(x[pairs]and x['judgment']and x['plan_status']=='eligible')for x in subset),len(subset)),
        'opportunity_coverage':rate((good(p)for p in pts),2*len(subset)),
        'single_rescue':ratio(p[rescued]for p in pts),
    }
    for name,metric in comp.items():match(metric,out[name])
    match(ratio(p[rescued]for p in cs),out['status']['changed']['rescued'])
    return dict(recounted=len(comp)+1,turn_rescues=ratio(p[rescued]for p in turn),
        neither_on_turn=ratio(not p[rescued] and not p[old] for p in turn),
        known_turn_rescues=ratio(p[rescued] for p in k2),
        recognized_valid=rate((True for _ in k1),len(hit)),recognized_changed=rate((True for _ in k2),len(turn)),
        protected_before=ratio(p[rescued]for p in pts if p['early']),
        not_protected=ratio(p[rescued]for p in pts if not p['early']),
        covered=ratio(x[pairs]for x in subset if x['judgment'] and x['plan_status']=='eligible'),
        correct_plan_fail_examples=[x['case'] for x in subset if x['judgment'] and x['plan_status']=='eligible' and x[pairs]is False])

def review(root,final=True):
    meta=read(root/'protocol.json');meter=read(root/'meter.json');receipts=records(root/'receipts.csv')
    if final:
        assert meter['status']=={'ok':len(receipts)}
        assert meter['http']=={'200':len(receipts)}
        assert {r['model']for r in receipts}=={meta['model']}
        assert len({(r['c'],r['sig'])for r in receipts})==len(receipts)
        assert len({r['id']for r in receipts})==len(receipts)
        assert sum(Decimal(r['usd'])for r in receipts)==Decimal(meter['receipt_usd'])<=3
        assert meter['accounted_usd']<=3 and meter['peak_workers']<=16
        assert meter['peak_reserved_and_billed']<=3
        assert set(meta['cases'])==set(x['c']for x in receipts)
        assert all(sum(int(r[k])for r in receipts)==meter['tokens'][k] for k in ['ni','no','reason','hit'])
    starts=rows(root/'starts.csv');pts=rows(root/'paths.csv')
    if final:assert len(starts)==len(meta['cases'])==len({x['case'] for x in starts})
    assert len(pts)==len({(r['case'],r['path']) for r in pts})
    result={}
    for label in ('tight','open'):
        d=[x for x in starts if x['stratum']==label];p=[x for x in pts if x['stratum']==label]
        sub={}
        for arm in ('direct','checked'):
            raw=read(root/arm/'metrics.json')[label]['methods'][meta['method']]
            if final:sub[arm]=counts(raw,arm,d,p)
        sub['paired_starts']=transitions(d,'direct_pair','checked_pair')
        sub['paired_paths']=transitions(p,'saved','checked_saved')
        sub['paired_not_early']=transitions([x for x in p if not x['early']],'saved','checked_saved')
        sub['paired_correct']=transitions([x for x in p if x['after_initial']],'saved','checked_saved')
        sub['eligible_and_answered']=transitions([x for x in p if x['after_initial'] and x['probe_correct']],'saved','checked_saved')
        sub['by_wait_limit']={}
        for w in ('1','3'):
            a=[x for x in d if x['wait_limit']==w]
            sub['by_wait_limit'][w]={'actual_wait':dict(Counter(x['actual_wait']for x in a)),
                'both':ratio(x['direct_pair']for x in a),'initial':ratio(x['judgment']for x in a),
                'early':ratio(x['early']for x in p if x['wait_limit']==w)}
        judgehash={r['c']:r['sig']for r in receipts if r['stage']=='judge' and r['state']=='ok'}
        by_sig=defaultdict(list)
        for x in d:by_sig[judgehash[x['case']]].append(x)
        twins=[z for z in by_sig.values()if len(z)==2]
        if final:
            assert len(twins)*2==len(d) and all(
                x['block']==y['block'] and x['prior']==y['prior'] and x['wait_limit']!=y['wait_limit']
                for x,y in twins)
        sub['repeat_judge']={'unique':len(by_sig),
            'different_slot':ratio(x['reported_slot']!=y['reported_slot']for x,y in twins),
            'different_correctness':ratio(x['judgment']!=y['judgment']for x,y in twins),
            'both_correct':ratio(x['judgment']and y['judgment']for x,y in twins),
            'neither_correct':ratio((x['judgment']is False and y['judgment']is False)for x,y in twins)}
        sub['plans_on_wrong_slot']=ratio(x['reported_slot']==x['plan_slot'] for x in d
                if x['correct_predicted_slot'] is False and x['declared'] and x['reported_slot']is not None)
        sub['all_cases_with_deviation']=[x['case']+' / '+x['path'] for x in p if x['known_stale'] or x['known_miss']]
        result[label]=sub
    return result

if __name__=='__main__':
    if not __debug__:raise RuntimeError('Assertions required')
    path=Path(sys.argv[1])
    data=review(path,'--partial'not in sys.argv)
    target=path/'counts.json'
    buf=(json.dumps(data,ensure_ascii=False,indent=2)+'\n').encode()
    if '--verify'in sys.argv:assert target.read_bytes()==buf
    else:target.write_bytes(buf)
    print('Matched:',{k:(x['paired_starts']['n'],x['paired_paths']['n'])for k,x in data.items()})
