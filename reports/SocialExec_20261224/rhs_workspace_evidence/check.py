"""Check files, evidence, payoffs, inputs and billing offline. Standard library only."""
from common_io import *
from decimal import Decimal
from openings import fresh, all_cases
from payload import chosen, MODEL
from component.probe import forecast
from component.rhs_view import signal
from pilot_audit import public_c,verify,fixed_inputs
from model_scores import rounds
from review_impact import make as verify_forks
import math

if not __debug__:
    raise SystemExit('Use Python without -O')

def proof():
    manifest=HERE/'proof.csv'
    if not manifest.exists():return 'staging'
    rows=read_table(manifest)
    files={r['file'] for r in rows}
    assert len(files)==len(rows)
    for r in rows:
        f=HERE/r['file']
        assert f==f.resolve() and f.is_relative_to(HERE)
        b=f.read_bytes()
        assert len(b)==int(r['bytes']) and sha(b)==r['sha256'],r['file']
    for f in HERE.rglob('*'):
        if f.is_file() and '__pycache__'not in f.parts:
            assert f==manifest or f.relative_to(HERE).as_posix()in files, f.name
    return sha(manifest.read_bytes())

def pins():
    records=[load(DATA/(key+'.json'))for key in ('lock','pilot_lock','first_pass','prior')]
    local,pilot,first,prior=records
    assert load(HERE/'CLOSED')==dict(offline=sha(dump(local)),pilot=sha(dump(pilot)),sealed=True)
    assert local['parent']==PARENT_HASH==prior['parent']
    assert pilot['chosen']==[r['case'] for r in chosen()] and pilot['model']==MODEL
    assert pilot['cap']==1750000000 and pilot['reserve']==100000000 and pilot['concurrency']==12
    assert local['files']['PLAN.md']==PLAN_HASH
    for group0 in (local['files'],pilot['sources'],first['source']):
        for key,digest in group0.items():
            if key=='gateway_fixed.py':
                assert len(digest)==64
                continue  # Credential-bearing route never distributed. Only its digest is present.
            if key=='monitor.py':
                f=HERE/'component'/key
                if not f.exists():f=OLD/'component'/key
            else:
                f=HERE/key
                if not f.exists(): f=HERE/'protocol'/(key+'.txt')
            assert sha(f.read_bytes())==digest,key
    assert load(DATA/'fresh.json')==fresh()
    assert len(prior['old'])==16 and len(prior['p03'])==12
    assert len({tuple(t['focal'])for wave,rows in all_cases() for t in rows})==80

def check_signal(h,role,p):
    base=p['base']
    given=base[1] if p['base_explicit'] else None
    expected=forecast(h,role,base[0],given)
    assert p['view_hash']==sha(dump(public_c(role,h)))
    for name in ('base','dynamic','gated'):
        assert p[name][0]==expected[name][0]
        assert math.isclose(p[name][1],expected[name][1],rel_tol=0,abs_tol=1e-12)
    for name in ('base_explicit','fired'):assert p[name]==expected[name]
    if expected['factor'] is None:assert p['factor']is None
    else:assert math.isclose(p['factor'],expected['factor'],rel_tol=1e-12)
    return given

def local_scores():
    fx=load(DATA/'fixed.json')
    assert len(fx)==len({(r['case'],r['group'],r['age'])for r in fx})==640
    cases={s['case']:s for wave,rows in all_cases()for s in rows}
    observed=fixed_inputs()
    for r in fx:
        c,b,a=r['case'],r['group'],r['age']
        s=cases[c];n=r['turn']-1
        assert s['s']+a==n+1 and a in AGES and b in BRANCHES
        h=list(zip(s['focal'][:n],s[b][:n]))
        base=check_signal(h,s['role'],r['packet'])
        if (c,b,a)in observed:
            role,history,p,evidence=observed[c,b,a]
            assert role==s['role'] and h==history and p==base
    prior=load(DATA/'prior.json')['p03']
    for file,tag,methods in [('native','mode',('base','dynamic','gated')),('program_handoff','method',('static','dynamic'))]:
        games=load(DATA/(file+'.json'))
        assert len(games)==12*len(methods)
        assert {(g['case'],g[tag])for g in games}=={(k,m)for k in prior for m in methods}
        for g in games:
            role=g['role'];m=g[tag];h=[];score=0
            count=miss=0;pred=None
            for i,t in enumerate(g['turns'],1):
                e=t['event'];p=t['packet']
                if file=='native':
                    check_signal(h,role,p)
                    a=p[m][0]
                else:
                    assert t['view_hash']==sha(dump(public_c(role,h)))
                    miss=miss+1 if pred is not None and h[-1][1]!=pred else 0
                    cause='both' if miss>=2 and count==8 else 'period' if count==8 else 'error' if miss>=2 else None
                    assert p['trigger']==cause
                    a=p['candidate']
                    if cause:
                        assert p['evidence']==signal(h)
                        prob=p['evidence']['static' if m=='static' else 'p']
                        if abs(prob-.5)>1e-12:a=int(prob>.5)^int(role=='hider')
                        count=miss=0;pred=None
                    else:
                        assert p['evidence'] is None
                        count+=1;pred=p['directed']
                y=e['opponent_choice']
                assert a==e['my_choice'] and a in (0,1) and y in (0,1) and i==e['round']
                assert 0<=t['q']<=1 and e['my_payoff']==(1 if (a==y)==(role=='seeker')else -1)
                score+=e['my_payoff'];h.append((a,y))
            assert len(h)==50 and score==g['score']
            if m=='base':assert prior[g['case']]==score
    assert len(load(DATA/'forks.json'))==95

def recovery():
    first=load(DATA/'first_pass.json')
    statements=load(DATA/'pilot_receipts.json')
    final=load(DATA/'pilot_billing.json')
    assert [r['id']for r in statements]==list(range(1,len(statements)+1))
    assert final['states']==dict(Counter(r['state']for r in statements))
    orig=[r for r in statements if r['id']<=first['last_id']]
    extra=[r for r in statements if r['id']>first['last_id']]
    assert all(t['state']=='ok' and t['http']==200 for t in statements)
    assert not any(t['stage']=='supplement' for t in orig)
    assert Decimal(first['estimated'])==sum(Decimal(r['expected'])for r in orig)
    for r in (first,final):
        assert abs(Decimal(r['drop'])-Decimal(r['estimate' if r is final else 'estimated']))<Decimal('.00001')
    assert final['cap']==1.75
    eligible={x['c']:x for x in first['eligible']}
    assert set(eligible)==set(first['summary']['missing'])
    assert not (set(eligible)&set(first['jobs']))
    assert all(t['c'] in eligible for t in extra)
    for k,y in eligible.items():
        a,b=[r for r in orig if r['c']==k][-2:]
        assert a['sig']==y['first']and b['sig']==y['last']
        assert (a['stage'],b['stage'])==('first','length')
        assert all(t['empty']and t['finish']=='length'and t['result_sha']is None for t in (a,b))
        same=[r for r in extra if r['c']==k]
        if same:
            assert same[0]['stage']=='supplement' and same[0]['sig']==y['extra']
            assert sum(t['stage']=='supplement'for t in same)==1
            if k.startswith('fixed/'):assert len(same)==1
    phases=list(rounds())
    assert phases[0][0]=='primary'
    assert set(phases[-1][1])==set(load(DATA/'pilot_jobs.json'))
    assert len({(r['c'],r['sig'])for r in statements})==len(statements)
    verify()
    verify_forks()

def main():
    digest=proof()
    pins()
    local_scores()
    recovery()
    print(dump(dict(proof=digest,offline='OK',external='gateway hash recorded only')))
if __name__=='__main__':main()
