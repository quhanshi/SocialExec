"""Local policy readout from real, paired responses. No inference, tuning or new claims of interaction."""
from common_io import *
from component.rhs_view import audit_card
from component.evidence import winner
GATES=('hide','show','delete_one','across_groups','both')
HORIZONS=(2,4,8)

def gates(card):
    a=card['delete_one'];b=card['across_groups']
    return dict(hide=0,show=1,delete_one=int(a),across_groups=int(b),both=int(a and b))

def context_data(v):
    # Decide on display from revealed data before attaching scoring targets.
    card=audit_card(v['history'],v['rows'])
    flags=gates(card)
    assert card['leader']==v['leader']
    obs=v['rows']
    assert len(obs)==len(v['priors'])
    assert len(v['history'])==v['at']-1
    past_a=mean((a-q)**2 for (_,_,a,b),q in zip(obs,v['priors']))
    past_b=mean((b-q)**2 for (_,_,a,b),q in zip(obs,v['priors']))
    true_past=winner(past_a-past_b)
    noise=mean(2*(a-b)*(q-y) for (_,y,a,b),q in zip(obs,v['priors']))
    assert abs(card['gap']-(past_a-past_b)-noise)<1e-12
    key=lambda i:card['by_group'].get(str(i),{})
    return dict(id=v['id'],case=v['case'],kind=v['kind'],at=v['at'],history_n=card['n'],
           same_name=v['same_name'],hidden=v['hidden'],shown=v['shown'],different=v['different'],
           new_return=int(v['hidden']!='previous' and v['shown']=='previous'),
           both_back=int(v['hidden']==v['shown']=='previous'),
           past_active=past_a,past_previous=past_b,past_q_winner=true_past,past_winner=card['leader'],
           gap=card['gap'],noise=noise,loo_min=card['bounds'][0],loo_max=card['bounds'][1],
           n0=key(0).get('n',0),gap0=key(0).get('gap'),n1=key(1).get('n',0),gap1=key(1).get('gap'),
           **flags)

def scored(records):
    rows=[];choices=[]
    for (key,),vv in group(records,'id'):
        common=context_data(vv[0])
        assert all(common==context_data(z) for z in vv)
        common['branches']='+'.join(sorted(z['group']for z in vv))
        choices.append(common)
        for scope in ('registered','extend_fixed_only'):
            for h in HORIZONS:
                trails=[v['future'][:min(v['original'] if scope=='registered' else 8,h)]for v in vv]
                if not any(trails):continue
                assert all(trails)
                detail={}
                for k in ('active','previous','shown','hidden'):
                    for target,label in [('q','mse'),('y','brier')]:
                        detail[k+'_'+label]=mean(mean((s[k]-s[target])**2 for s in t) for t in trails)
                delta=detail['shown_mse']-detail['hidden_mse']
                ahead=winner(detail['active_mse']-detail['previous_mse'])
                earlier=common['past_winner'];latent=common['past_q_winner']
                if not common['new_return']:explanation=''
                elif delta< -1e-9:explanation='improved'
                elif abs(delta)<=1e-9:explanation='same'
                elif common['hidden']=='write' and ahead=='previous':explanation='foregone_rewrite'
                elif earlier!=latent:explanation='noisy_rank'
                elif latent!=ahead:explanation='rank_reversed'
                else:explanation='other'
                r=dict(**common,scope=scope,h=h,future_n=min(map(len,trails)),paths=len(vv),future_winner=ahead,
                       past_vs_q=int(earlier==latent),past_vs_future=int(earlier==ahead),
                       q_vs_future=int(latent==ahead),delta_mse=delta,explanation=explanation,
                       **detail,**vv[0]['continuation'].get(str(h),dict(length=None,gain=None,combined=None,immediate=None)))
                rows.append(r)
    assert len(choices)==40
    return choices,rows

def slices(rows):
    for (scope,h),items in group(rows,'scope','h'):
        for subset,selected in [
            ('all',items),('native',[r for r in items if r['kind']=='native']),
            ('fixed',[r for r in items if r['kind']=='fixed']),
            ('same_name',[r for r in items if r['same_name']]),
            ('complete',[r for r in items if r['future_n']==h]),
            ('old_ahead',[r for r in items if r['past_winner']=='previous']),
            ('new_return',[r for r in items if r['new_return']]),
            ('both_back',[r for r in items if r['both_back']]),
            ('changed',[r for r in items if r['different']])]:
            if selected:yield scope,h,subset,selected

def summarize(rows):
    out=[];exact=[];cases=[]
    for scope,h,subset,items in slices(rows):
        info=dict(scope=scope,h=h,subset=subset,n=len(items),cases=len({v['case'] for v in items}))
        exact.append(dict(**info,**{k:sum(v[k] for v in items)for k in ('past_vs_q','past_vs_future','q_vs_future')},
            fully_observed=sum(t['future_n']==h for t in items),
            noise_only=sum(not t['past_vs_q'] and t['q_vs_future']for t in items),
            later_only=sum(t['past_vs_q'] and not t['q_vs_future']for t in items),
            both_reversed=sum(not t['past_vs_q'] and not t['q_vs_future']for t in items)))
        for gate in GATES:
            samples=[]
            for r in items:
                display=r[gate]
                use='shown' if display else 'hidden'
                samples.append(dict(case=r['case'],show=display,change=display*r['different'],
                    new_return=display*r['new_return'],mse=r[use+'_mse'],brier=r[use+'_brier'],
                    delta=display*r['delta_mse'],delta_brier=r[use+'_brier']-r['hidden_brier'],
                    **{k:r[k]*display if r[k] is not None else None for k in ('gain','combined')}))
            cluster=[]
            for (name,),parts in group(samples,'case'):
                line=dict(scope=scope,h=h,case=name,gate=gate,n=len(parts),
                      **{k:mean(z[k] for z in parts)for k in ('mse','brier','delta','delta_brier','gain','combined')})
                cluster.append(line)
                if subset=='all':cases.append(line)
            native=[s for s in samples if s['gain'] is not None]
            out.append(dict(**info,gate=gate,**{k:sum(v[k]for v in samples)for k in ('show','change','new_return')},
                **{k:mean(v[k] for v in samples)for k in ('mse','brier','delta','delta_brier')},
                **wtl(-v['delta']for v in samples),case_mse=mean(v['mse']for v in cluster),
                case_delta=mean(v['delta'] for v in cluster),case_brier=mean(v['brier']for v in cluster),
                native_n=len(native),gain=mean(v['gain']for v in native),combined=mean(v['combined']for v in native),
                case_gain=mean(v['gain']for v in cluster),case_combined=mean(v['combined']for v in cluster)))
    return out,exact,cases

def ceilings(points):
    details=[]
    for p in points:
        # This deliberately over-generous scorer-only bound is not available to any controller.
        options=['d']
        if p['shown']:
            options+=['active']
            if p['previous'] is not None:options+=['previous']
        errors={k:(p[k]-p['q'])**2 for k in options}
        baseline=errors['d'];opti=min(errors.values())
        details.append(dict(**p,observed=baseline,bound=opti,room=baseline-opti,
                  no_exposure_error=baseline if not p['shown'] else 0,
                  all_exposed_perfect=0 if p['shown'] else baseline))
    out=[]
    for (g,),v in group(details,'group'):
        original=mean(t['observed']for t in v)
        out.append(dict(group=g,n=len(v),cases=len({r['case']for r in v}),
               seen=sum(t['shown']for t in v),potential=sum(t['room']>1e-9 for t in v),
               actual=original,bound=mean(t['bound']for t in v),room=mean(t['room']for t in v),
               fraction_removable=mean(t['room']for t in v)/original,
               no_exposure_share=mean(t['no_exposure_error']for t in v)/original,
               no_exposure_error=mean(t['no_exposure_error']for t in v)))
    return out,details

def make():
    prior=load(DATA/'prior.json')
    choices,rows=scored(prior['paths'])
    policies,ranks,bycase=summarize(rows)
    room,detail=ceilings(prior['points'])
    return dict(cards=choices,windows=rows,display=policies,ranking=ranks,
             by_case=bycase,room=room,room_points=detail)

if __name__=='__main__':
    result=make()
    for name,v in result.items():table(TABLES/(name+'.csv'),v)
    print(dump({k:len(v)for k,v in result.items()}))
