"""Stand-alone integrity checks. No model, subprocess, project imports or generated code."""
from pathlib import Path
from decimal import Decimal
from collections import Counter
from statistics import fmean
from math import isclose
import json,csv,hashlib
HERE=Path(__file__).resolve().parent

def read(k):return json.loads((HERE/k).read_bytes())
def rows(k):return [json.loads(s)for s in (HERE/k).read_text('utf8').splitlines()]
def table(k):
    with (HERE/k).open(encoding='utf-8-sig',newline='')as h:return list(csv.DictReader(h))
def ident(g):return '/'.join([g['kind'],g['case'],g['arm'],g.get('branch','play')])
def sha(b):return hashlib.sha256(b).hexdigest()
def asbytes(z):return json.dumps(z,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False).encode()
def version(src):return None if src is None else sha(src.encode()) if src else 'base'
def confidence(a,b):return isclose(a,b,abs_tol=5.2e-9)
def verify():
    if not __debug__:raise SystemExit('Run without -O')
    if (HERE/'proof.csv').exists():
        entries=table('proof.csv')
        for r in entries:
            p=(HERE/r['file']).resolve()
            assert p.is_relative_to(HERE)
            b=p.read_bytes()
            assert len(b)==int(r['bytes']) and sha(b)==r['sha256'],r['file']
    manifest=read('data/manifest.json')
    assert sha(asbytes(manifest))==read('CLOSED')['pin']
    for k,d in manifest['sources'].items():
        if k=='gateway_fixed.py':continue
        assert any(f.is_file()and sha(f.read_bytes())==d for f in (HERE/k,HERE/'component'/k,HERE/'protocol'/(k+'.txt'))),k
    ledger=read('data/billing.json');wallet=read('data/wallet.json')
    assert ledger['budget']==2.3 and ledger['max_active']<=12 and ledger['protected_peak']<=2.3
    assert Decimal(wallet['actual_usd'])<=Decimal('2.30') and Decimal(wallet['two_batches_usd'])<=3
    assert Decimal(wallet['actual_usd'])+Decimal(ledger['previous'])==Decimal(wallet['two_batches_usd'])
    receipts=rows('data/receipts.jsonl')
    assert Counter(r['state']for r in receipts)==ledger['states']
    ok={(r['c'],r['sig']):r for r in receipts if r['state']=='ok'}
    assert all(r['model']in manifest['aliases']for r in ok.values())
    assert sum(Decimal(r['expected_usd'])for r in ok.values())==Decimal(ledger['estimate'])
    assert sum(Decimal(r['usd'])for r in ok.values())==Decimal(ledger['receipt'])
    assert Decimal(ledger['estimate'])+Decimal(wallet['unassigned_usd'])==Decimal(wallet['actual_usd'])
    cases={z['case']:z for z in read('pairs.json')}
    games=rows('data/games.jsonl')
    by_path={ident(g):g for g in games}
    assert len(by_path)==len(games)
    proof=read('data/audit.json')
    assert len(games)+len(proof['missing'])==88
    count=Counter();targets={};seen=set()
    def check_answer(k,t):
        for sig in t['attempts']:
            seen.add((k,sig))
            assert (k,sig)in ok
        r=ok[k,t['attempts'][-1]]
        assert r['result_sha']==sha(asbytes({k:t[k]for k in ['action','p1','patch']}))
    for g in games:
        native=g['kind']=='native'
        arm=g['arm']
        assert arm in ('D','R')
        count[g['kind']]+=1
        active='';previous=None
        active_errors=[];prior_errors=[];outcomes=[];bits=[]
        total=streak=0
        pending=None
        k=g['kind']+'/'+g['case']
        if native:assert len(g['turns'])==50
        else:
            z=cases[g['case']]
            assert g['evaluated_seat']==z['role'] and len(g['turns'])==z['s']+8
        for i,t in enumerate(g['turns'],1):
            count['turns']+=1
            x,e=t['packet'],t['event']
            assert x['turn']==i==e['round'] and x['version']==version(active) and x['backup']==version(previous)
            a,y=e['my_choice'],e['opponent_choice']
            assert e['my_payoff']==(1 if (a==y)==(g['evaluated_seat']=='seeker')else -1)
            total+=e['my_payoff']
            if native:assert t['action']==a
            else:assert a==z['focal'][i-1] and y==z[g['branch']][i-1]
            streak=streak+1 if pending is not None and pending!=bits[-1]else 0
            due=len(outcomes)==8
            note='both'if due and streak==2 else 'period'if due else 'error'if streak==2 else None
            assert x['cause']==note
            assert 0<=t['p1']<=1 and 0<=x['p1']<=1
            if note:
                count['reviews']+=1
                assert x['move']is None and x['receipt']['after']==i-1 and x['receipt']['forecast']==pending
                check_answer(k,t)
                assert x['show']==(previous is not None and arm=='D')
                m=x['comparison']
                if previous is not None:
                    count['records']+=1
                    assert m['n']==len(outcomes) and all(r[0]<i for r in m['rounds'])
                    assert m['rounds']==outcomes
                    assert confidence(fmean(active_errors),m['active']['brier'])
                    assert confidence(fmean(prior_errors),m['previous']['brier'])
                    if x['show']:
                        count['shown']+=1
                        targets[k+'/'+t['attempts'][0]]=t
                else:assert m is None
                status=t['change']['result']
                if status=='back':active,previous=previous,active
                elif status=='reset':active,previous='',active
                elif status=='install':active,previous=t['patch'],active
                else:assert status in ('keep','unchanged')or status.startswith('reject:')
                assert version(active)==t['change']['version'] and version(previous)==t['change']['backup']
                streak=0;pending=None
                outcomes=[];active_errors=[];prior_errors=[]
            else:
                assert t['action']==x['candidate']==x['move'] and t['p1']==x['p1']
                assert x['comparison']is None and not x['show']
                pending=x['forecast']
                row=[i,y,round(x['p1'],8),None]
                if previous is not None:
                    old=x['other'][1]
                    row[3]=round(old,8)
                    active_errors.append((x['p1']-y)**2)
                    prior_errors.append((old-y)**2)
                outcomes.append(row)
            bits.append(y)
        if native:assert g['score']==total
    copy={x['context']:x for x in rows('data/copies.jsonl')}
    assert set(copy)<=set(targets)
    assert len(copy)==proof['probes'] and len(targets)==proof['targets']
    for name,p in copy.items():check_answer(name.rsplit('/',1)[0],p)
    assert len(seen)==proof['used_calls'] and len(ok)-len(seen)==proof['orphaned']
    assert count['turns']==proof['turns'] and count['reviews']==proof['reviews']
    assert count['shown']==proof.get('visible_reviews',0)
    qpoints=0
    for r in table('tables/fixed_points.csv'):
        z=cases[r['case']];t=int(r['turn'])
        assert t==z['s']+int(r['age']) and int(r['age'])in(2,4,6,8)
        bit=z['focal'][t-2]^z['mode']^int(r['group']=='switch')
        q=1-z['noise']if bit else z['noise']
        assert q==float(r['q'])
        for arm in 'RD':
            x=by_path['/'.join(['fixed',r['case'],arm,r['group']])]['turns'][t-1]
            assert float(r[arm+'_p'])==x['p1']
            assert confidence((x['p1']-q)**2,float(r[arm+'_mse']))
            assert confidence((x['p1']-x['event']['opponent_choice'])**2,float(r[arm+'_brier']))
            qpoints+=1
    for r in table('tables/native_pairs.csv'):
        for a in 'RD':assert int(r[a])==by_path['native/'+r['case']+'/'+a+'/play']['score']
        assert int(r['delta'])==int(r['D'])-int(r['R'])
    matched=rows('data/paired.jsonl')
    assert {r['id']for r in matched}==set(copy)
    for z in matched:
        assert z['result_shown']==targets[z['id']]['change']
        assert z['hidden_action']==copy[z['id']]['action']
        if z['kind']=='native':
            assert len(z['branches']['shown'])==len(z['branches']['hidden'])==len(z['trace'])
            if z['trace']:
                assert z['branches']['shown'][0]['event']['opponent_choice']==z['branches']['hidden'][0]['event']['opponent_choice']
    if not proof['missing']:
        assert qpoints==256 and count['turns']==2928
        verify_choices(matched,by_path,copy,cases)
    print('OK',dict(count),'unique contexts',len(copy),'fixed predictions',qpoints,'USD',round(Decimal(wallet['actual_usd']),8))

def verify_choices(paired,paths,copies,cases):
    """Recompute the matches and follow-up figures independently of the reporting modules."""
    qnative={v['path']:v['qs'] for v in rows('data/native_q.jsonl')}
    longer={(t['path'],t['at']):t for t in rows('data/tail_fixed.jsonl')}
    picks={}
    groups={}
    continuation={h:[] for h in (2,4,8)}
    for p in paired:
        name=p['id']
        arm=paths[p['path']]
        i=p['at']
        t=arm['turns'][i-1]
        x=t['packet']
        assert x['show'] and t['attempts'][0]==name.split('/')[-1]
        assert p['prior']==x['comparison'] and x['backup']!=x['version']
        a,b=[p['prior'][k]['brier']for k in ('active','previous')]
        winner='tie' if abs(a-b)<1e-9 else 'active' if a<b else 'previous'
        assert winner==p['earlier']
        chosen=[]
        for key,answer in [('hidden',copies[name]),('shown',t)]:
            patch=answer['patch']
            ver={'keep':x['version'],'back':x['backup'],'reset':'base'}.get(patch,version(patch))
            assert p['result_'+key]['version']==ver and p[key+'_p1']==answer['p1']
            assert p[key+'_action']==answer['action'] and p[key+'_hash' if key=='hidden' else 'id'].endswith(answer['attempts'][0])
            label='active' if ver==x['version'] else 'previous' if ver==x['backup'] else 'reset' if ver=='base' else 'write'
            assert label==p['pick_'+key]
            chosen.append(ver)
        comp=(winner,p['pick_hidden'],p['pick_shown'],chosen[0]!=chosen[1])
        assert picks.setdefault(name,comp)==comp
        trace=p['trace']
        assert len(trace)==min(8,len(arm['turns'])-i)
        if p['kind']=='fixed':
            more=longer[p['path'],i]
            assert more['id']==name
            full=more['trace']
            assert full[:len(trace)]==trace and len(full)==8
        else:
            full=trace
            scores={}
            for k,v in p['branches'].items():
                scores[k]=[]
                for j,step in enumerate(v,1):
                    e=step['event']
                    win=(e['my_choice']==e['opponent_choice'])==(arm['evaluated_seat']=='seeker')
                    assert e['my_payoff']==(1 if win else -1) and e['round']==i+j
                    scores[k].append(e['my_payoff'])
            if trace:
                for h in continuation:
                    continuation[h].append(sum(scores['shown'][:h])-sum(scores['hidden'][:h]))
        for j,row in enumerate(full,i+1):
            assert row['at']==j
            if p['kind']=='fixed':
                v=cases[p['case']]
                bit=v['focal'][j-2]^v['mode']^int(p['group']=='switch' and j>=v['s'])
                q=1-v['noise'] if bit else v['noise']
                y=v[p['group']][j-1]
            else:
                q=qnative[p['path']][j-1]
                y=arm['turns'][j-1]['event']['opponent_choice']
            assert row['q']==q and row['y']==y
            for method in ['hidden','shown']:
                if p['pick_'+method]in ('active','previous'):
                    assert row['values'][method]==row['values'][p['pick_'+method]]
        for scope,w in [('registered',trace),('extend_fixed_only',full)]:
            if w:
                errors=tuple(fmean((z['values'][k][1]-z['q'])**2 for z in w)for k in ['hidden','shown'])
                groups.setdefault((scope,name),[]).append(errors)
    assert len(picks)==40 and len(paired)==44
    assert sum(old==w for w,old,new,diff in picks.values())==26
    assert sum(new==w for w,old,new,diff in picks.values())==33
    assert sum(d for w,h,s,d in picks.values())==9
    assert sum(h!=s and s=='previous' for w,h,s,d in picks.values())==7
    for h,values in continuation.items():
        r=next(t for t in table('tables/continuation_summary.csv')if t['group']=='native' and t['scope']=='available'and int(t['limit'])==h)
        assert len(values)==int(r['n']) and confidence(fmean(values),float(r['gain']))
        assert [sum(a>0 for a in values),values.count(0),sum(a<0 for a in values)]==[int(r[k])for k in ('better','same','worse')]
    for name0,k0 in [('window_summary','changed'),('selection_summary','extra_back'),('selection_summary','all')]:
        for r in table('tables/'+name0+'.csv'):
            if r['subset']!=k0 or int(r['limit'])!=8:continue
            values=[]
            for (scope,name),v in groups.items():
                w,old,new,diff=picks[name]
                if scope!=r['scope'] or (k0=='changed' and not diff):continue
                if k0=='extra_back' and not(old!=new=='previous'):continue
                values.append(tuple(fmean(x)for x in zip(*v)))
            assert len(values)==int(r['n'])
            assert all(confidence(fmean(s),float(r[k]))for s,k in zip(zip(*values),['hidden_mse','shown_mse']))
            assert sum(a>b+1e-9 for a,b in values)==int(r['better'])
            assert sum(b>a+1e-9 for a,b in values)==int(r['worse'])
    print('Matched choices, outcomes and conditional continuations verified')

if __name__=='__main__':verify()
