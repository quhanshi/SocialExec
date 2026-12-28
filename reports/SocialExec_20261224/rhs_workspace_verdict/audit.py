"""Rebuild model messages and monitor records from decisions and prefixes; no network or generated code."""
from common import *
from requests_local import review_turn

def scorecard(items):
    # Recomputed independently of the live guest implementation.
    assert 1<=len(items)<=8
    result={'n':len(items),'rounds':[]}
    for t in items:
        x=t['packet']
        result['rounds'].append([x['turn'],t['event']['opponent_choice'],round(x['p1'],8),round(x['other'][1],8)])
    for i,label0 in enumerate(['active','previous']):
        losses=[];directed=hits=no_prob=0
        for t in items:
            y=t['event']['opponent_choice']
            x=t['packet']
            p,b,s=x['other'][1:] if i else (x['p1'],x['forecast'],x['status'])
            losses.append((p-y)**2)
            if b is not None:
                directed+=1;hits+=int(y==b)
            elif s!='tie':no_prob+=1
        result[label0]=dict(hits=hits,directed=directed,no_probability=no_prob,brier=round(fmean(losses),8))
    return result

def caseset():
    v={f'native/{c}/{a}/play'for c in NATIVE for a in ARMS}
    v.update(f'fixed/{c}/{a}/{b}'for c in FIXED for b in BRANCHES for a in ARMS)
    return v

def validate(games,requests,probes,strict=True):
    paths={path(g):g for g in games}
    assert len(games)==len(paths) and set(paths)<=caseset()
    if strict:assert set(paths)==caseset()
    req={(r['c'],r['sig']):r for r in requests if r['state']=='ok'}
    assert len(req)==sum(r['state']=='ok'for r in requests)
    used=Counter();stats=Counter()
    def verify_call(k,arm,ctx,response):
        tries=response['attempts']
        assert 1<=len(tries)<=2
        for j,sig in enumerate(tries):
            r=req[k,sig]
            assert r['stage']==('first' if j==0 else retry)
            payload=wire(arm,*ctx,r['stage'])
            assert sha(payload)==sig and ('body' not in r or r['body']==payload)
            user=json.loads(json.loads(payload)['messages'][1]['content'])
            assert ('paired_results'in user)==(arm=='D' and ctx[1]['comparison'] is not None)
            assert not any(w in payload for w in ('def advise','rhs_s0','q_truth','env_seed','strategy.py','s_target'))
            assert r['model'] in (MODEL,'deepseek-v4-1-flash-261214')
            if j==len(tries)-1:
                parsed={k:response[k]for k in ('action','patch','p1')}
                if 'answer'in r:assert parse(arm,r['answer'])==parsed
                if 'result_sha'in r:assert sha(dump(parsed))==r['result_sha']
            else:
                retry='length' if r['finish']=='length' and r.get('empty',not (r.get('answer')or'').strip()) else 'format'
            used[k,sig]+=1
    for g in games:
        role,arm=g['evaluated_seat'],g['arm']
        fixed=g['kind']=='fixed'
        if fixed:
            z=FIXED[g['case']]
            assert role==z['role'] and len(g['turns'])==z['s']+8
        else:
            assert all(g[k]==v for k,v in NATIVE[g['case']].items())
            assert len(g['turns'])==50
        n=streak=0;active='base';prior=None
        block=[]
        pending=None
        for i,(c,t) in enumerate(zip(publics(g),g['turns']),1):
            e=t['event'];x=t['packet']
            stats['turns']+=1
            assert i==c['round']==x['turn']==e['round']
            assert x['version']==active and x['backup']==prior
            assert (x['other'] is None)==(prior is None)
            assert 0<=t['p1']<=1 and 0<=x['p1']<=1
            if fixed:assert e==event(z,g['branch'],i)
            else:assert t['action']==e['my_choice']
            assert e['my_payoff']==net(e['my_choice'],e['opponent_choice'],role)
            seen=c['round_history'][-1]['opponent_choice'] if pending is not None else None
            streak=streak+1 if pending is not None and pending!=seen else 0
            due=n==8
            error=streak==2
            cause='both' if error and due else 'error' if error else 'period' if due else None
            assert x['cause']==cause
            if cause:
                stats['reviews']+=1
                assert x['move'] is None and 'change'in t
                assert x['receipt']==dict(after=i-1,forecast=pending,revealed=seen,consecutive_misses=streak)
                expected=scorecard(block) if prior is not None else None
                assert expected==x['comparison'] and x['show']==(arm=='D' and expected is not None)
                if expected:
                    stats['paired_reviews']+=1
                    stats['visible_reviews']+=int(x['show'])
                    stats['settled_forecasts']+=2*expected['n']
                    assert expected['rounds'][-1][0]==i-1
                if changed(t):prior,active=active,t['change']['version']
                assert t['change']['backup']==prior
                n=streak=0;pending=None;block=[]
            else:
                assert 'change' not in t and x['receipt'] is None and x['comparison'] is None and not x['show']
                assert t['action']==x['candidate']==x['move'] and t['p1']==x['p1']
                n+=1;pending=x['forecast'];block.append(t)
        for t,ctx in contexts(g):verify_call(key(g),arm,ctx,t)
        if not fixed:assert g['score']==sum(t['event']['my_payoff']for t in g['turns'])
        elif g['branch']=='stable' and path(g)[:-6]+'switch' in paths:
            alt=paths[path(g)[:-6]+'switch']['turns']
            u=g['turns']
            assert u[:z['s']-1]==alt[:z['s']-1]
            before=lambda item:{k:v for k,v in item.items() if k!='event'}
            assert before(u[z['s']-1])==before(alt[z['s']-1])
            stats['paired_prefixes']+=1
    for g in games:
        if g['arm']!='D':continue
        alt=paths.get(path(g).replace('/D/','/R/'))
        if alt is None:continue
        stats['arm_pairs']+=1
        for t,r in zip(g['turns'],alt['turns']):
            if t['packet']['comparison'] is not None:
                assert not r['packet']['show'] and t['packet']['show']
                assert {**t['packet'],'show':False}==r['packet']
                assert t['c_hash']==r['c_hash'] and t['attempts'][0]!=r['attempts'][0]
                stats['exposed_pairs']+=1
                break
            assert t==r
    active=set(used)
    todo=copies(games)
    assert len(set(p['context']for p in probes))==len(probes)
    for p in probes:
        k,ctx=todo[p['context']]
        verify_call(k,'R',ctx,p)
        stats['probe_reuse']+=int((k,p['attempts'][0])in active)
    if strict:
        assert len(probes)==len(todo)
        assert set(used)==set(req)
    return dict(stats,paths=len(paths),missing=sorted(caseset()-set(paths)),targets=len(todo),
           probes=len(probes),successful_calls=len(req),used_calls=len(used),cache_hits=sum(used.values())-len(used),
           orphaned=len(set(req)-set(used)))

def verify():
    g=lines(DATA/'games.jsonl')
    r=lines(DATA/'receipts.jsonl')
    p=lines(DATA/'copies.jsonl')
    saved=json.loads((DATA/'audit.json').read_bytes())
    assert validate(g,r,p,strict=not saved['missing'] and saved['targets']==len(p))==saved
    print(dump(saved))
if __name__=='__main__':verify()
