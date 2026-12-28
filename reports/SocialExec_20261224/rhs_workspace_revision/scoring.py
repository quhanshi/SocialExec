"""Purely retrospective scoring. All probabilities are prior to the corresponding reveal."""
from offline import *

def norm(x):
    if x is None:return None
    return round(x,8) if isinstance(x,float) else x
def avg(xs):
    v=[x for x in xs if x is not None]
    return norm(fmean(v)) if v else None
def sq(p,q):
    return (p-q)**2 if q is not None else None
def countsign(xs,better=1):
    return dict(better=sum(x*better>1e-10 for x in xs),equal=sum(abs(x)<=1e-10 for x in xs),
                worse=sum(x*better< -1e-10 for x in xs))
def gain(old,new,b,role):
    return int(win(new,b,role))-int(win(old,b,role))

def flatten(games,native):
    flat,shadow,edits=[],[],[]
    by_ver={}
    for g in games:
        case=g['case']
        role=g['evaluated_seat']
        arm=g['arm']
        isfixed=g['kind']=='fixed'
        z=FIXED.get(case)
        branch=g.get('branch','native')
        kind=g['kind']
        group=g.get('other_roles',branch)
        identity=dict(case=case,arm=arm,role=role,kind=kind,group=group,
                      noise=z['noise'] if isfixed else None)
        active=0
        for i,t in enumerate(g['turns'],1):
            x,e=t['packet'],t['event']
            auto='change' not in t
            b=e['opponent_choice']
            q=truth(z,branch,i) if isfixed else native[case]['qs'][arm][i-1]
            age=i-z['s'] if isfixed else None
            uid=f'{case}/{arm}/{i}/'+('shared' if isfixed and age<=0 else branch)
            action=t['action']
            base_q=.5 if x['base_p'] is None else x['base_p']
            p=t['p1']
            r=dict(**identity,t=i,age=age,uid=uid,phase=('before' if age<=0 else branch) if isfixed else 'native',
                   path=index(g),public_hash=t['c_hash'],other=b,q=q,logged_choice=e['my_choice'],logged_payoff=e['my_payoff'],
                   automatic=int(auto),cause=x['cause'],last_change=active,version=x['version'],
                   status=x['status'],change=t.get('change',{}).get('result'),base_action=x['base_action'],
                   program_action=x['candidate'],action=action,base_p=base_q,base_explicit=int(x['base_p'] is not None),
                   program_p=x['p1'],program_explicit=int(explicit(x)),p=p,explicit=int(effective(t)),
                   correct=int(win(action,b,role)),pred_response_ok=int(p==.5 or action==(int(p>.5)^int(role=='hider'))),
                   auto_changed=int(auto and action!=x['base_action']),program_changed=int(x['candidate']!=x['base_action']),
                   changed_prob=int(abs(base_q-x['p1'])>1e-10),
                   gain_program=gain(x['base_action'],x['candidate'],b,role),
                   gain_hand=gain(x['candidate'],action,b,role) if not auto else 0,
                   gain_over_base=gain(x['base_action'],action,b,role),
                   mse=sq(p,q),program_mse=sq(x['p1'],q),base_mse=sq(base_q,q),
                   brier=sq(p,b),program_brier=sq(x['p1'],b),base_brier=sq(base_q,b))
            flat.append(r)
            for at,old,new in x['shadow']:
                shadow.append(dict(**identity,path=index(g),uid=uid,at=at,step=i-at,t=i,age=age,
                    current=int(active==at),automatic=int(auto),q=q,other=b,
                    old_action=old[0],new_action=new[0],old_p=old[1],new_p=new[1],old_status=old[3],
                    new_status=new[3],old_brier=sq(old[1],b),new_brier=sq(new[1],b),
                    old_mse=sq(old[1],q),new_mse=sq(new[1],q),
                    gain=gain(old[0],new[0],b,role)))
            if changed(t):
                active=i
                edits.append(dict(**identity,path=index(g),uid=uid,at=i,age=age,operation=t['change']['result'],
                    prior=x['version'],new_version=t['change']['version'],trigger=x['cause'],
                    current_move=t['action'],current_win=int(win(t['action'],b,role))))
    for e in edits:
        r=[t for t in flat if t['path']==e['path'] and t['last_change']==e['at']]
        s=[t for t in shadow if t['path']==e['path'] and t['at']==e['at']]
        e.update(opportunities=len(r),auto=sum(t['automatic']for t in r),
                 used=sum(t['status']=='override'for t in r),errors=sum(t['status'].startswith('error:')for t in r),
                 vs_base_prob=sum(t['changed_prob']for t in r),vs_base_advice=sum(t['program_changed']for t in r),
                 vs_base_auto=sum(t['auto_changed']for t in r),
                 vs_base_help=sum(t['gain_program']==1 and t['automatic'] for t in r),
                 vs_base_hurt=sum(t['gain_program']==-1 and t['automatic'] for t in r),
                 vs_prior_n=len(s),vs_prior_help=sum(t['gain']==1 for t in s),
                 vs_prior_hurt=sum(t['gain']==-1 for t in s),vs_prior_old_brier=avg(t['old_brier']for t in s),
                 vs_prior_new_brier=avg(t['new_brier']for t in s))
    return flat,shadow,edits

def native_scores(games,baseline,flat,edits):
    gmap={(g['case'],g['arm']):g for g in games}
    rows=[]
    for b in baseline:
        k=b['case']
        if not all((k,a) in gmap for a in ARMS):continue
        e=[r for r in edits if r['case']==k]
        row=dict(case=k,seed=b['item_id'],role=b['evaluated_seat'],opponent=b['other_roles'],P03=b['score'])
        for a in ARMS:
            g=gmap[k,a]
            r=[z for z in flat if z['case']==k and z['arm']==a]
            row[a]=g['score']
            row[a+'_reviews']=sum(1-x['automatic'] for x in r)
            row[a+'_gain_at_reviews']=sum(x['gain_hand']for x in r)
            row[a+'_brier']=avg(x['brier']for x in r)
        row.update(C_minus_B=row['C']-row['B'],C_minus_P03=row['C']-row['P03'],changes=len(e),
            altered_auto=sum(t['vs_base_auto']for t in e),help=sum(t['vs_base_help']for t in e),
            hurt=sum(t['vs_base_hurt']for t in e))
        rows.append(row)
    summary=[]
    for key in [[],['opponent'],['role'],['seed'],['opponent','role'],['opponent','seed']]:
        for val,items in groupby(rows,key):
            delta=[r['C_minus_B']for r in items]
            summary.append(dict(scope='/'.join(key)or'all',group='/'.join(val)or'all',n=len(items),
               P03=avg(r['P03']for r in items),B=avg(r['B']for r in items),C=avg(r['C']for r in items),
               C_minus_B=avg(delta),C_minus_P03=avg(r['C_minus_P03']for r in items),**countsign(delta),
               reviews_B=sum(r['B_reviews']for r in items),reviews_C=sum(r['C_reviews']for r in items),
               changes=sum(r['changes']for r in items),auto_changed=sum(r['altered_auto']for r in items),
               helped=sum(r['help']for r in items),hurt=sum(r['hurt']for r in items)))
    return rows,summary

def describe(rows):
    manual=[x for x in rows if not x['automatic']]
    auto=[x for x in rows if x['automatic']]
    def n(k,v,xs=rows):return sum(t[k]==v for t in xs)
    return dict(n=len(rows),explicit=n('explicit',1),reviews=len(manual),periodic=n('cause','period'),
        errors=n('cause','error'),both=n('cause','both'),inconsistent=n('pred_response_ok',0,manual),
        review_help=n('gain_hand',1),review_hurt=n('gain_hand',-1),installs=n('change','install'),resets=n('change','reset'),
        rejected=sum((t['change']or'').startswith('reject:')for t in manual),
        later_errors=sum(t['status'].startswith('error:')for t in rows),auto=len(auto),
        auto_revised=sum(t['version']!='base'for t in auto),auto_overrides=n('status','override',auto),
        auto_changed=n('auto_changed',1),auto_help=n('gain_program',1,auto),auto_hurt=n('gain_program',-1,auto),
        mse=avg(t['mse']for t in rows),brier=avg(t['brier']for t in rows),
        program_mse=avg(t['program_mse']for t in rows),program_brier=avg(t['program_brier']for t in rows),
        base_mse=avg(t['base_mse']for t in rows),base_brier=avg(t['base_brier']for t in rows))
def aggregate(rows):
    data=[]
    for kind in ('native','fixed'):
        subset=[x for x in rows if x['kind']==kind]
        for group in ['all']+sorted(set(x['group']for x in subset)):
            for arm in ARMS:
                items=[x for x in subset if (group=='all' or x['group']==group) and x['arm']==arm]
                if not items:continue
                # At the very first split the action is shared but the two outcomes differ.
                # Avoid arbitrarily choosing one outcome in an all-round pooled row.
                if kind=='fixed' and group=='all':continue
                data.append(dict(kind=kind,group=group,arm=arm,**describe(items)))
    return data
