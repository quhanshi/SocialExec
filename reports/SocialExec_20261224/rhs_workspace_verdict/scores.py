"""Read-only, offline scoring. Never imports an inference provider."""
from common import *

def history_reference():
    old=[]
    with (OLD/'tables/native_pairs.csv').open(encoding='utf-8-sig',newline='')as h:
        for x in csv.DictReader(h):
            old.append(dict(case=x['case'],**{k:int(x[k]) for k in ('P03','B','C')}))
    fixed=[]
    with (OLD/'tables/fixed_summary.csv').open(encoding='utf-8-sig',newline='')as h:
        for x in csv.DictReader(h):
            if x['noise']=='all' and x['age']=='all':
                fixed.append(dict(group=x['group'],**{k:float(x[k])for k in ('base_mse','B_mse','C_mse','B_brier','C_brier')}))
    assert len(old)==12 and len(fixed)==2
    return dict(native=old,fixed=fixed,source='reports/SocialExec_20261224/rhs_workspace_revision',
                proof=sha((OLD/'proof.csv').read_bytes()))
def flatten(games,local):
    turns=[]
    actions=[]
    for g in games:
        a=g['arm'];role=g['evaluated_seat'];native=g['kind']=='native'
        plan=FIXED.get(g['case'])
        who=dict(case=g['case'],kind=g['kind'],arm=a,role=role,group=label(g),
                 path=path(g),noise=plan['noise'] if plan else None)
        shown=0;eligible=0;epoch=0
        for i,t in enumerate(g['turns'],1):
            x=t['packet'];e=t['event'];z=x['comparison'];manual=x['move'] is None
            p=t['p1'];y=e['opponent_choice'];b=x['base_p'] if x['base_p'] is not None else .5
            q=local.get(path(g),[None]*50)[i-1] if native else truth(plan,g['branch'],i)
            age=None if native else i-plan['s']
            eligible+=int(z is not None)
            shown+=int(x['show'])
            if manual:
                change=t['change']
                actions.append(dict(**who,turn=i,age=age,stage=x['cause'],signature=t['attempts'][0],
                    comparison=int(z is not None),shown=int(x['show']),n=z['n']if z else 0,
                    old_winner=leader(z)if z else None,
                    active_past=z['active']['brier']if z else None,previous_past=z['previous']['brier']if z else None,
                    active=x['version'],previous=x['backup'],choice=selected(x,change),
                    command=change['result'],new=change['version'],changed=int(changed(t)),action=t['action'],
                    p=p,y=y,q=q,payoff=net(t['action'],y,role),has_future=int(i<len(g['turns']))))
            row=dict(**who,turn=i,age=age,observed_hash=t['c_hash'],version=x['version'],previous=x['backup'],since=epoch,
                     status=x['status'],active_comparison=int(z is not None),shown=int(x['show']),
                     opportunities=eligible,times_shown=shown,manual=int(manual),cause=x['cause'],
                     original=b,original_explicit=int(x['base_p']is not None),original_action=x['base_action'],
                     program=x['p1'],program_explicit=int(explicit(x)),program_action=x['candidate'],
                     previous_p=(x['other'][1]if x['other'] is not None else None),
                     action=t['action'],p=p,explicit=int(manual or explicit(x)),q=q,y=y,
                     observed_action=e['my_choice'],observed_payoff=e['my_payoff'],
                     net=net(t['action'],y,role),original_net=net(x['base_action'],y,role),
                     program_net=net(x['candidate'],y,role),brier=mse(p,y),mse=mse(p,q),
                     optimal=None if q is None or q==.5 else int(t['action']==(int(q>.5)^int(role=='hider'))),
                     program_mse=mse(x['p1'],q),program_brier=mse(x['p1'],y),
                     original_mse=mse(b,q),original_brier=mse(b,y))
            turns.append(row)
            if changed(t):epoch=i
    return turns,actions

def measure(turns):
    out=[]
    for kind in ('native','fixed'):
        sub=[r for r in turns if r['kind']==kind and (kind=='native' or r['age'] in AGES)]
        for group in (['all'] if kind=='native' else [])+sorted(set(r['group']for r in sub)):
            for arm in ARMS:
                v=[r for r in sub if r['arm']==arm and (group=='all' or r['group']==group)]
                if not v:continue
                out.append(dict(kind=kind,group=group,arm=arm,n=len(v),
                    **{k:avg(r[k]for r in v)for k in ('brier','mse','program_brier','program_mse','original_mse','original_brier','explicit','program_explicit','optimal')},
                    manual=sum(t['manual'] for t in v),exposed=sum(t['opportunities']>0 for t in v),
                    compared=sum(t['active_comparison']for t in v),seen=sum(t['shown']for t in v),
                    error=sum(t['status'].startswith('error:')for t in v),
                    changed_auto=sum(not r['manual']and r['program_action']!=r['original_action']for r in v),
                    help_auto=sum(not r['manual']and r['program_net']>r['original_net']for r in v),
                    hurt_auto=sum(not r['manual']and r['program_net']<r['original_net']for r in v),
                    hand_net_delta=sum(t['net']-t['program_net']for t in v)))
    return out

def native_scores(games,reference):
    refs={r['case']:r for r in reference['native']}
    bykey={(r['case'],r['arm']):r for r in games if r['kind']=='native'}
    data=[]
    for case,meta in NATIVE.items():
        if any((case,a)not in bykey for a in ARMS):continue
        r,d=[bykey[case,a]for a in ARMS]
        z=dict(**refs[case],role=meta['evaluated_seat'],opponent=meta['other_roles'],seed=meta['item_id'],
               R=r['score'],D=d['score'],delta=d['score']-r['score'])
        for a,g in zip(ARMS,[r,d]):
            z[a+'_calls']=sum('attempts'in t for t in g['turns'])
            z[a+'_records']=sum(t['packet']['comparison']is not None for t in g['turns'])
            z[a+'_edits']=sum(changed(t)for t in g['turns'])
        z['first_record']=next((i for i,t in enumerate(d['turns'],1) if t['packet']['show']),None)
        z['first_move_difference']=next((i for i,(x,y)in enumerate(zip(r['turns'],d['turns']),1) if x['action']!=y['action']),None)
        z['first_version_difference']=next((i for i,(x,y)in enumerate(zip(r['turns'],d['turns']),1)
            if x['packet']['version']!=y['packet']['version']),None)
        if z['first_move_difference']is not None:
            assert z['first_record'] is not None and z['first_move_difference']>=z['first_record']
        if z['first_version_difference']is not None:
            assert z['first_record'] is not None and z['first_version_difference']>z['first_record']
        data.append(z)
    out=[]
    for keys in ([],['opponent'],['seed'],['role'],['opponent','seed'],['opponent','role']):
        for cat,rows in groupby(data,keys):
            out.append(dict(axes='/'.join(keys)or'all',level='/'.join(cat)or'all',n=len(rows),
                **{k:avg(r[k]for r in rows)for k in ('P03','B','C','R','D','delta')},**wtl(t['delta']for t in rows),
                any_records=sum(t['first_record']is not None for t in rows),
                split=sum(t['first_move_difference']is not None for t in rows),
                **{k:sum(t[k]for t in rows)for k in ('R_calls','D_calls','R_records','D_records','R_edits','D_edits')}))
    return data,out

def fixed_points(turns):
    rows=[]
    fixed=[t for t in turns if t['kind']=='fixed'and t['age']in AGES]
    for (k,g,age),items in groupby(fixed,['case','group','age']):
        if len(items)<2:continue
        r,d=[next(x for x in items if x['arm']==a) for a in ARMS]
        equal=['case','role','group','turn','noise','age','q','y','original','observed_hash']
        assert all(r[t]==d[t]for t in equal)
        z={t:r[t]for t in equal}
        for x in [r,d]:
            z.update({x['arm']+'_'+col:x[col]for col in
                ('p','action','mse','brier','program','program_mse','explicit','optimal','manual','version','opportunities')})
        z.update(delta=d['mse']-r['mse'],delta_brier=d['brier']-r['brier'],
            program_delta=d['program_mse']-r['program_mse'],
            exposed=int(d['opportunities']>0),
            changed_p=int(abs(d['p']-r['p'])>1e-9),both_auto=int(not(d['manual']or r['manual'])))
        if not z['exposed']:assert not z['changed_p'] and d['action']==r['action']
        rows.append(z)
    return rows

def fixed_summary(data):
    summary=[]
    paired=[]
    for g in BRANCHES:
        for noise in ('all',.1,.3):
            for age in ('all',*AGES):
                v=[t for t in data if t['group']==g and (noise=='all' or t['noise']==noise) and (age=='all' or t['age']==age)]
                if not v:continue
                case_means=[avg(t['delta']for t in x)for _,x in groupby(v,['case'])]
                summary.append(dict(group=g,noise=noise,age=age,n=len(v),cases=len(case_means),
                    **{k:avg(t[k]for t in v)for k in ('R_mse','D_mse','delta','R_brier','D_brier','delta_brier',
                       'R_program_mse','D_program_mse','program_delta','R_explicit','D_explicit','R_optimal','D_optimal')},
                    **wtl(-d for d in case_means),shown_cases=len({t['case']for t in v if t['exposed']}),
                    shown_points=sum(t['exposed']for t in v),diff_p=sum(t['changed_p']for t in v),
                    exposed_R=avg(t['R_mse']for t in v if t['exposed']),exposed_D=avg(t['D_mse']for t in v if t['exposed']),
                    common_auto=sum(t['both_auto']for t in v),R_calls=sum(t['R_manual']for t in v),D_calls=sum(t['D_manual']for t in v)))
    for (k,),rows in groupby(data,['case']):
        if len(rows)!=8:continue
        z=dict(case=k,role=rows[0]['role'],noise=rows[0]['noise'])
        for g in BRANCHES:
            x=[t for t in rows if t['group']==g]
            z.update({g+'_'+col:avg(t[col]for t in x)for col in ('R_mse','D_mse','delta','R_brier','D_brier')})
            z[g+'_exposure']=sum(t['exposed']for t in x)
        z['joint']=int(z['switch_delta']<0 and z['stable_delta']<=0)
        paired.append(z)
    return summary,paired
