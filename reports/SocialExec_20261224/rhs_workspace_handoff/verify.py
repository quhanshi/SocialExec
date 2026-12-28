"""Audit the package without any inference or credential access. Python 3.12."""
from pathlib import Path
from hashlib import sha256
import json, csv, sys, io
from collections import Counter
from decimal import Decimal
from statistics import fmean

ROOT=Path(__file__).resolve().parent
DEV=ROOT/'dev'


def digest(b):
    return sha256(b).hexdigest()


def dump(x):
    return json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)


def read_csv(name):
    with (DEV/(name+'.csv')).open(encoding='utf-8-sig',newline='') as f:
        return list(csv.DictReader(f))


def read_jsonl(name):
    return [json.loads(line)for line in (DEV/(name+'.jsonl')).read_bytes().splitlines()]


def check_csv(name,rows):
    s=io.StringIO(newline='')
    w=csv.DictWriter(s,fieldnames=list(rows[0]),lineterminator='\n')
    w.writeheader()
    for r in rows:w.writerow({k:dump(v)if type(v)in(list,dict)else v for k,v in r.items()})
    assert (DEV/(name+'.csv')).read_text('utf-8-sig')==s.getvalue(),name


def check_hashes():
    proof=ROOT/'proof.csv'
    if not proof.exists():raise ValueError("Missing proof.csv")
    with proof.open(encoding='utf-8-sig',newline='')as f:
        rows=list(csv.DictReader(f))
    assert len(set(r['file']for r in rows))==len(rows)
    for r in rows:
        p=(ROOT/r['file']).resolve()
        assert p.is_relative_to(ROOT)
        b=p.read_bytes()
        assert len(b)==int(r['bytes']) and digest(b)==r['sha256'],r['file']
    pins=json.loads((DEV/'pins.json').read_bytes())
    assert pins['retry']['pin']==digest(dump(pins['design']).encode())
    for name in ('live.py','meter.py','route.py','continue_live.py'):
        expected=pins['retry']['src'] if name=='continue_live.py' else pins['design']['sources'][name]
        assert digest((ROOT/'protocol'/(name+'.txt')).read_bytes())==expected,name
    for name in ('PLAN.md','support.py','native.py','review.py'):
        assert digest((ROOT/name).read_bytes())==pins['design']['sources'][name]
    if (ROOT/'component').is_dir():
        for name in ('monitor.py','seat_rhs.py'):
            assert digest((ROOT/'component'/name).read_bytes())==pins['design']['sources'][name]
    print(len(rows),'file digests verified')


def quick():
    if not __debug__:raise RuntimeError("Run with Python assertions enabled")
    check_hashes()
    logs=read_jsonl('native_live')
    base={g['case']:g for g in read_jsonl('native_baseline')}
    recs=read_jsonl('receipts')
    by_id={r['id']:r for r in recs}
    assert len(recs)==len(by_id)
    detail={(r['case'],r['mode']):r for r in read_csv('native_pairs')}
    reviews={(r['case'],r['mode'],int(r['turn'])):r for r in read_csv('reviews')}
    impacts={(r['case'],r['mode'],int(r['turn'])):r for r in read_csv('contributions')}
    cost=json.loads((DEV/'cost.json').read_bytes())
    assert sum(Decimal(r['usd'])for r in recs if r['state']=='ok')==Decimal(cost['receipt_usd'])
    assert 0<Decimal(cost['wallet_difference'])<=3 and cost['peak_concurrent']<=6
    assert abs(Decimal(cost['wallet_difference'])-Decimal(cost['estimated_debit_usd']))<=Decimal('0.000001')
    assert len(base)==12 and len(detail)==len(logs)+12
    assert len(read_csv('reviews'))==len(reviews) and len(read_csv('contributions'))==len(impacts)
    counts=Counter()
    for g in list(base.values())+logs:
        case=g['case'];mode=g.get('mode','never');key=case,mode; score=0;asks=0;changed=0;gain=0
        assert len(g['turns'])==50
        previous_score=base[case]['score']
        for i,t in enumerate(g['turns'],1):
            e=t['event'];role=g['evaluated_seat']
            assert e['round']==i
            assert e['my_payoff']==(1 if (e['my_choice']==e['opponent_choice'])==(role=='seeker') else -1)
            score+=e['my_payoff']
            if mode=='never':continue
            w=t['packet']; note=w['receipt']; mark=key+(i,)
            if note is None:
                assert w['move']==w['candidate']=={'action':e['my_choice']} and mark not in reviews
                continue
            assert i>1 and w['move'] is None and note['after']==i-1
            prev=g['turns'][i-2]
            if mode!='periodic':
                assert prev['packet']['move'] is not None and prev['packet']['forecast'] is not None
                assert prev['packet']['forecast']==note['forecast']!=note['revealed']==prev['event']['opponent_choice']
            r=reviews[mark]; receipt=by_id[int(r['receipt_id'])]
            assert receipt['case']==case and receipt['choice']==int(r['action'])==e['my_choice']
            counts[receipt['id']]+=1;asks+=1
            if w['candidate']['action']==e['my_choice']:
                assert mark not in impacts
                continue
            changed+=1
            effect=impacts[mark]
            assert int(effect['score_before'])==previous_score
            assert int(effect['instant'])==2*e['my_payoff']==int(r['instant'])
            assert int(effect['instant'])+int(effect['later'])==int(effect['delta'])
            gain+=int(effect['delta'])
            previous_score+=int(effect['delta'])
            assert previous_score==int(effect['score_after'])
        d=detail[key]
        assert previous_score==score==g['score']==int(d['score'])
        assert asks==int(d['asks']) and changed==int(d['changed'])
        assert gain==int(d['delta'])==score-base[case]['score']
    if len(logs)==36:assert set(counts)=={r['id']for r in recs if r['choice']is not None}
    assert sum(counts.values())==len(reviews)
    for r in read_csv('native_summary'):
        sub=[d for d in detail.values()if d['mode']==r['mode']and r['group']in ('all',d['opponent'],d['seat'])]
        assert len(sub)==int(r['games'])
        for k in ('baseline','score','delta'):assert abs(fmean(int(d[k])for d in sub)-float(r[k]))<1e-6
        for k in ('asks','changed','saved','spoiled','instant','rest'):
            assert sum(int(d[k])for d in sub)==int(r[k])
        assert int(r['instant'])==2*(int(r['saved'])-int(r['spoiled']))
    for mode in ['never','miss','three','periodic']:
        s4=read_csv('s4_'+mode)
        assert len(s4)==50
        for idx,row in enumerate(s4,1):
            k=row['case'],row['mode']
            assert int(row['turn'])==idx and row['mode']==mode
            if (k+(idx,)) in reviews:
                rec=by_id[int(reviews[k+(idx,)]['receipt_id'])]
                assert row['verdict']=='abstain' and row['request']==rec['request']
            else:assert row['verdict']=='accepted' and not row['request']
    for stem,n in [('fixed',16),('stress',64)]:
        pairs=read_csv(stem+'_pairs')
        for r in read_csv(stem+'_summary'):
            sel=[x for x in pairs if x['noise']==r['noise'] and x['mode']==r['mode']]
            def cases(branch):
                if stem=='fixed':return {q['pair']for q in sel if q['branch']==branch and int(q['review_count'])}
                return {q['pair']for q in sel if int(q[branch])}
            assert len(set(x['pair']for x in sel))==n
            for b in ('stable','switch'):
                assert len(cases(b))==int(r[b+('_reviewed'if stem=='fixed'else'')])
            assert len(cases('switch')-cases('stable'))==int(r['switch_only'])
    print('PASS:',len(logs)+12,'native games,',len(reviews),'reviews,',len(impacts),'changes, 200 stock S4 turns')
    print('PASS: 32 paired diagnostics and 128 new local synthetic pairs')
    paid=json.loads((DEV/'billing_check.json').read_bytes())
    assert paid['matched'] and paid['paid']==cost['paid']==paid['balance_checks'][-1]['matched_completions']
    assert paid['balance_checks'][-1]['debit_usd']==cost['wallet_difference']
    appendix=ROOT/'rate_control'
    alt=[json.loads(r) for r in (appendix/'trajectories.jsonl').read_bytes().splitlines()]
    assert len({(r['mode'],r['rep'],r['case'])for r in alt})==len(alt)==32*3*12
    for r in alt:
        role=base[r['case']]['evaluated_seat']
        assert len(r['own'])==len(r['other'])==50 and set(r['flipped'])<=set(r['asked'])
        assert sum(1 if (x==y)==(role=='seeker')else -1 for x,y in zip(r['own'],r['other']))==r['score']
    with (appendix/'summary.csv').open(encoding='utf-8-sig',newline='')as f:
        for r in csv.DictReader(f):
            data=[x for x in alt if x['mode']==r['mode'] and r['group']in (
                'all',base[x['case']]['other_roles'],base[x['case']]['evaluated_seat'])]
            assert len(data)==int(r['starts'])*32
            assert abs(fmean(x['score']for x in data)-float(r['matched']))<1e-6
    print('PASS: final wallet and supplementary action-change controls')


def deep():
    import native, fixed, replicate, analyze, coin, render, selection, diagnostics, audit_sources
    import support
    pins=json.loads((DEV/'pins.json').read_bytes())['design']
    for name in ('monitor.py','seat_rhs.py'):
        assert digest((support.COMPONENT/name).read_bytes())==pins['sources'][name]
    assert digest(Path(support.handoff.__file__).read_bytes())==pins['sources']['handoff.py']
    assert support.template().sha256==pins['program']
    check_csv('return_labels',audit_sources.route_summary(DEV))
    import visibility
    assert visibility.check(DEV)==json.loads((DEV/'visibility.json').read_bytes())
    from rate_control.rate import compute
    extra=ROOT/'rate_control'
    summary,blocks=compute(extra/'trajectories.jsonl')
    for name,data in (('summary',summary),('blocks',blocks)):
        with (extra/(name+'.csv')).open(encoding='utf-8-sig',newline='') as f:
            expected=[{k:''if v is None else str(v) for k,v in r.items()}for r in data]
            assert list(csv.DictReader(f))==expected
    print('PASS: matched change probabilities on 32 blocks of the same 12 starts')
    for name,rows in zip(('cost_by_arm','review_quality'),diagnostics.summarize(DEV)):check_csv(name,rows)
    check_csv('selection_summary',selection.summarize(DEV))
    check_csv('native_baseline',[native.audit(r)for r in read_jsonl('native_baseline')])
    for name,rows in zip(('fixed_summary','fixed_pairs','fixed_events','fixed_points'),fixed.compute(DEV)):
        check_csv(name,rows)
    for name,rows in zip(('stress_summary','stress_pairs'),replicate.compute(read_jsonl('stress'))):
        check_csv(name,rows)
    for name,rows in zip(('coin_summary','coin_replicates'),coin.stats(DEV)):check_csv(name,rows)
    for name,rows in zip(('native_summary','native_pairs','reviews'),analyze.analyze(DEV)):check_csv(name,rows)
    assert render.build(DEV)==(ROOT/'index.html').read_bytes()
    print('PASS: independently reconstructed public inputs, API hashes, costs, fixed metrics, controls and viewer')


if __name__=='__main__':
    quick()
    if sys.argv[1:]==['--deep']:deep()
