"""Same public prefix, same choice set, with/without the paired prediction record."""
from scores import *

def route_map(receipts):
    return {(t['c'],t['sig']):t['model']for t in receipts if t['state']=='ok'}

def context_table(paired,receipts):
    chosen={}
    routes=route_map(receipts)
    for item in paired:
        who=item['id']
        k,h=who.rsplit('/',1)
        if who in chosen:continue
        active=item['prior']['active']
        previous=item['prior']['previous']
        visible=item['pick_shown']
        hidden=item['pick_hidden']
        rs=routes[k,h]
        rh=routes[k,item['hidden_hash']]
        chosen[who]=dict(id=who,case=item['case'],kind=item['kind'],first_path=item['path'],at=item['at'],
           n=item['n'],past_winner=item['earlier'],active_brier=active['brier'],previous_brier=previous['brier'],
           active_hits=active['hits'],active_directed=active['directed'],previous_hits=previous['hits'],
           previous_directed=previous['directed'],hidden=hidden,shown=visible,
           hidden_result=item['result_hidden']['result'],shown_result=item['result_shown']['result'],
           hidden_action=item['hidden_action'],shown_action=item['shown_action'],
           hidden_p1=item['hidden_p1'],shown_p1=item['shown_p1'],
           different_selection=int(hidden!=visible),
           different_version=int(item['result_hidden']['version']!=item['result_shown']['version']),
           different_action=int(item['hidden_action']!=item['shown_action']),
           different_p=int(abs(item['hidden_p1']-item['shown_p1'])>1e-9),hidden_model=rh,shown_model=rs,
           same_model=int(rh==rs),future=int(len(item['trace'])>0))
    return sorted(chosen.values(),key=lambda x:x['id'])

def groups(t):
    yield 'all'
    yield t['kind']
    yield 'receipt_same' if t['same_model'] else 'receipt_diff'
    yield 'past_'+t['past_winner']
    if t['kind']=='native':yield NATIVE[t['case']]['other_roles']

def context_summary(data):
    out=[]
    for group in sorted({s for r in data for s in groups(r)}):
        rows=[r for r in data if group in groups(r)]
        strict=[r for r in rows if r['past_winner']!='tie']
        summary=dict(group=group,n=len(rows),cases=len({r['case']for r in rows}),
            strict=len(strict),**{k:sum(t[k]for t in rows) for k in
            ('different_action','different_p','different_selection','different_version','same_model','future')})
        for arm in ('hidden','shown'):
            summary.update({arm+'_'+cmd:sum(r[arm]==cmd for r in rows) for cmd in ('active','previous','reset','write')})
            summary[arm+'_past_best']=sum(r[arm]==r['past_winner'] for r in strict)
            summary[arm+'_past_worse']=sum(r[arm]!=r['past_winner'] and r[arm] in ('active','previous')for r in strict)
        summary['to_best']=sum(r['hidden']!=r['past_winner']==r['shown']for r in strict)
        summary['away_from_best']=sum(r['shown']!=r['past_winner']==r['hidden']for r in strict)
        out.append(summary)
    return out

def follow_tables(paired,data):
    info={r['id']:r for r in data}
    raw=[];windows=[];forks=[]
    for r in paired:
        v=info[r['id']]
        meta=dict(id=r['id'],kind=r['kind'],group=r['group'],path=r['path'],case=r['case'],at=r['at'],
             past_winner=v['past_winner'],hidden=v['hidden'],shown=v['shown'],same_model=v['same_model'],
             different_version=v['different_version'])
        for j,rec in enumerate(r['trace'],1):
            x=dict(**meta,step=j,turn=rec['at'],q=rec['q'],y=rec['y'])
            for n,p in rec['values'].items():
                x[n+'_p']=p[1];x[n+'_action']=p[0];x[n+'_status']=p[3]
                x[n+'_brier']=mse(p[1],rec['y']);x[n+'_mse']=mse(p[1],rec['q'])
            x['d_brier']=x['shown_brier']-x['hidden_brier']
            x['d_mse']=delta(x['shown_mse'],x['hidden_mse'])
            raw.append(x)
        for h in (2,4,8):
            block=r['trace'][:h]
            if not block:continue
            w=dict(**meta,limit=h,length=len(block),changed_advice=sum(t['values']['shown'][0]!=t['values']['hidden'][0]for t in block))
            for method in ('active','previous','hidden','shown'):
                w[method+'_brier']=avg(mse(t['values'][method][1],t['y']) for t in block)
                w[method+'_mse']=avg(mse(t['values'][method][1],t['q']) for t in block)
            w['d_brier']=w['shown_brier']-w['hidden_brier']
            w['d_mse']=delta(w['shown_mse'],w['hidden_mse'])
            windows.append(w)
            if r['kind']=='native':
                a,b=(r['branches'][k][:h]for k in ('hidden','shown'))
                assert len(a)==len(b)==len(block)
                old,new=(sum(t['event']['my_payoff'] for t in branch)for branch in (a,b))
                # Score only the shared-prefix reviewer move and the following at most h turns.
                immediate=0
                old_alt=old
                if 'alternative_current' in r:
                    immediate=-2*r['alternative_current']['my_payoff']
                    old_alt=sum(t['my_payoff'] for t in r['alternative_tail'][:h])
                forks.append(dict(**meta,limit=h,length=len(a),hidden_score=old,shown_score=new,gain=new-old,
                   immediate=immediate,action_tail=old-old_alt,combined=immediate+new-old_alt,
                   different_auto=sum(x['event']['my_choice']!=y['event']['my_choice']for x,y in zip(a,b))))
    return raw,windows,forks

def strata(x):
    if x['kind']=='native':yield 'native'
    yield x['group']
    if x['same_model']:yield x['group']+'_same_receipt'
    if x['different_version']:yield x['group']+'_changed'
    if x['kind']=='native' and x['same_model']:yield 'native_same_receipt'
    if x['kind']=='native' and x['different_version']:yield 'native_changed'

def future_summary(windows,live=False):
    out=[]
    for group in sorted({s for t in windows for s in strata(t)}):
        for k in (2,4,8):
            for scope in ('available','complete'):
                sub=[x for x in windows if x['limit']==k and group in strata(x)and(scope=='available'or x['length']==k)]
                if not sub:continue
                r=dict(group=group,limit=k,scope=scope,n=len(sub),steps=sum(t['length']for t in sub),
                    cases=len({x['case']for x in sub}),different_version=sum(t['different_version']for t in sub))
                if live:
                    r.update({n:avg(t[n]for t in sub)for n in ('hidden_score','shown_score','gain')})
                    r.update(wtl(t['gain']for t in sub))
                    r['different_trajectories']=sum(t['different_auto']>0 for t in sub)
                    r['immediate']=avg(t['immediate']for t in sub)
                    r['action_tail']=avg(t['action_tail']for t in sub)
                    r['combined']=avg(t['combined']for t in sub)
                else:
                    r.update({n:avg(t[n]for t in sub)for n in ('hidden_mse','shown_mse','d_mse','hidden_brier','shown_brier','d_brier','active_mse','previous_mse')})
                    r.update(wtl(-t['d_mse']for t in sub if t['d_mse'] is not None))
                    r['changed_advice']=sum(t['changed_advice']for t in sub)
                out.append(r)
    return out
