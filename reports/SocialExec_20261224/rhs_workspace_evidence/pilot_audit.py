"""Rebuild public request bytes from the small audit archive. No provider/project imports."""
from payload import *
from component.rhs_view import signal
from recovery_wire import extended
from decimal import Decimal
from openings import q_for
from collections import defaultdict

def public_c(role,bits):
    rows=[dict(round=j,my_choice=a,opponent_choice=b,my_payoff=1 if (a==b)==(role=='seeker')else -1) for j,(a,b)in enumerate(bits,1)]
    return dict(role=role,round=len(bits)+1,round_no=len(bits)+1,seat=role,people=['seeker','hider'],max_rounds=50,
             cumulative_payoff=sum(t['my_payoff']for t in rows),round_history=rows)

def fixed_inputs():
    rows=load(DATA/'pilot_inputs.json')
    cases={r['case']:r for r in chosen()}
    states={}
    for v in rows:
        c,b,a=v['case'],v['group'],v['age']
        z=cases[c];n=z['s']+a-1
        h=list(zip(z['focal'][:n],z[b][:n]))
        assert v['role']==z['role']and h==list(map(tuple,v['history']))
        assert v['view_hash']==sha(dump(public_c(v['role'],h)))
        s=signal(h)
        assert s==v['evidence']
        states[c,b,a]=(z['role'],h,v['base'],s)
    assert len(states)==len(rows)==128
    assert set(states)=={(c,b,a)for c in cases for b in BRANCHES for a in AGES}
    return states

def check_pilot(jobs,receipts,private=False):
    states=fixed_inputs()
    valid={(r['c'],r['sig']):r for r in receipts if r['state']=='ok'}
    assert len(valid)==sum(r['state']=='ok'for r in receipts)
    seen=set()
    must={'/'.join(('fixed',c,k,b,str(a)))for c,b,a in states for k in ARMS}
    must.update('native/'+c+'/'+k for c in load(DATA/'prior.json')['p03'] for k in ARMS)
    assert len(must)==420 and set(jobs)<=must
    calls=0
    def verify(ident,k,args,answer):
        nonlocal calls
        calls+=1
        assert 1<=len(answer['attempts'])<=3
        stage='first'
        for j,sig in enumerate(answer['attempts']):
            r=valid[ident,sig]
            assert (ident,sig) not in seen
            seen.add((ident,sig))
            assert r['http']==200 and r['model'] in {'deepseek-v4.1-flash-1214','deepseek-v4-1-flash-261214'}
            if j==2:
                assert stage=='length' and r['stage']=='supplement'
                assert all(valid[ident,s]['finish']=='length' for s in answer['attempts'][:2])
                if private:assert all(valid[ident,s]['answer']==''for s in answer['attempts'][:2])
                else:assert all(valid[ident,s]['empty'] for s in answer['attempts'][:2])
                msg=extended(wire(k,*args,'length'))
            else:
                assert r['stage']==stage
                msg=wire(k,*args,stage)
            assert sha(msg)==sig
            if private: assert msg==r['body']
            parsed=json.loads(msg)
            assert parsed['model']==MODEL
            assert not any(q in msg for q in ('rhs_s0','q_truth','WSLS','ToM2','strategy.py','env_seed','def predict','noise','opponent_identity'))
            usr=json.loads(parsed['messages'][1]['content'])
            allowed=set(['role','history','initial_p'])
            if k in ('S','E'):allowed.update(['counts_by_my_previous','pooled_p'])
            if k=='E':allowed.update(['change_ratio','mixed_p'])
            assert set(usr)==allowed
            assert usr['role']==args[0] and list(map(list,args[1]))==[t[:2]for t in usr['history']]
            if j==len(answer['attempts'])-1:
                v={q:answer[q]for q in ('p1','changed','action')}
                assert parse(dump(v))==v
                if private:assert parse(r['answer'])==v
                else:assert r['result_sha']==sha(dump(v))
            stage='length' if r['finish']=='length' else 'format'
    games=fx=turn_count=0
    for ident,v in jobs.items():
        arm=v['arm']
        if ident.startswith('fixed/'):
            name=v['case'],v['group'],v['age']
            assert ident=='/'.join(['fixed',name[0],arm,name[1],str(name[2])])
            verify(ident,arm,states[name],v['answer'])
            fx+=1
            continue
        games+=1
        assert ident=='native/'+v['case']+'/'+arm and len(v['turns'])==50
        assert v['case'].endswith('_'+v['role']+'_'+v['opponent'])
        bits=[];score=0;automatic=streak=0;pending=None
        for i,t in enumerate(v['turns'],1):
            turn_count+=1
            p=t['packet'];e=t['event']
            assert t['view_hash']==sha(dump(public_c(v['role'],bits)))
            streak=streak+1 if pending is not None and pending!=bits[-1][1]else 0
            cause='both' if streak>=2 and automatic==8 else 'error' if streak>=2 else 'period'if automatic==8 else None
            assert p['trigger']==cause
            assert p['directed']==(None if p['p'] is None else p['candidate'] if v['role']=='seeker' else 1-p['candidate'])
            if cause:
                assert p['evidence']==signal(bits)
                verify(ident,arm,(v['role'],bits,p['p'],p['evidence']),t['answer'])
                selected=t['answer']['action'];streak=automatic=0;pending=None
            else:
                assert 'answer' not in t and p['evidence'] is None
                selected=p['candidate'];automatic+=1;pending=p['directed']
            a,y=e['my_choice'],e['opponent_choice']
            assert a==selected and e['round']==i and e['my_payoff']==(1 if (a==y)==(v['role']=='seeker')else -1)
            bits.append((a,y));score+=e['my_payoff']
        assert score==v['score']
    for (case,),vv in group([g for g in jobs.values() if 'turns'in g],'case'):
        if len(vv)<2:continue
        for ts in zip(*(z['turns']for z in vv)):
            assert all(t['packet']==ts[0]['packet'] and t['view_hash']==ts[0]['view_hash']
                       and t['q']==ts[0]['q'] and t['event']['opponent_choice']==ts[0]['event']['opponent_choice'] for t in ts)
            if len({t['event']['my_choice'] for t in ts})!=1:break
    return dict(native=games,fixed=fx,turns=turn_count,requests=len(receipts),successful=len(valid),
               answers=calls,used=len(seen),unassigned=len(valid)-len(seen),missing=sorted(must-set(jobs)))

def verify():
    jobs=load(DATA/'pilot_jobs.json')
    receipts=load(DATA/'pilot_receipts.json')
    summary=check_pilot(jobs,receipts)
    assert summary==load(DATA/'pilot_check.json')
    value=load(DATA/'pilot_billing.json')
    assert Decimal(value['drop'])<=Decimal('1.75') and Decimal(value['combined'])<=3
    assert Decimal(value['drop'])+Decimal(value['previous'])==Decimal(value['combined'])
    assert value['active']<=12 and value['protected']<=1.75
    assert Decimal(value['estimate'])==sum((Decimal(t['expected']) for t in receipts if t['state']=='ok'),Decimal(0))
    assert Decimal(value['quoted'])==sum((Decimal(t['usd']) for t in receipts if t['state']=='ok'),Decimal(0))
    print(dump({**summary,'missing':len(summary['missing']),'drop':value['drop']}))

if __name__=='__main__':verify()
