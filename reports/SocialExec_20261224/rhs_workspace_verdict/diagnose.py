"""Subsets for interpreting matched decisions. Paths sharing the same visible request count once."""
from matched import *

def exposure(paired,choices,games):
    # Context equality is stricter than the R arm reaching the same numbered round.
    rsignatures={(key(g),t['attempts'][0])for g in games if g['arm']=='R'for t in g['turns']if 'attempts' in t}
    firsts=set()
    for g in games:
        if g['arm']!='D':continue
        for r in g['turns']:
            if r['packet']['show']:
                firsts.add(key(g)+'/'+r['attempts'][0])
                break
    summaries=[]
    for r in choices:
        q=next(t for t in paired if t['id']==r['id'])
        used=('/'.join(r['id'].split('/')[:2]),q['hidden_hash'])in rsignatures
        if r['id']in firsts:
            if all(any(g['arm']=='R'and g['case']==r['case']and g.get('branch','play')==t['path'].split('/')[-1]for g in games)for t in paired if t['id']==r['id']):assert used
        summaries.append(dict(id=r['id'],case=r['case'],kind=r['kind'],time=r['at'],n=r['n'],
           first=int(r['id']in firsts),shared_with_real_R=int(used),both_directed=int(min(r['active_directed'],r['previous_directed'])==r['n']),
           older_better=int(r['past_winner']=='previous'),winner=r['past_winner'],hidden=r['hidden'],shown=r['shown'],
           changed=r['different_version'],action_changed=r['different_action'],same_model=r['same_model'],
           shown_better=int(r['shown']==r['past_winner']),hidden_better=int(r['hidden']==r['past_winner'])))
    assert len(summaries)==len({r["id"] for r in paired})
    return summaries

def breakdown(v):
    out=[]
    groups=dict(all=v,initial=[x for x in v if x['first']],same_receipt=[x for x in v if x['same_model']],
               live_matched=[x for x in v if x['shared_with_real_R']],full_directions=[x for x in v if x['both_directed']],
               short=[x for x in v if x['n']<=3],longer=[x for x in v if x['n']>3])
    for k,z in groups.items():
        if not z:continue
        u=[x for x in z if x['winner']!='tie']
        b=[x for x in z if x['older_better']]
        out.append(dict(subset=k,n=len(z),strict=len(u),earlier_better=len(b),
              changed=sum(x['changed']for x in z),action_changed=sum(x['action_changed']for x in z),
              hidden_past_best=sum(x['hidden_better']for x in u),shown_past_best=sum(x['shown_better']for x in u),
              hidden_back_when_better=sum(x['hidden_better']for x in b),shown_back_when_better=sum(x['shown_better']for x in b)))
    return out

def actual_common(points):
    out=[]
    for branch in BRANCHES:
        focus=[x for x in points if x['group']==branch]
        for title,v in [('all',focus),('exposed',[x for x in focus if x['exposed']]),
                 ('both_auto',[x for x in focus if x['both_auto']]),
                 ('both_explicit',[x for x in focus if x['R_explicit'] and x['D_explicit']]),
                 ('both_manual',[x for x in focus if x['D_manual'] and x['R_manual']]),
                 ('different_trigger',[x for x in focus if x['D_manual']!=x['R_manual']])]:
            if v:out.append(dict(group=branch,subset=title,n=len(v),cases=len({r['case']for r in v}),
                **{k:avg(x[k]for x in v)for k in ('R_mse','D_mse','delta','R_brier','D_brier','delta_brier')},
                contribution=sum(x['delta']for x in v)/len(focus)))
    return out
def lag_effects(raw):
    rows=[]
    for (g,j),v in groupby(raw,['group','step']):
        rows.append(dict(group=g,lag=j,n=len(v),**{k:avg(r[k]for r in v)for k in ('hidden_mse','shown_mse','d_mse','hidden_brier','shown_brier','d_brier')}))
    return rows

def by_case(forks):
    rows=[]
    for (case,h),v in groupby(forks,['case','limit']):
        rows.append(dict(case=case,opponent=NATIVE[case]['other_roles'],horizon=h,n=len(v),
            diff=sum(t['different_version']for t in v),gain=avg(t['gain']for t in v),
            joint=avg(t['combined']for t in v),**wtl(t['gain']for t in v)))
    return rows
