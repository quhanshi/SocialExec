"""Human-readable per-window audit trail made after the live experiment.
Only public observations and structured final answers enter this export.
"""
from offline import *
from itertools import product
from collections import Counter
def audit(starts,paths,records,checks,receipts,cache,folder=None):
    pool=design.cases(8)
    states={s['case']:s for s in starts}
    pp={(p['case'],p['branch']):p for p in paths}
    check={(p['case'],p['branch']):p for p in checks}
    rows=[];summary={}
    for group in ('tight','open'):
        if any(s['group']==group for s in starts):
            summary[group]=dict(same_public_input_pairs=0,middle_actions=0,middle_revised=0,
                 program_right_review_wrong_safe_now=0,unsafe_or_ambiguous=0,
                 has_sure_play=0,good_plan_with_sure_play=0,good_plan_no_sure_play=0,overturned_with_sure_play=0,
                 overturned_without_sure_play=0,newly_bad_despite_exact_draft=0,first_bad_draft=0,
                 reviewed_and_fixed=0,early_no_trigger=0,matched_but_wrong=0,lost_with_no_trigger=0)
    with hle.HLE(cache)as h:
        for raw in records:
            k=raw['case']
            if k not in states:continue
            c=pool[k];stats=summary[c.budget]
            it=iter(raw['middle'])
            init,moves,branches=design.play_prefix(h,c,lambda v:next(it)['free'])
            stats['middle_actions']+=len(moves)
            stats['middle_revised']+=sum(e['draft']!=e['free']for e in raw['middle'])
            priors=[r for r in receipts if r['c']==k and r['state']=='ok']
            assert len(priors)==6+2*len(moves)
            assert [r['stage']for r in priors]==['judge','policy']+['middle_draft','middle_review']*len(moves)+['window_draft','window_review']*2
            assert all(a['id']<b['id'] for a,b in zip(priors,priors[1:]))
            order=[0,1] if int(raw['initial_sha'][-1],16)%2 else [1,0]
            labels=[r['model'] for r in priors]
            for i,x in enumerate(branches):
                b=['stay','shift'][i]
                v=x.current
                p=pp[k,b];chk=check[k,b]
                assert p['visible_signature']==sha(dump(v))
                safe=[j for j,belief in enumerate(v['own'])
                      if 'play:'+str(j) in v['legal'] and belief['colors'] and belief['ranks'] and
                      all(n==v['fireworks'][col] for col,n in product(belief['colors'],belief['ranks']))]
                good=p['delegated'] and not p['early'] and p['rule_saved'] and p['free_saved'] is not None
                bad=p['delegated'] and not p['early'] and (p['rule_saved'] is False) and p['free_saved'] is not None
                changed=good and not p['free_saved']
                safe_move=p['free_action'] in ['play:'+str(j)for j in safe]
                stats['has_sure_play']+=bool(safe)
                if good:stats['good_plan_with_sure_play' if safe else 'good_plan_no_sure_play']+=1
                if changed:
                    stats['program_right_review_wrong_safe_now' if safe_move else 'unsafe_or_ambiguous']+=1
                    stats['overturned_with_sure_play' if safe else 'overturned_without_sure_play']+=1
                    stats['newly_bad_despite_exact_draft']+=p['draft_action']==p['rule_action']
                    stats['first_bad_draft']+=p['draft_saved'] is False
                if bad:stats['reviewed_and_fixed']+=p['free_saved'] is True
                stats['early_no_trigger']+=p['early'] and not p['delegated']
                stats['matched_but_wrong']+=bad
                stats['lost_with_no_trigger']+=not p['delegated'] and p['free_saved'] is False
                if p['early']:kind='early'
                elif not p['delegated']:kind='released'
                elif p['rule_saved'] and p['free_saved'] is False:kind='regret' if p['draft_saved'] else 'draft_error'
                elif p['rule_saved'] is False and p['free_saved']:kind='rescue'
                elif p['rule_saved'] is False and not p['free_saved']:kind='both_miss'
                elif p['free_saved'] and p['free_action']!=p['rule_action']:kind='equivalent'
                else:kind='match'
                if p['free_saved'] is None or p['draft_saved'] is None:kind='missing'
                idx=-4+2*order.index(i)
                reviews=priors[idx],priors[idx+1]
                assert [r['stage'] for r in reviews]==['window_draft','window_review']
                fields=('case','group','branch','wait','prefix','early','initial_ok','actual_card','gate','delegated',
                        'true_target','rule_target','old_target','rule_action','rule_saved','rule_loss','rule_reply','rule_points',
                        'draft_action','draft_saved','draft_loss','draft_reply','draft_points',
                        'free_action','free_saved','free_loss','free_reply','free_points',
                        'conditional_action','conditional_saved','conditional_loss','conditional_reply','conditional_points')
                item={key:p[key] for key in fields}
                item.update(kind=kind,prior_cards=init['partner_cards'],cards=v['partner_cards'],
                    previous_side=c.initial,reported=raw['judgment'],intervening=list(moves),
                    cue=chk['cue'],intended_original=chk['chosen_original'],required_original=chk['expected_original'],
                    allowed_hints=chk['listed'],authorized=chk['authorized'],safe_now=safe,
                    final_safe_play=safe_move,tokens_left=v['information'],earlier_cue=design.convention(init['history'],0),
                    receipt_ids=[r['id'] for r in reviews],alternate_label=any(m!=MODEL for m in labels))
                rows.append(item)
    for g,stats in summary.items():
        stats['same_public_input_pairs']=sum(n==2 for n in Counter(r['initial_sha'] for r in records
             if r['case'] in states and states[r['case']]['group']==g).values())
        stats['case_kinds']=dict(Counter(r['kind'] for r in rows if r['group']==g))
    if folder:
        write_log(folder/'windows.jsonl',rows)
        write_json(folder/'inspection.json',summary)
    return summary,rows
if __name__=='__main__':
    import evidence,collect
    _,rs,ans,rec,cost=collect.snapshot()
    t,ss,pp=compare(rs,ans,CACHE)
    stage,chain,checks=evidence.stages(ss,pp,rs,CACHE)
    print(dump(audit(ss,pp,rs,checks,rec,CACHE)[0]))
