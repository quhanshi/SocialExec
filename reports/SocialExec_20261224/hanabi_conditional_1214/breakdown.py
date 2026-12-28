"""Supplementary checks, explicitly separate from the prespecified analysis."""
from offline import *
from collections import defaultdict
from itertools import product
def build(starts,paths,receipts,folder=None):
    by_case=defaultdict(set)
    for r in receipts:
        if r['state']=='ok':by_case[r['c']].add(r['model'])
    group_rows=[];cells=[];details=[];mix={};results={}
    for group in ['tight','open']:
        ss=[s for s in starts if s['group']==group]
        if not ss:continue
        cases={x['case']for x in ss}
        pp=[p for p in paths if p['group']==group and p['free_saved']!=None]
        xx=[p for p in pp if p['delegated'] and not p['early'] and p['draft_saved']!=None]
        mix[group]={}
        for subset,selected in [
            ('exact', {c for c in cases if by_case[c]=={MODEL}}),
            ('has_dated_spelling',{c for c in cases if by_case[c]!={MODEL}}),
            ('initial_correct',{s['case']for s in ss if s['initial_ok']}),
            ('initial_missed',{s['case']for s in ss if not s['initial_ok']}),
            ('wait_1',{s['case']for s in ss if s['wait']==1}),
            ('wait_3',{s['case']for s in ss if s['wait']==3}),
            ('no_early',{s['case']for s in ss if not s['early']}),
        ]:
            r=measure.pairs([s for s in ss if s['case']in selected],'pair')
            group_rows.append(dict(group=group,subset=subset,**r));mix[group][subset]=r
        cnt=Counter(tuple(p[m+'_saved'] for m in ('rule','draft','free')) for p in xx)
        for combo in product((True,False),repeat=3):
            cells.append(dict(group=group,program_saved=combo[0],draft_saved=combo[1],review_saved=combo[2],n=cnt[combo]))
        bad=[p for p in xx if p['rule_saved'] and not p['free_saved']]
        good=[p for p in xx if not p['rule_saved'] and p['free_saved']]
        compat=[p for p in xx if p['rule_action']!=p['free_action'] and p['rule_saved'] and p['free_saved']]
        ans=dict(common=len(xx),program_correct=sum(x['rule_saved'] for x in xx),
                 program_incorrect=sum(not x['rule_saved'] for x in xx),
                 equivalent=len(compat),thrown_out=len(bad),rescued=len(good),
                 already_wrong=sum(not x['draft_saved'] for x in bad),
                 already_repaired=sum(x['draft_saved'] for x in good),
                 overturned_at_review=sum(x['draft_saved'] for x in bad),
                 corrected_at_review=sum(not x['draft_saved'] for x in good),
                 one_point_instead=sum(x['free_points']==1 for x in bad),
                 played_slot_zero=sum(x['free_action']=='play:0' for x in bad),
                 avoidable_ceiling=sum(x['free_loss']for x in bad),
                 cost_of_errors=sum(x['conditional_loss'] for x in good),
                 unprotected_opportunities=sum(not p['early']for p in pp),
                 late_success=measure.pairs([p for p in pp if not p['early']],'saved'),
                 full_coverage=sum(s['delegated']==2 for s in ss))
        results[group]=ans
        for p in pp:
            if (not p['delegated'] or p['rule_action']==p['free_action']) and p['draft_action']==p['free_action']:continue
            if p['conditional_saved']>p['free_saved']:effect='conditional_win'
            elif p['conditional_saved']<p['free_saved']:effect='review_win'
            else:effect='same_outcome'
            details.append(dict(case=p['case'],group=p['group'],branch=p['branch'],effect=effect,
                delegated=p['delegated'],early=p['early'],risk=p['actual_card'],rule=p['rule_action'],
                draft=p['draft_action'],review=p['free_action'],conditional=p['conditional_action'],
                draft_saved=p['draft_saved'],review_saved=p['free_saved'],conditional_saved=p['conditional_saved'],
                free_loss=p['free_loss'],conditional_loss=p['conditional_loss'],review_points=p['free_points'],
                conditional_points=p['conditional_points']))
        assert len(xx)==ans['program_correct']+ans['program_incorrect']
        if all(r['draft_saved'] is not None for r in pp):
            assert len(bad)==sum(x['conditional_saved']>x['free_saved'] for x in pp)
            assert len(good)==sum(x['conditional_saved']<x['free_saved'] for x in pp)
    if folder:
        write_table(folder/'effects.csv',details)
        write_table(folder/'subsets.csv',group_rows)
        write_table(folder/'trace_cells.csv',cells)
        write_json(folder/'extra.json',dict(rule_review=results,subsets=mix))
    return results,mix,details,cells
if __name__=='__main__':
    import collect
    totals,starts,paths,costs=collect.collect()
    res,mix,details,cells=build(starts,paths,collect.snapshot()[3])
    print(dump(res))
    print(dump(mix))
