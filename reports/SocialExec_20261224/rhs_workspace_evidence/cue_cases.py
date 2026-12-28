"""Descriptive differences at matched states, excluding any missing member of an A/S/E triplet."""
from common_io import *
from model_scores import rounds
from model_fixed import states,LABELS
from model_native import games_and_reviews

def analyze(jobs,receipts):
    pts=states(jobs,receipts)
    context=[]
    for (case,branch,age),z in group([r for r in pts if r['common']and r['method'] in LABELS],'case','group','age'):
        lookup={x['method']:x for x in z}
        a,s,e=[lookup[k]for k in LABELS]
        assert len(z)==3 and all(x['q']==e['q']and x['y']==e['y']for x in z)
        fid=e['factor']
        band='strong' if fid>=3 else 'mixed'if fid>=1 else 'weak'
        cue=e['cue']
        result=dict(case=case,group=branch,age=age,noise=e['noise'],turn=e['turn'],factor=fid,band=band,q=e['q'],y=e['y'],
              program=cue,same_name=int(e['name']==s['name']),**{k+'_'+q:lookup[k][q]for k in LABELS for q in ('p','changed','move','mse')})
        result.update(mse_delta=e['mse']-s['mse'],action_change=int(e['move']!=s['move']),
                      improved_action=e['optimal']-s['optimal'],belief_change=e['changed']-s['changed'],
                      cue_distance_s=abs(s['p']-cue),cue_distance_e=abs(e['p']-cue),cue_better=int((cue-e['q'])**2<s['mse']-1e-9))
        context.append(result)
    summary=[]
    for name in ('all','weak','mixed','strong'):
        for label in ('all','stable','switch'):
            v=[r for r in context if name in ('all',r['band'])and label in ('all',r['group'])]
            if v:
                summary.append(dict(group=label,band=name,n=len(v),cases=len({r['case']for r in v}),
                    distance_s=mean(r['cue_distance_s']for r in v),distance_e=mean(r['cue_distance_e']for r in v),
                    moved_closer=sum(r['cue_distance_e']<r['cue_distance_s']-1e-9 for r in v),
                    moved_away=sum(r['cue_distance_e']>r['cue_distance_s']+1e-9 for r in v),
                    new_alarms=sum(r['belief_change']>0 for r in v),lost_alarms=sum(r['belief_change']<0 for r in v),
                    action_change=sum(r['action_change']for r in v),
                    helped=sum(r['improved_action']>0 for r in v),hurt=sum(r['improved_action']<0 for r in v),
                    mse_s=mean(r['S_mse']for r in v),mse_e=mean(r['E_mse']for r in v),
                    delta=mean(r['mse_delta']for r in v),**wtl(-r['mse_delta']for r in v)))
    roles=[]
    _,native=games_and_reviews(jobs,receipts)
    for mode in LABELS:
        for g in ('native','stable','switch'):
            v=[r for r in native if r['arm']==mode]if g=='native'else [r for r in pts if r['method']==mode and r['group']==g and r['common']]
            n=len(v)
            if not n:continue
            roles.append(dict(domain=g,method=mode,n=n,reported=sum(t['changed']for t in v),strong=sum(t['factor']>=3 for t in v),
                 both=sum(t['changed'] and t['factor']>=3 for t in v),
                 directed=sum(r['coherent']is not None for r in v),ties=sum(r['p']==.5 for r in v),
                 consistent=sum(t['coherent']==1 for t in v),inconsistent=sum(t['coherent']==0 for t in v),
                 optimal=sum(t['optimal']or 0 for t in v),optimal_n=sum(t['optimal']is not None for t in v)))
    return dict(pilot_cue_cases=context,pilot_cue_summary=summary,pilot_coherence=roles)

def make():
    data=defaultdict(list)
    for phase,jobs,receipts in rounds():
        for k,v in analyze(jobs,receipts).items():data[k].extend(dict(batch=phase,**r)for r in v)
    return dict(data)
if __name__=='__main__':
    d=make()
    for name,v in d.items():table(TABLES/(name+'.csv'),v)
    print(dump({k:len(v)for k,v in d.items()}))
