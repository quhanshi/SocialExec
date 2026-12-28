"""Additional diagnostics on already fixed observations. No new requests or score-driven sampling."""
from model_fixed import states, subsets, LABELS, COMPS, by_case
from model_scores import rounds
from common_io import *

def timing(pts,valid):
    pairs,_,_=by_case(pts)
    first={(r['case'],r['method']):r['alert_switch'] for r in pairs if valid[r['case']]}
    out=[]
    for a,b in COMPS:
        for noise in ('all',.1,.3):
            cases=sorted({r['case'] for r in pairs if valid[r['case']] and noise in ('all',r['noise'])})
            if not cases:continue
            v=[(first[c,a],first[c,b])for c in cases]
            d=[i-j for i,j in v if i and j]
            out.append(dict(method=a,reference=b,noise=noise,n=len(cases),both=len(d),
                only_method=sum(bool(i and not j)for i,j in v),only_reference=sum(bool(j and not i)for i,j in v),
                neither=sum(not (i or j) for i,j in v),earlier=sum(t<0 for t in d),same=sum(t==0 for t in d),
                later=sum(t>0 for t in d),paired_delay_delta=mean(d)))
    return out

def compare(pts,valid):
    bounds=[];copy=[];events=[]
    for br in BRANCHES:
        branch=[t for t in pts if t['group']==br]
        lookup={(r['case'],r['age'],r['method']):r for r in branch}
        for a,b in COMPS:
            u=[r for r in branch if r['method']==a]
            v=[r for r in branch if r['method']==b]
            assert len(u)==len(v)==64
            lower=lambda z: mean(t['mse']or 0 for t in z)
            upper=lambda z: mean(t['worst_error'] for t in z)
            bounds.append(dict(group=br,method=a,reference=b,n=len(u),
                missing_method=sum(t['missing']for t in u),missing_reference=sum(t['missing']for t in v),
                mse_min=lower(u),mse_max=upper(u),reference_min=lower(v),reference_max=upper(v),
                delta_min=lower(u)-upper(v),delta_max=upper(u)-lower(v)))
        for scope in ('common_cases','common_points'):
            focus=[r for r in branch if r['method']=='E'and r['common']and (scope=='common_points'or valid[r['case']])]
            for noise in ('all',.1,.3):
                block=[r for r in focus if noise in ('all',r['noise'])]
                if not block:continue
                # Test literal use of the rounded probability actually supplied, without an action tie-break.
                for k,ref in [('E','dynamic'),('S','static')]:
                    rows=[]
                    for x in block:
                        key=x['case'],x['age']
                        m=lookup[key+(k,)];o=lookup[key+(ref,)]
                        p=round(o['p'],6)
                        delta=m['mse']-(p-m['q'])**2
                        rows.append(dict(case=x['case'],age=x['age'],group=br,method=k,noise=x['noise'],
                             model_p=m['p'],given=p,truth=m['q'],distance=abs(m['p']-p),
                             model_mse=m['mse'],copy_mse=(p-m['q'])**2,delta=delta,
                             deviating=int((m['p']-.5)*(p-.5)<0)))
                    if scope=='common_points'and noise=='all':events.extend(rows)
                    copy.append(dict(scope=scope,group=br,method=k,noise=noise,n=len(rows),
                        cases=len({t['case']for t in rows}),close=sum(t['distance']<=.01+1e-12 for t in rows),
                        exact=sum(t['distance']<1e-10 for t in rows),opposite=sum(t['deviating']for t in rows),
                        model_mse=mean(r['model_mse']for r in rows),copy_mse=mean(r['copy_mse']for r in rows),
                        delta=mean(r['delta']for r in rows),**wtl(-t['delta']for t in rows)))
    return dict(pilot_bounds=bounds,pilot_copy=copy,pilot_copy_detail=events,pilot_timing=timing(pts,valid))

def make():
    data=defaultdict(list)
    for phase,jobs,receipts in rounds():
        pts=states(jobs,receipts)
        for k,v in compare(pts,subsets(pts)).items():data[k].extend(dict(batch=phase,**r)for r in v)
    return dict(data)

if __name__=='__main__':
    d=make()
    for k,v in d.items():table(TABLES/(k+'.csv'),v)
    print(dump({k:len(v)for k,v in d.items()}))
