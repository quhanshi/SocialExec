"""Pilot game and review statistics; distinguish observed trajectories and common handoff prefixes."""
from model_fixed import *
from itertools import combinations

def games_and_reviews(jobs,receipts):
    bill={(t['c'],t['sig']):t for t in receipts if t['state']=='ok'}
    baseline=load(DATA/'prior.json')['p03']
    static={(g['case'],g['method']):g['score'] for g in load(DATA/'program_handoff.json')}
    observations={};reviews=[]
    for ident,g in jobs.items():
        if not ident.startswith('native/'):continue
        k=g['case'];arm=g['arm']
        rows=[]
        for j,t in enumerate(g['turns'],1):
            if 'answer'not in t:continue
            x=t['packet'];a=t['answer'];e=t['event']
            s=x['evidence']
            original=x['p'] if x['p'] is not None else .5
            z=bill[ident,a['attempts'][-1]]
            y=e['opponent_choice']
            mover=a['action']
            p=a['p1'];role=g['role']
            candidate=x['candidate']
            win=lambda action:int((action==y)==(role=='seeker'))
            agree=lambda q:None if abs(q-.5)<1e-12 else int((mover==int(q>.5))==(role=='seeker'))
            rows.append(dict(case=k,role=role,opponent=g['opponent'],arm=arm,turn=j,view_hash=t['view_hash'],
                  first=int(not rows),trigger=x['trigger'],model=z['model'],attempts=len(a['attempts']),q=t['q'],y=y,
                  p=p,changed=int(a['changed']),move=mover,old_action=candidate,old_p=x['p'],factor=s['factor'],
                  dynamic=s['p'],static=s['static'],override=int(mover!=candidate),won=win(mover),base_won=win(candidate),
                  corrected=int(win(mover)>win(candidate)),spoiled=int(win(mover)<win(candidate)),
                  immediate=e['my_payoff']-(2*win(candidate)-1),coherent=agree(p),optimal=agree(t['q']),
                  align_static=agree(s['static']),align_dynamic=agree(s['p']),
                  brier=(p-y)**2,mse=(p-t['q'])**2,base_mse=(original-t['q'])**2,
                  dynamic_mse=(s['p']-t['q'])**2,static_mse=(s['static']-t['q'])**2))
        reviews.extend(rows)
        observations[k,arm]=dict(score=g['score'],n=len(rows),overrides=sum(z['override']for z in rows),
             corrected=sum(z['corrected']for z in rows),spoiled=sum(z['spoiled']for z in rows))
    summary=[]
    for case,base in sorted(baseline.items()):
        p=dict(case=case,seed=case[4:7],role=case.split('_')[2],opponent=case.split('_')[3],P03=base,
               static=static[case,'static'],dynamic=static[case,'dynamic'])
        for k in LABELS:
            r=observations.get((case,k),{})
            p[k]=r.get('score')
            for name in ('n','overrides','corrected','spoiled'): p[k+'_'+name]=r.get(name)
        p['complete']=int(all(p[a] is not None for a in LABELS))
        summary.append(p)
    return summary,reviews

def payoff(rows):
    res=[];effects=[]
    scopes=[('all',rows)]+[(opp,[r for r in rows if r['opponent']==opp])for opp in ('ToM2','WSLS')]
    scopes+=[('without_'+s,[r for r in rows if r['seed']!=s])for s in ('s03','s04','s05')]
    for g,u in scopes:
        common=[r for r in u if r['complete']]
        for a in (*LABELS,'P03','static','dynamic'):
            available=[r for r in u if r[a] is not None]
            res.append(dict(group=g,method=a,offered=len(u),n=len(available),common_n=len(common),
                  mean=mean(r[a]for r in available),common_mean=mean(r[a]for r in common),
                  vs_P03=mean(r[a]-r['P03']for r in common),
                  **{('reviews'if k=='n' else k):sum(r[a+'_'+k]for r in available) if a in LABELS else None for k in ('n','overrides','corrected','spoiled')}))
        for a,b in (*COMPS,('A','P03'),('S','P03'),('E','P03'),('S','static'),('E','dynamic')):
            v=[r for r in u if r[a]is not None and r[b]is not None]
            effects.append(dict(group=g,method=a,reference=b,n=len(v),delta=mean(r[a]-r[b]for r in v),
                **wtl(r[a]-r[b]for r in v),common_n=len(common),common_delta=mean(r[a]-r[b]for r in common)))
    return res,effects

def decisions(v):
    summary=[];common=[]
    for (case,turn,h),t in group(v,'case','turn','view_hash'):
        matching=len(t)==3
        if matching:
            assert {z['arm'] for z in t}==set(LABELS)
            assert len({(z['old_action'],z['old_p'],z['trigger'],z['q'],z['y'],z['dynamic'])for z in t})==1
            same_name=int(len({z['model']for z in t})==1)
            for z in t:common.append(dict(**z,same_name=same_name))
    for scope,items in [('actual',v),('common',common),('first_common',[r for r in common if r['first']]),
              ('same_receipt',[r for r in common if r['same_name']])]:
        for label in ('all','ToM2','WSLS'):
            for (arm,),z in group([x for x in items if label=='all'or x['opponent']==label],'arm'):
                summary.append(dict(scope=scope,group=label,method=arm,n=len(z),cases=len({r['case']for r in z}),
                    **{k:sum(y[k]for y in z)for k in ('changed','override','won','base_won','corrected','spoiled','immediate')},
                    coherent_n=sum(t['coherent']is not None for t in z),
                    **{k:mean(y[k]for y in z)for k in ('mse','brier','coherent','optimal','align_dynamic','align_static','base_mse','static_mse','dynamic_mse')}))
    return summary,common

def split_paths(jobs):
    out=[]
    games={(v['case'],v['arm']):v for v in jobs.values() if 'turns'in v}
    for case in sorted({k[0]for k in games}):
        for a,b in COMPS:
            if (case,a)not in games or (case,b)not in games:continue
            v=games[case,a];u=games[case,b]
            pairs=list(zip(v['turns'],u['turns']))
            where=next((j for j,(x,y)in enumerate(pairs)if x['event']['my_choice']!=y['event']['my_choice']),None)
            if where is None:assert v['score']==u['score']
            else:
                x,y=pairs[where]
                assert x['view_hash']==y['view_hash'] and x['packet']==y['packet'] and 'answer'in x and 'answer'in y
                assert x['event']['opponent_choice']==y['event']['opponent_choice']
            diff=v['score']-u['score']
            first=0 if where is None else pairs[where][0]['event']['my_payoff']-pairs[where][1]['event']['my_payoff']
            out.append(dict(case=case,method=a,reference=b,first_diff=where+1 if where is not None else None,delta=diff,current=first,after=diff-first))
    return out

def make_native(jobs,receipts):
    games,v=games_and_reviews(jobs,receipts)
    s,d=payoff(games)
    z,q=decisions(v)
    return dict(games=games,native_summary=s,native_effects=d,reviews=v,review_summary=z,
                common_reviews=q,splits=split_paths(jobs))
