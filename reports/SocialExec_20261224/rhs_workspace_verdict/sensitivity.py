"""Retrospective follow-up. Keep original window and fixed-sequence extension separate."""
from common import *

def contrast_summary(paired,tail,decisions,turns):
    records=[]
    info={r['id']:r for r in decisions}
    full={(r['path'],r['at']):r for r in tail}
    allturns={(r['path'],r['turn']):r for r in turns}
    for pair in paired:
        z=info[pair['id']]
        past=pair['prior']['rounds']
        def historical(col):
            return avg(mse(t[col],allturns[pair['path'],t[0]]['q'])for t in past)
        for scope in ('registered','extend_fixed_only'):
            trace=pair['trace']
            if scope=='extend_fixed_only'and pair['kind']=='fixed':
                trace=full[pair['path'],pair['at']]['trace']
                assert trace[:len(pair['trace'])]==pair['trace'] and len(trace)==8
            if not trace:continue
            for h in (1,2,4,6,8):
                w=trace[:h]
                row=dict(scope=scope,case=pair['case'],kind=pair['kind'],group=pair['group'],path=pair['path'],
                     at=pair['at'],id=pair['id'],limit=h,n=len(w),same_name=z['same_model'],
                     changed=z['different_version'],category_changed=z['different_selection'],prior_best=pair['earlier'],
                     past_active_mse=historical(2),past_previous_mse=historical(3))
                for k in ('active','previous','shown','hidden'):
                    row[k+'_mse']=avg(mse(r['values'][k][1],r['q'])for r in w)
                    row[k+'_brier']=avg(mse(r['values'][k][1],r['y'])for r in w)
                row['delta']=delta(row['shown_mse'],row['hidden_mse'])
                row['delta_brier']=row['shown_brier']-row['hidden_brier']
                row['prior_best_mse']=row[row['prior_best']+'_mse']if row['prior_best']!='tie'else None
                records.append(row)
    avg_rows=[]
    for (scope,h),raw in groupby(records,['scope','limit']):
        # Prefix shared by two branches is counted once, averaging its two continuations.
        group={}
        for (original,),v in groupby(raw,['id']):
            r=v[0]
            group[original]=dict(**{k:r[k]for k in ('kind','same_name','changed','category_changed','case')},
                **{k:avg(t[k]for t in v)for k in ('delta','delta_brier','hidden_mse','shown_mse','hidden_brier','shown_brier','prior_best_mse')},
                full=int(all(t['n']==h for t in v)))
        values=list(group.values())
        for name,rows in [('all',values),('changed',[v for v in values if v['changed']]),
            ('changed_full',[v for v in values if v['changed'] and v['full']]),
            ('changed_same_receipt',[v for v in values if v['changed']and v['same_name']]),
            ('category_changed',[v for v in values if v['category_changed']]),
            ('fixed_changed',[v for v in values if v['changed']and v['kind']=='fixed']),
            ('native_changed',[v for v in values if v['changed']and v['kind']=='native'])]:
            if rows:
                avg_rows.append(dict(scope=scope,limit=h,subset=name,n=len(rows),cases=len({x['case']for x in rows}),
                    **{k:avg(t[k]for t in rows)for k in ('hidden_mse','shown_mse','delta','hidden_brier','shown_brier','prior_best_mse')},
                    **wtl(-t['delta']for t in rows if t['delta']is not None)))
    return records,avg_rows

def attribute(native,events):
    rows=[]
    for z in native:
        out={k:z[k]for k in ('case','role','opponent','P03','R','D','delta')}
        for a in ARMS:
            v=[r for r in events if r['case']==z['case']and r['arm']==a]
            start=z['P03']
            for r in v:
                assert r['before']==start and start+r['move_full']==r['after_move']
                start+=r['net']
                assert r['after_move']+r['edit_full']==start==r['after_edit']
            assert start==z[a]
            out[a+'_move']=sum(r['move_full']for r in v)
            out[a+'_edit']=sum(r['edit_full']for r in v)
        out['move_difference']=out['D_move']-out['R_move']
        out['edit_difference']=out['D_edit']-out['R_edit']
        assert out['delta']==out['move_difference']+out['edit_difference']
        rows.append(out)
    return rows
