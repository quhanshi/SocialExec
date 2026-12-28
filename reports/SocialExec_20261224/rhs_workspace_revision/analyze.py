"""No inference. Derive all tables from the released local evidence."""
from contrast import *
from common_window import common_window
from diagnostic import evaluate,attribution
from pathlib import Path

TABLES=HERE/'tables'
def decomposition(games,native_rows,flat,series):
    out=[]
    for item in native_rows:
        k=item['case']
        v={a:[t for t in flat if t['case']==k and t['arm']==a]for a in ARMS}
        row={key:item[key]for key in ('case','role','opponent','P03','B','C','C_minus_B')}
        first=next(((x,y) for x,y in zip(v['B'],v['C']) if x['action']!=y['action']),None)
        if first:
            b,c=first
            assert b['public_hash']==c['public_hash'] and b['other']==c['other']
            desc='both_review' if not b['automatic'] and not c['automatic'] else 'both_auto' if b['automatic'] and c['automatic'] else 'mixed'
        row.update(first_t=first[0]['t'] if first else None,first_source=desc if first else 'none')
        for a in ARMS:
            s=[r for r in series if r['case']==k and r['arm']==a]
            assert len(s)==item[a+'_reviews']
            prior=item['P03']
            for t in s:
                assert t['before']==prior
                assert t['after_move']-prior==t['move_full']
                assert t['after_edit']-t['after_move']==t['edit_full']
                prior=t['after_edit']
            assert prior==item[a]
            row[a+'_manual_long']=sum(t['move_full']for t in s)
            row[a+'_edit_long']=sum(t['edit_full']for t in s)
            row[a+'_path_base']=sum(2*win(t['base_action'],t['other'],t['role'])-1 for t in v[a])
            row[a+'_direct_auto']=2*sum(t['gain_over_base']for t in v[a] if t['automatic'])
            row[a+'_direct_manual']=2*sum(t['gain_over_base']for t in v[a] if not t['automatic'])
            assert sum(row[a+key]for key in ('_path_base','_direct_auto','_direct_manual'))==item[a]
        row['manual_delta']=row['C_manual_long']-row['B_manual_long']
        row['edit_delta']=row['C_edit_long']-row['B_edit_long']
        assert row['manual_delta']+row['edit_delta']==row['C_minus_B']
        out.append(row)
    return out

def stability(rows,paths):
    d=[]
    for name in ('both','ToM2'):
        v=[r for r in rows if name=='both'or r['opponent']==name]
        for seed in sorted({r['seed']for r in v}):
            left=[r for r in v if r['seed']!=seed]
            d.append(dict(context=name,omit=seed,units=len(left),difference=avg(t['C_minus_B']for t in left)))
    for key in BRANCHES:
        for r in paths:
            left=[t for t in paths if t['case']!=r['case']]
            d.append(dict(context=key,omit=r['case'],units=len(left),difference=avg(t[key+'_mse_delta']for t in left)))
    return d

def make():
    games=lines(DATA/'games.jsonl')
    baseline=lines(DATA/'baseline.jsonl')
    local={r['case']:r for r in lines(DATA/'native_local.jsonl')}
    receipts=lines(DATA/'receipts.jsonl')
    series=lines(DATA/'sequential.jsonl')
    assert len(local)==len(baseline)==12
    flat,shadow,edits=flatten(games,local)
    measures=aggregate(flat)
    native_rows,native_summary=native_scores(games,baseline,flat,edits)
    points=forecast_points(flat)
    fx=fixed_summary(points)
    paired=paired_paths(points)
    assert len(points)==128 and len(paired)==16
    main,windows=fork_scores(local)
    edit_compare=shadow_contrasts(shadow)
    decomp=decomposition(games,native_rows,flat,series)
    leaveout=stability(native_rows,paired)
    usage=costs(receipts)
    frozen,extra=evaluate(flat)
    return dict(native_pairs=native_rows,native_summary=native_summary,performance=measures,
        fixed_points=points,fixed_summary=fx,fixed_pairs=paired,edits=edits,shadow_summary=edit_compare,
        shadow_steps=shadow,continuations=main,continuation_summary=windows,attribution=decomp,
        common_window=common_window(games,local),sequential=series,leave_one_out=leaveout,api=usage,turns=flat,
        fixed_attribution=attribution(flat),frozen_scores=frozen,frozen_summary=extra)

def analyze():
    tables=make()
    for name,v in tables.items():
        if v:table(TABLES/(name+'.csv'),v)
    print(dump({k:len(v)for k,v in tables.items()}))
if __name__=='__main__':analyze()
