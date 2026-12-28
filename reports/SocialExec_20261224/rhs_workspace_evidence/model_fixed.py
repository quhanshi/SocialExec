"""Fixed public prefixes, inference coverage and paired analysis by independent starting history."""
from pilot_audit import *
from controlled import alert_summary,intervals
from math import isclose

LABELS=('A','S','E')
COMPS=(('E','S'),('E','A'),('S','A'))

def states(jobs,receipts):
    archive=fixed_inputs()
    meta={t['case']:t for t in chosen()}
    records={(r['c'],r['sig']):r for r in receipts if r['state']=='ok'}
    out=[]
    for (case,b,a),args in sorted(archive.items()):
        role,h,base,s=args
        z=meta[case]
        t=z['s']+a
        q=q_for(z,b,t); y=z[b][t-1]
        data={}
        for k in LABELS:
            ident='/'.join(['fixed',case,k,b,str(a)])
            r=jobs.get(ident)
            if r:
                ans=r['answer']
                prior=records[ident,ans['attempts'][-1]]
                data[k]=(ans,prior['model'],len(ans['attempts']))
        complete=len(data)==3
        common=complete and len({v[1]for v in data.values()})==1
        for k in (*LABELS,'P03','static','dynamic','half','last4'):
            missing=k in LABELS and k not in data
            label=None;attempts=None
            if k in LABELS:
                if missing:
                    p=changed=move=None
                else:
                    r,label,attempts=data[k]
                    p,changed,move=r['p1'],int(r['changed']),r['action']
            else:
                p={'P03':base if base is not None else .5,'static':s['static'],'dynamic':s['p'],'half':.5,
                   'last4':mean(x[1]for x in h[-4:])}[k]
                changed=int(s['factor']>=3) if k=='dynamic' else None
                move=None
            win=None if move is None else int((move==y)==(role=='seeker'))
            maximize=None if move is None else int((move==int(q>.5))==(role=='seeker'))
            coherent=None if move is None or p==.5 else int((move==int(p>.5))==(role=='seeker'))
            err=(p-q)**2 if p is not None else None
            out.append(dict(case=case,role=role,noise=z['noise'],group=b,age=a,turn=t,method=k,
                p=p,changed=changed,move=move,missing=int(missing),explicit=int(not missing and(k!='P03'or base is not None)),
                common=int(complete),same_model=int(common),name=label,attempts=attempts,q=q,y=y,mse=err,
                brier=(p-y)**2 if p is not None else None,win=win,optimal=maximize,coherent=coherent,
                distance=abs(p-s['p']) if p is not None else None,cue=s['p'],factor=s['factor'],
                change_match=int(changed==int(s['factor']>=3)) if changed is not None else None,
                worst_error=max(q,1-q)**2 if missing else err))
    return out

def subsets(pts):
    valid={}
    for (c,),v in group(pts,'case'):
        assert len(v)==64
        valid[c]=all(r['common']for r in v)
    return valid

def aggregate(pts):
    valid=subsets(pts)
    out=[]
    for (method,b),v in group(pts,'method','group'):
        for scope,u in [('all',v),('common_points',[r for r in v if r['common']]),
                  ('common_cases',[r for r in v if valid[r['case']]]),
                  ('same_name',[r for r in v if r['same_model']])]:
            for noise in ('all',.1,.3):
                for age in ('all',2,4,6,8):
                    z=[r for r in u if noise in ('all',r['noise'])and age in ('all',r['age'])]
                    if not z:continue
                    paired=[r for r in z if not r['missing']]
                    out.append(dict(method=method,group=b,scope=scope,noise=noise,age=age,n=len(z),
                        cases=len({r['case']for r in z}),scored=len(paired),explicit=sum(t['explicit']for t in z),
                        flagged=sum(t['changed']or 0 for t in paired) if method in (*LABELS,'dynamic') else None,
                        **{key:mean(t[key] for t in paired) for key in ('mse','brier','win','optimal','coherent','distance','change_match')},
                        mse_min=sum(t['mse'] or 0 for t in z)/len(z),mse_max=mean(r['worst_error'] for r in z)))
    return out

def by_case(pts):
    complete=subsets(pts)
    rows=[];flags=[];path_flags=[]
    for (case,k,noise),items in group(pts,'case','method','noise'):
        scorable=k in (*LABELS,'dynamic')
        assert len(items)==8
        z=dict(case=case,noise=noise,method=k,common=int(complete[case]))
        times={};n=0
        for b in BRANCHES:
            v=[t for t in items if t['group']==b and not t['missing']]
            n+=len(v)
            ok=len(v)==4
            z[b+'_n']=len(v)
            for kk in ('mse','brier','win','optimal'):
                z[b+'_'+kk]=mean(t[kk] for t in v) if ok else None
            if scorable and ok:
                times[b]=min((t['age']for t in v if t['changed']),default=None)
                for a in AGES:
                    d=times[b]
                    path_flags.append(dict(case=case,noise=noise,method=k,group=b,age=a,
                        detected=int(d is not None and d<=a),delay=d if d is not None and d<=a else None))
            z['alert_'+b]=times.get(b)
        z['n']=n
        z['joint']=int(times['switch'] is not None and times['stable'] is None) if scorable and n==8 else None
        rows.append(z)
        if scorable and n==8:
            for scope in ('complete','common_cases'):
                if scope=='common_cases'and not complete[case]:continue
                flags.append(dict(case=case,wave=scope,method=k,threshold=3 if k=='dynamic'else 'reported',noise=noise,
                    alert_stable=times['stable'],alert_switch=times['switch']))
    summary=[]
    for noise in ('all',.1,.3):
        for (k,b,a),v in group([t for t in path_flags if noise in ('all',t['noise'])],'method','group','age'):
            summary.append(dict(noise=noise,method=k,group=b,age=a,eligible=len(v),detected=sum(t['detected']for t in v),
                 rate=mean(t['detected']for t in v),delay=mean(t['delay']for t in v)))
    return rows,alert_summary(flags),summary

def effect(pairs):
    out=[];details=[]
    look={(r['method'],r['case']):r for r in pairs}
    for k,old in COMPS:
        for scope in ('common_cases','paired'):
            for noise in ('all',.1,.3):
                v=[]
                for c in sorted({r['case']for r in pairs}):
                    a=look[k,c];b=look[old,c]
                    if min(a['n'],b['n'])!=8 or (scope=='common_cases'and not a['common']) or noise not in ('all',a['noise']):continue
                    d=dict(case=c,noise=a['noise'],method=k,reference=old,
                         joint=a['joint']-b['joint'])
                    for branch in BRANCHES:
                        d[branch]=a[branch+'_mse']-b[branch+'_mse']
                        d[branch+'_brier']=a[branch+'_brier']-b[branch+'_brier']
                        d[branch+'_optimal']=a[branch+'_optimal']-b[branch+'_optimal']
                    v.append(d)
                    if scope=='common_cases'and noise=='all':details.append(d)
                if not v:continue
                ci=intervals(v)
                for i,branch in enumerate(BRANCHES):
                    out.append(dict(scope=scope,method=k,reference=old,group=branch,noise=noise,n=len(v),
                          delta=mean(t[branch]for t in v),low=ci[i][0],high=ci[i][1],
                          **wtl(-t[branch]for t in v),delta_brier=mean(t[branch+'_brier']for t in v),
                          delta_optimal=mean(t[branch+'_optimal']for t in v),
                          better_both=sum(t['switch']< -1e-9 and t['stable']<=1e-9 for t in v),
                          joint_delta=sum(t['joint']for t in v),
                          loo_min=min((mean(z[branch]for z in v if z!=u) for u in v),default=None)if len(v)>1 else None,
                          loo_max=max((mean(z[branch]for z in v if z!=u) for u in v),default=None)if len(v)>1 else None))
    return details,out

def receipt_strata(pts):
    rows=[]
    for (b,),v in group([r for r in pts if r['method']in LABELS and not r['missing']],'group'):
        lookup={(r['case'],r['age'],r['method']):r for r in v}
        for k,old in COMPS:
            z=[(r,lookup[r['case'],r['age'],old])for r in v if r['method']==k and (r['case'],r['age'],old)in lookup]
            for tag,u in [('paired',z),('same_name',[(a,b) for a,b in z if a['name']==b['name']]),
                         ('distinct_name',[(a,b)for a,b in z if a['name']!=b['name']]),
                         ('first_attempt',[(a,b)for a,b in z if a['attempts']==b['attempts']==1])]:
                if not u:continue
                rows.append(dict(group=b,method=k,reference=old,scope=tag,n=len(u),
                    mse=mean(a['mse'] for a,t in u),old_mse=mean(t['mse']for a,t in u),
                    delta=mean(a['mse']-t['mse']for a,t in u),different_move=sum(a['move']!=t['move']for a,t in u),
                    changed_more=sum(a['changed']>t['changed']for a,t in u),changed_less=sum(a['changed']<t['changed']for a,t in u),
                    cue_distance_delta=mean(a['distance']-t['distance']for a,t in u)))
    return rows

def make_fixed(jobs,receipts):
    pts=states(jobs,receipts)
    agg=aggregate(pts)
    pairs,alerts,path=by_case(pts)
    differences,cmp=effect(pairs)
    strata=receipt_strata(pts)
    return dict(points=pts,summary=agg,pairs=pairs,alerts=alerts,path_alerts=path,deltas=differences,comparison=cmp,matched_receipts=strata)
