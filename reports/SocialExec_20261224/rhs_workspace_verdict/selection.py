"""Exploratory separation of extra returns to the backup from other program changes.
For a shared pre-split choice, average its continuations before counting the choice.
"""
from common import avg,groupby,wtl

def by_choice(windows,decisions):
    lookup={r['id']:r for r in decisions}
    out=[]
    for (scope,limit,ident),v in groupby(windows,['scope','limit','id']):
        r=lookup[ident]
        shown,hidden=r['shown'],r['hidden']
        if shown==hidden=='previous':kind='both_back'
        elif shown=='previous':kind='extra_back'
        elif hidden=='previous':kind='lost_back'
        elif r['different_version']:kind='other_change'
        else:kind='same_not_back'
        item=dict(scope=scope,limit=limit,id=ident,case=r['case'],at=r['at'],kind=r['kind'],
            group='+'.join(sorted(t['group']for t in v)),past_best=r['past_winner'],
            hidden=hidden,shown=shown,pattern=kind,full=int(all(t['n']==limit for t in v)),
            same_name=r['same_model'],paths=len(v))
        for name in ['active','previous','shown','hidden']:
            for measure in ['mse','brier']:
                k=name+'_'+measure
                item[k]=avg(t[k] for t in v)
        item['delta']=item['shown_mse']-item['hidden_mse']
        item['previous_vs_active']=item['previous_mse']-item['active_mse']
        out.append(item)
    totals=[]
    for (scope,limit),v in groupby(out,['scope','limit']):
        def strata():
            yield 'all', v
            for pattern in sorted({r['pattern']for r in v}):
                yield pattern,[r for r in v if r['pattern']==pattern]
            for best in ['active','previous']:
                yield 'past_'+best,[r for r in v if r['past_best']==best]
            for label in ['native','fixed']:
                yield 'extra_back_'+label,[r for r in v if r['kind']==label and r['pattern']=='extra_back']
            yield 'extra_keep_to_back',[r for r in v if r['pattern']=='extra_back'and r['hidden']=='active']
            yield 'extra_back_same_name',[r for r in v if r['pattern']=='extra_back'and r['same_name']]
        for subset,rows in strata():
            if not rows:continue
            totals.append(dict(scope=scope,limit=limit,subset=subset,n=len(rows),
                cases=len(set(r['case'] for r in rows)),full=sum(r['full']for r in rows),
                **{key:avg(t[key]for t in rows)for key in ['active_mse','previous_mse','hidden_mse','shown_mse','delta','hidden_brier','shown_brier']},
                **wtl(-t['delta']for t in rows),
                previous_better_than_active=sum(t['previous_vs_active']< -1e-9 for t in rows),
                previous_worse_than_active=sum(t['previous_vs_active']>1e-9 for t in rows)))
    return out,totals
