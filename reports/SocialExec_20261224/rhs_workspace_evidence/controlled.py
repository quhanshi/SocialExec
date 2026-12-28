"""Pure, paired scoring of condition-aware prediction from local evidence."""
from openings import *
from component.rhs_view import signal
from random import Random
from math import isclose
BASELINES=('half','last4','base','gated','unconditional','static','dynamic')

def prediction_points(assess):
    specs={(w,t['case']):t for w,z in all_cases()for t in z}
    points=[]
    for t in assess:
        z=specs[t['wave'],t['case']];j=t['turn'];b=t['group'];p=t['packet']
        assert j==z['s']+t['age'] and t['age'] in AGES
        h=list(zip(z['focal'][:j-1],z[b][:j-1]))
        dynamic=signal(h)
        plain=signal(h,False)
        last=mean(k for a,k in h[-4:])
        assert abs(p['dynamic'][1]-dynamic['p'])<1e-12
        assert isclose(p['factor'],dynamic['factor'],abs_tol=1e-12)
        forecasts=dict(half=.5,last4=last,base=p['base'][1],gated=p['gated'][1],
             unconditional=plain['p'],static=dynamic['static'],dynamic=dynamic['p'])
        assert set(forecasts)==set(BASELINES)
        truth=q_for(z,b,j); y=z[b][j-1]
        for model,v in forecasts.items():
            explicit=1
            if model=='base' or (model=='gated' and not p['fired']):explicit=p['base_explicit']
            assert explicit or v==.5
            factor=dynamic['factor'] if model=='dynamic' else plain['factor'] if model=='unconditional' else None
            points.append(dict(wave=t['wave'],case=t['case'],role=z['role'],noise=z['noise'],group=b,age=t['age'],
                       turn=j,method=model,view_hash=p['view_hash'],p=v,explicit=explicit,y=y,q=truth,mse=(v-truth)**2,
                       brier=(v-y)**2,factor=factor,optimal=int((v-.5)*(truth-.5)>0),tie=int(v==.5)))
    return points

def summaries(pts):
    out=[]
    for keys in [('wave','group','method'),('wave','group','method','noise'),('wave','group','method','age'),
                 ('wave','group','method','noise','age')]:
        for dims,v in group(pts,*keys):
            name=dict(zip(keys,dims))
            explicit=[x for x in v if x['explicit']]
            out.append(dict(wave=name['wave'],group=name['group'],method=name['method'],noise=name.get('noise','all'),
                age=name.get('age','all'),n=len(v),pairs=len({r['case']for r in v}),explicit=len(explicit),
                mse=mean(x['mse']for x in v),brier=mean(x['brier']for x in v),
                explicit_mse=mean(x['mse']for x in explicit),explicit_brier=mean(x['brier']for x in explicit),
                optimal=sum(t['optimal']for t in v),ties=sum(t['tie']for t in v)))
    return out

def per_case(pts):
    rows=[]
    for (wave,case,noise,method),items in group(pts,'wave','case','noise','method'):
        z=dict(wave=wave,case=case,noise=noise,method=method)
        for b in BRANCHES:
            v=sorted((t for t in items if t['group']==b),key=lambda t:t['age'])
            assert tuple(q['age']for q in v)==AGES
            for k in ('mse','brier','optimal'):
                z[b+'_'+k]=mean(x[k]for x in v)
            z[b+'_explicit']=sum(x['explicit']for x in v)
        rows.append(z)
    return rows

def strata(rows):
    for (wave,),vs in group(rows,'wave'):
        yield wave,'all',vs
        for (noise,),v in group(vs,'noise'):
            yield wave,noise,v

def timecourse(pts):
    flags=[]
    for (wave,case,noise,method),items in group(pts,'wave','case','noise','method'):
        if all(t['factor'] is None for t in items): continue
        for q in (1,3,10):
            times={}
            for b in BRANCHES:
                v=[t for t in items if t['group']==b]
                assert len(v)==4 and all(t['factor'] is not None for t in v)
                times[b]=min((t['age']for t in v if t['factor']>=q),default=None)
            flags.append(dict(wave=wave,case=case,noise=noise,method=method,threshold=q,
                          alert_stable=times['stable'],alert_switch=times['switch']))
    return flags,alert_summary(flags)

def alert_summary(flags):
    records=[]
    for wave,noise,v in strata(flags):
        for (method,q),group0 in group(v,'method','threshold'):
            for age in AGES:
                stable={t['case']for t in group0 if t['alert_stable'] is not None and t['alert_stable']<=age}
                switched={t['case'] for t in group0 if t['alert_switch'] is not None and t['alert_switch']<=age}
                n=len(group0)
                records.append(dict(wave=wave,noise=noise,method=method,threshold=q,age=age,n=n,
                    false_alarms=len(stable),false_rate=len(stable)/n,detected=len(switched),detect_rate=len(switched)/n,
                    missed=n-len(switched),joint=len(switched-stable),joint_rate=len(switched-stable)/n,
                    mean_delay=mean(t['alert_switch'] for t in group0 if t['case']in switched)))
    return records

def intervals(v,seed=241224740):
    """Each record is one onset, never a time step. Resample within noise levels."""
    bylevel=[z for _,z in group(v,'noise')]
    n=len(v); rng=Random(seed)
    samples=[]
    for i in range(4000):
        a=b=0
        for levels in bylevel:
            for j in range(len(levels)):
                x=rng.choice(levels)
                a+=x['stable']
                b+=x['switch']
        samples.append((a/n,b/n))
    def ci(idx):
        values=sorted(z[idx] for z in samples)
        return values[99],values[3899]
    return ci(0),ci(1)

def compare(pairs,comparisons):
    out=[];details=[]
    for wave,noise,z in strata(pairs):
        by_method={m:{v['case']:v for v in s}for (m,),s in group(z,'method')}
        for method,old in comparisons:
            a,b=by_method[method],by_method[old]
            assert a.keys()==b.keys()
            v=[]
            for c in sorted(a):
                t=dict(wave=wave,case=c,noise=a[c]['noise'],method=method,reference=old)
                for br in BRANCHES:
                    t[br]=a[c][br+'_mse']-b[c][br+'_mse']
                    t[br+'_brier']=a[c][br+'_brier']-b[c][br+'_brier']
                v.append(t)
                if noise=='all':details.append(t)
            bounds=intervals(v)
            for k,which in enumerate(BRANCHES):
                out.append(dict(wave=wave,noise=noise,method=method,reference=old,group=which,n=len(v),
                   reference_mse=mean(t[which+'_mse'] for t in b.values()),mse=mean(t[which+'_mse']for t in a.values()),
                   delta=mean(t[which] for t in v),low=bounds[k][0],high=bounds[k][1],
                   delta_brier=mean(t[which+'_brier']for t in v),**wtl(-t[which] for t in v),
                   switch_better_no_stable_loss=sum(t['switch']< -1e-9 and t['stable']<=1e-9 for t in v)))
    return details,out

def native_scores(games):
    rows=[];summary=[];seat=[]
    for (case,),triple in group(games,'case'):
        assert sorted(t['mode']for t in triple)==['base','dynamic','gated']
        base=next(t for t in triple if t['mode']=='base')
        for t in triple:
            m=t['mode']
            trials=t['turns']
            first=next((j for j,(x,y) in enumerate(zip(trials,base['turns']),1)if x['event']['my_choice']!=y['event']['my_choice']),None)
            assert len(trials)==50
            stop=first if first else 50
            assert all(x['packet']==y['packet'] and x['q']==y['q']and x['event']['opponent_choice']==y['event']['opponent_choice']
                     for x,y in zip(trials[:stop],base['turns'][:stop]))
            if first is None: assert t['score']==base['score'] and trials==base['turns']
            rows.append(dict(case=case,role=t['role'],opponent=t['opponent'],seed=t['seed'],method=m,
                 score=t['score'],delta=t['score']-base['score'],first_split=first,
                 triggers=sum(s['packet']['fired']for s in trials),
                 overrides=sum(s['packet'][m][0]!=s['packet']['base'][0] for s in trials),
                 mse=mean((s['packet'][m][1]-s['q'])**2 for s in trials),
                 brier=mean((s['packet'][m][1]-s['event']['opponent_choice'])**2 for s in trials)))
            if m=='base':
                for ctr in ('base','dynamic','gated'):
                    seat.append(dict(case=case,role=t['role'],opponent=t['opponent'],method=ctr,
                        mse=mean((s['packet'][ctr][1]-s['q'])**2 for s in trials),
                        brier=mean((s['packet'][ctr][1]-s['event']['opponent_choice'])**2 for s in trials),
                        action_changed=sum(s['packet'][ctr][0]!=s['packet']['base'][0] for s in trials),
                        onestep_sum=sum(1 if (s['packet'][ctr][0]==s['event']['opponent_choice'])==(t['role']=='seeker') else -1 for s in trials)))
    for g in ('all','ToM2','WSLS'):
        for (m,),items in group([x for x in rows if g=='all'or x['opponent']==g],'method'):
            frozen=[x for x in seat if x['method']==m and (g=='all'or x['opponent']==g)]
            summary.append(dict(opponent=g,method=m,n=len(items),score=mean(t['score']for t in items),
               delta=mean(t['delta'] for t in items),**wtl(t['delta']for t in items),triggered=sum(t['triggers'] for t in items),
               overrides=sum(t['overrides']for t in items),mse=mean(t['mse']for t in items),
               brier=mean(t['brier']for t in items),same_history_mse=mean(t['mse']for t in frozen),
               same_history_brier=mean(t['brier']for t in frozen),same_history_one_step_sum=mean(t['onestep_sum']for t in frozen)))
    return rows,seat,summary

def make():
    points=prediction_points(load(DATA/'fixed.json'))
    fixed=summaries(points)
    pairs=per_case(points)
    alerts,alarm=timecourse(points)
    differences,comparison=compare(pairs,[('dynamic','static'),('dynamic','base'),('dynamic','unconditional'),('gated','base')])
    native,same,byopp=native_scores(load(DATA/'native.json'))
    return dict(points=points,fixed=fixed,pairs=pairs,alerts=alerts,alarm=alarm,pair_deltas=differences,
                comparisons=comparison,native=native,native_fixed=same,native_summary=byopp)
if __name__=='__main__':
    data=make()
    for name,v in data.items():table(TABLES/(name+'.csv'),v)
    print(dump({k:len(v)for k,v in data.items()}))
