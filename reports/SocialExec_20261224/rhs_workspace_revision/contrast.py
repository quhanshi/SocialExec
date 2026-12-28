"""Paired fixed-history predictions, same-prefix version comparisons and native continuations."""
from scoring import *

def forecast_points(flat):
    by_id={(t['case'],t['arm'],t['group'],t['age']):t for t in flat
           if t['kind']=='fixed' and t['age'] in AGES}
    points=[]
    for case,z in FIXED.items():
        for branch in BRANCHES:
            for age in AGES:
                b,c=[by_id.get((case,arm,branch,age))for arm in ARMS]
                if b is None or c is None:continue
                same=('case','role','group','age','t','noise','q','other','base_p','base_explicit','base_action','public_hash')
                assert all(b[k]==c[k]for k in same)
                point={k:b[k]for k in same}
                for row in [b,c]:
                    point.update({row['arm']+'_'+k:row[k]for k in (
                        'p','explicit','mse','brier','program_p','program_mse','program_brier','program_explicit',
                        'automatic','version','action','correct','program_action')})
                point.update(base_mse=b['base_mse'],base_brier=b['base_brier'],
                    mse_delta=c['mse']-b['mse'],brier_delta=c['brier']-b['brier'],
                    p_delta=c['p']-b['p'],change_correct=c['correct']-b['correct'],
                    both_explicit=int(c['explicit'] and b['explicit']),
                    both_auto=int(c['automatic'] and b['automatic']))
                for arm in ARMS:
                    point[arm+'_aligned']=int((point[arm+'_p']-.5)*(point['q']-.5)>0)
                    point[arm+'_optimal']=int(point[arm+'_action']==(int(point['q']>.5)^int(point['role']=='hider')))
                points.append(point)
    return points

def fixed_summary(points):
    out=[]
    for target in BRANCHES:
        for noise in ('all',.1,.3):
            for age in ('all',*AGES):
                v=[t for t in points if t['group']==target and (noise=='all' or t['noise']==noise)
                   and (age=='all' or t['age']==age)]
                if not v:continue
                common=[t for t in v if t['both_explicit']]
                auto=[t for t in v if t['both_auto']]
                means={k:avg(t[k]for t in v)for k in ('base_mse','base_brier','B_mse','C_mse','B_brier','C_brier',
                    'B_program_mse','C_program_mse','B_program_brier','C_program_brier',
                    'B_explicit','C_explicit','B_aligned','C_aligned','B_optimal','C_optimal','mse_delta','brier_delta')}
                deltas=[avg(t['mse_delta']for t in items)for _,items in groupby(v,['case'])]
                out.append(dict(group=target,noise=noise,age=age,n=len(v),cases=len(deltas),
                       **means,**countsign(deltas,-1),same_prediction=sum(abs(t['p_delta'])<1e-10 for t in v),
                       both_explicit=len(common),common_B=avg(t['B_mse']for t in common),
                       common_C=avg(t['C_mse']for t in common),both_auto=len(auto),
                       auto_B=avg(t['B_mse']for t in auto),auto_C=avg(t['C_mse']for t in auto),
                       manual_B=sum(1-t['B_automatic']for t in v),manual_C=sum(1-t['C_automatic']for t in v)))
    return out
def paired_paths(points):
    data=[]
    for (case,),v in groupby(points,['case']):
        row=dict(case=case,noise=v[0]['noise'],role=v[0]['role'])
        if len(v)!=8:continue
        for branch in BRANCHES:
            a=[t for t in v if t['group']==branch]
            for k in ('B_mse','C_mse','B_brier','C_brier','mse_delta','brier_delta'):
                row[branch+'_'+k]=avg(t[k]for t in a)
        row['joint']=row['switch_mse_delta']<0 and row['stable_mse_delta']<=0
        data.append(row)
    return data

def shadow_contrasts(rows):
    result=[]
    for kind in ('native','fixed'):
        for group in ['all']+sorted({r['group']for r in rows if r['kind']==kind}):
            raw=[r for r in rows if r['kind']==kind and (group=='all' or r['group']==group)]
            if kind=='fixed' and group=='all':continue
            for scope in ('step','through','through_complete'):
                for age in range(1,9) if scope=='step' else AGES:
                    if scope=='step':items=[r for r in raw if r['step']==age]
                    elif scope=='through':items=[r for r in raw if r['step']<=age]
                    else:
                        eligible={(t['path'],t['at'])for t in raw if t['step']==age}
                        items=[r for r in raw if r['step']<=age and (r['path'],r['at'])in eligible]
                        if kind=='fixed' and group=='all':continue
                    if not items:continue
                    result.append(dict(kind=kind,group=group,scope=scope,k=age,n=len(items),
                        n_changed=sum(r['gain']!=0 for r in items),help=sum(r['gain']==1 for r in items),
                        hurt=sum(r['gain']==-1 for r in items),changed_p=sum(abs(r['old_p']-r['new_p'])>1e-10 for r in items),
                        old_mse=avg(r['old_mse']for r in items),new_mse=avg(r['new_mse']for r in items),
                        old_brier=avg(r['old_brier']for r in items),new_brier=avg(r['new_brier']for r in items),
                        active=sum(r['current']for r in items),auto_active=sum(r['current']*r['automatic']for r in items)))
    return result

def fork_scores(native):
    detail=[]
    for k,g in native.items():
        for e in g['forks']:
            new=e['new'];old=e['old']
            assert len(old)==len(new)==min(8,50-e['at'])
            u=[r['event']['my_payoff']for r in new]
            v=[r['event']['my_payoff']for r in old]
            row=dict(case=k,opponent=NATIVE[k]['other_roles'],role=NATIVE[k]['evaluated_seat'],at=e['at'],n=len(new),
                     old=sum(v),new=sum(u),delta=sum(u)-sum(v),first_disagreement=next((i for i,(a,b)
                        in enumerate(zip(old,new),1) if a['forecast'][0]!=b['forecast'][0]),None))
            row.update({f'delta_{i}':sum(u[:i])-sum(v[:i]) if len(u)>=i else None for i in AGES})
            detail.append(row)
    summary=[]
    for group in ('all','ToM2','WSLS'):
        eligible=[r for r in detail if (group=='all' or r['opponent']==group) and r['n']]
        for n in ['available',*AGES]:
            items=[r for r in eligible if n=='available'or r['n']>=n]
            deltas=[r['delta' if n=='available' else f'delta_{n}']for r in items]
            if deltas:
                summary.append(dict(group=group,k=n,n=len(deltas),impact=avg(deltas),total=sum(deltas),**countsign(deltas)))
    return detail,summary

def costs(receipts):
    out=[]
    for keys in (['arm'],['kind','arm'],['kind','group','arm'],['model','arm'],['stage']):
        data=[]
        for r in receipts:
            kind,case,arm=r['c'].split('/')
            name=NATIVE[case]['other_roles'] if kind=='native' else str(FIXED[case]['noise'])
            data.append(dict(r,kind=kind,case=case,arm=arm,group=name,model=r['model']or'no_response'))
        for key,v in groupby(data,keys):
            out.append(dict(axes='/'.join(keys),values='/'.join(key),requests=len(v),
                successes=sum(t['state']=='ok'for t in v),length=sum(t['finish']=='length'for t in v),
                input_tokens=sum(t['ni'] or 0 for t in v),output_tokens=sum(t['no'] or 0 for t in v),
                costs=str(sum(Decimal(t.get('usd')or'0')for t in v)),
                estimated_debit=str(sum(Decimal(t.get('expected_usd')or'0')for t in v))))
    return out
