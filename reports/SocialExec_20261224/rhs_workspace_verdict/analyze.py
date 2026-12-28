"""Pure scoring and slicing of the local proof. No inference and no generated code execution."""
from matched import *
import diagnose,sensitivity,selection
TABLES=HERE/'tables'
def unpack():
    return lines(DATA/'games.jsonl'),lines(DATA/'receipts.jsonl'),lines(DATA/'paired.jsonl'),lines(DATA/'native_q.jsonl'),json.loads((DATA/'reference.json').read_bytes())
def leave_one_out(native,fixed):
    rows=[]
    for group in ('native','ToM2','WSLS'):
        v=[r for r in native if group=='native'or r['opponent']==group]
        for s in sorted(set(t['seed']for t in v)):
            w=[t for t in v if t['seed']!=s]
            if w:rows.append(dict(group=group,omit=s,n=len(w),R=avg(t['R']for t in w),D=avg(t['D']for t in w),delta=avg(t['delta']for t in w)))
    for g in BRANCHES:
        for z in fixed:
            w=[t for t in fixed if t['case']!=z['case']]
            if w:rows.append(dict(group=g,omit=z['case'],n=len(w),R=avg(t[g+'_R_mse']for t in w),D=avg(t[g+'_D_mse']for t in w),delta=avg(t[g+'_delta']for t in w)))
    return rows
def decision_counts(choices):
    # A shared prefix is a single decision in one arm. The same answer may serve both arms.
    cases=list({(x['case'],x['arm'],x['signature']):x for x in choices}.values())
    result=[]
    for name in ('all','native','fixed','WSLS','ToM2'):
        for arm in ARMS:
            a=[r for r in cases if r['arm']==arm and name in ('all',r['group'],r['kind'])]
            b=[r for r in a if r['comparison']]
            strict=[r for r in b if r['old_winner']!='tie']
            if not a:continue
            result.append(dict(group=name,arm=arm,unique=len(a),pairs=len(b),shown=sum(r['shown'] for r in b),
                strict=len(strict),past_best=sum(t['choice']==t['old_winner']for t in strict),
                **{cmd:sum(t['choice']==cmd for t in b)for cmd in ('active','previous','reset','write')},
                kept_while_previous_better=sum(t['choice']=='active' and t['old_winner']=='previous'for t in b),
                switches=sum(t['changed'] for t in a),written=sum(t['command']=='install'for t in a),
                backs=sum(t['command']=='back'for t in a),resets=sum(t['command']=='reset'for t in a),
                errors=sum(t['command'].startswith('reject:')for t in a),
                miss=sum(t['stage']=='error'for t in a),period=sum(t['stage']=='period'for t in a),
                both=sum(t['stage']=='both'for t in a)))
    return result
def bill_table(games,bills):
    observed=defaultdict(set)
    for g in games:
        for t in g['turns']:
            for sig in t.get('attempts',[]):observed[key(g),sig].add(g['arm'])
    b=[]
    for r in bills:
        category=''.join(sorted(observed[r['c'],r['sig']]))or'paired_only'
        if category=='DR':category='shared'
        b.append(dict(r,category=category,provider=r['model'] or 'no_response',kind=r['c'].split('/')[0]))
    out=[]
    for axes in ([],['category'],['provider'],['stage'],['state'],['kind','category'],['category','provider']):
        for label0,v in groupby(b,axes):
            out.append(dict(axes='/'.join(axes)or'all',level='/'.join(label0)or'all',
                attempts=len(v),responses=sum(r['state']=='ok' for r in v),
                length=sum(r['finish']=='length'for r in v),
                inputs=sum(r['ni']or 0 for r in v),outputs=sum(r['no']or 0 for r in v),
                receipt_usd=str(sum(Decimal(r['usd']or 0)for r in v)),
                estimated_usd=str(sum(Decimal(r.get('expected_usd',0))for r in v))))
    return out
def in_context_effects(records):
    # Same situation on the D branch. The two immediate suggestions face the same opponent move.
    out=[]
    for group in sorted({r['group']for r in records}|{'native'}):
        v=[t for t in records if (group==t['group'] or group==t['kind'])]
        if not v:continue
        out.append(dict(group=group,n=len(v),
            hidden_correct=sum(t['hidden_win']for t in v),shown_correct=sum(t['shown_win']for t in v),
            help=sum(t['shown_win']>t['hidden_win']for t in v),hurt=sum(t['shown_win']<t['hidden_win']for t in v),
            **{k:avg(t[k]for t in v)for k in ('hidden_brier','shown_brier','hidden_mse','shown_mse')}))
    return out
def build(games,receipts,paired,qs,reference):
    turns,choices=flatten(games,{r['path']:r['qs']for r in qs})
    by_turn={(t['path'],t['turn']):t for t in turns}
    native,summary=native_scores(games,reference)
    points=fixed_points(turns)
    fx,by_case=fixed_summary(points)
    context=context_table(paired,receipts)
    ctable=context_summary(context)
    step,windows,forks=follow_tables(paired,context)
    immediate=[]
    for x in paired:
        t=by_turn[x['path'],x['at']]
        v=dict(id=x['id'],case=x['case'],kind=x['kind'],group=x['group'],path=x['path'],turn=x['at'],q=t['q'],y=t['y'])
        for a in ('hidden','shown'):
            v[a+'_win']=int(net(x[a+'_action'],t['y'],t['role'])==1)
            v[a+'_brier']=mse(x[a+'_p1'],t['y'])
            v[a+'_mse']=mse(x[a+'_p1'],t['q'])
        immediate.append(v)
    exposures=diagnose.exposure(paired,context,games)
    epochs=lines(DATA/'sequential.jsonl')
    attribution=sensitivity.attribute(native,epochs)
    more,checks=sensitivity.contrast_summary(paired,lines(DATA/'tail_fixed.jsonl'),context,turns)
    picks,pick_summary=selection.by_choice(more,context)
    return dict(native_pairs=native,native_summary=summary,turns=turns,decisions=choices,
          selection_windows=picks,selection_summary=pick_summary,
          sequential=epochs,attribution=attribution,window_sensitivity=more,window_summary=checks,
          matched_exposure=exposures,matched_subgroups=diagnose.breakdown(exposures),fixed_subgroups=diagnose.actual_common(points),
          matched_lag=diagnose.lag_effects(step),continuations_by_case=diagnose.by_case(forks),
          decision_summary=decision_counts(choices),performance=measure(turns),
          fixed_points=points,fixed_summary=fx,fixed_pairs=by_case,
          leave_one_out=leave_one_out(native,by_case),matched_choices=context,matched_summary=ctable,
          matched_steps=step,matched_windows=windows,matched_future=future_summary(windows),
          native_continuations=forks,continuation_summary=future_summary(forks,True),
          matched_immediate=immediate,immediate_summary=in_context_effects(immediate),costs=bill_table(games,receipts))
def make():return build(*unpack())
if __name__=='__main__':
    result=make()
    for n,rows in result.items():
        if rows:table(TABLES/(n+'.csv'),rows)
    print(dump({n:len(rows)for n,rows in result.items()}))
