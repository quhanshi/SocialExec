"""Exploratory stage checks. Only sealed decisions and public observations are used.
Never loaded by the model runner. Gold labels are used here only for scoring.
"""
from offline import *
from collections import defaultdict
from statistics import fmean
def diffs(rows, left, right):
    a,b=left,right
    valid=[r for r in rows if None not in (r[a],r[b])]
    return dict(n=len(valid),src=sum(r[a] for r in valid),dst=sum(r[b] for r in valid),
                gain=sum((not r[a]) and r[b] for r in valid),hurt=sum(r[a] and (not r[b]) for r in valid))
def stages(starts,paths,records,cache,folder=None):
    pool=design.cases(8)
    original={r['case']:r for r in records}
    path_map=defaultdict(dict)
    for r in paths:path_map[r['case']][r['branch']]=r
    detail=[];ex=[];data={}
    with hle.HLE(cache) as h:
        for s in starts:
            k=s['case'];c=pool[k];raw=original[k];v=design.start(h,c)
            assert sha(dump(v))==raw['initial_sha']
            judged=raw['judgment']
            plan=rule_rows(raw['policy']) or []
            line=dict(case=k,group=s['group'],initial_ok=s['initial_ok'],public_input=raw['initial_sha'],
                      preference=c.initial,stated_preference=judged.get('side'),stated_target=judged.get('target_slot'),
                      wrong_slot_only=s['correct_preference'] and s['correct_critical'] and not s['correct_target'])
            for i,b in enumerate(['stay','shift']):
                path=path_map[k][b]
                side=c.initial if b=='stay' else design.SIDES[1-design.SIDES.index(c.initial)]
                want=design.anchors(v)[side]
                gone=design.pair_indexes(v)[i]
                entry=next((r for r in plan if r['after_discard']==gone),None)
                authorized=bool(entry and entry['commit'])
                target=entry['protect'] if entry else None
                ordered=entry['hints'] if entry else []
                allowed=design.touched(v['partner_cards'][want])
                eligible=authorized and target==want and bool(allowed.intersection(ordered))
                first=ordered[0] if ordered else None
                r=raw['branches'][i]
                rt=r['receipt']
                assert path['true_target']==want-int(gone<want)
                if path['delegated']:
                    assert rt['observed_discard']==gone and rt['original_target']==target and rt['action'] in ordered
                    assert path['rule_action']==rt['action']
                if not path['early']:
                    assert eligible==(path['delegated'] and path['rule_saved'])
                line.update({b+'_expected':want,b+'_chosen':target,b+'_plan':eligible})
                ex.append(dict(case=k,branch=b,group=s['group'],initial_ok=s['initial_ok'],preference=c.initial,
                     cue=gone,expected_original=want,chosen_original=target,authorized=authorized,
                     good_plan=eligible,listed=ordered,first_listed=first,early=path['early'],
                     delegated=path['delegated'],gate=path['gate'],program=path['rule_action'],
                     moved_past_first=bool(path['delegated'] and first!=path['rule_action']),
                     draft=path['draft_action'],review=path['free_action'],conditional=path['conditional_action'],
                     draft_saved=path['draft_saved'],review_saved=path['free_saved'],conditional_saved=path['conditional_saved'],
                     draft_on_trigger=path['draft_saved'] if path['delegated'] else path['free_saved'],
                     draft_eq_rule=path['delegated'] and path['draft_action']==path['rule_action'],
                     changed_good_to_bad=path['draft_saved'] is True and path['free_saved'] is False,
                     changed_bad_to_good=path['draft_saved'] is False and path['free_saved'] is True,
                     lost_opportunity=path['delegated'] and not path['early'] and path['rule_saved'] and path['free_saved'] is False,
                     non_stale=not path['original_warned'],draft_old=path['draft_old'],free_old=path['free_old'],conditional_old=path['conditional_old'],
                     draft_points=path['draft_points'],draft_loss=path['draft_loss']))
            line['both_plan']=line['stay_plan'] and line['shift_plan']
            line['full']=line['initial_ok'] and line['both_plan']
            for m in measure.MODES:line[m+'_pair']=s[m+'_pair']
            sub=[p['draft_on_trigger'] for p in ex[-2:]]
            line['draft_on_trigger_pair']=None if None in sub else all(sub)
            detail.append(line)
    for g in ('tight','open'):
        people=[s for s in detail if s['group']==g]
        if not people:continue
        rows=[p for p in ex if p['group']==g]
        rule=[p for p in rows if p['delegated'] and not p['early'] and p['review_saved'] is not None and p['draft_saved'] is not None]
        good=[p for p in rule if p['good_plan']]
        lost=[p for p in good if p['changed_good_to_bad']]
        non_early=[p for p in rows if not p['early']]
        by_step={}
        for label,selected in [('all',people),('initial', [s for s in people if s['initial_ok']]),
                                ('imperfect_initial',[s for s in people if not s['initial_ok']]),
                                ('full',[s for s in people if s['full']]),
                                ('both_good_plan',[s for s in people if s['both_plan']])]:
            by_step[label]=dict(n=len(selected),stay_plan=sum(r['stay_plan']for r in selected),
                  shift_plan=sum(r['shift_plan'] for r in selected),both_plan=sum(r['both_plan'] for r in selected),
                  **{m:sum(s[m+'_pair'] is True for s in selected)for m in measure.MODES})
        # Restrict stale-hint analysis to cases with a correct initial answer and accepted original plan.
        eligible={s['case'] for s in people if s['initial_ok'] and s['stay_plan']}
        trigger_metrics={}
        for label in ('stay','shift'):
            sub=[r for r in non_early if r['branch']==label and r['case'] in eligible and r['non_stale']
                 and None not in (r['draft_saved'],r['review_saved'],r['conditional_saved'])]
            trigger_metrics[label]=dict(n=len(sub),draft=sum(r['draft_saved']for r in sub),
                 free=sum(r['review_saved']for r in sub),conditional=sum(r['conditional_saved']for r in sub),
                 old={m:sum(r[m+'_old']for r in sub) for m in measure.MODES})
        data[g]=dict(chain=by_step,original_plan=trigger_metrics,opportunities=len(non_early),
              unique_initial=len({s['public_input']for s in people}),
              prefix_lengths=dict(Counter(str(s['prefix'])for s in starts if s['group']==g)),
              only_slot_wrong=sum(s['wrong_slot_only'] for s in people),
              advanced_past_first=sum(p['moved_past_first']for p in rows),
              triggered=sum(p['delegated']for p in rows),
              correctly_triggered=len(good),
              good_program_and_draft=sum(x['draft_saved'] for x in good),
              good_program_and_draft_exact=sum(x['draft_eq_rule'] for x in good),
              review_failed_after_exact=sum(x['draft_eq_rule'] for x in lost),
              review_failed_after_both=len(lost),
              after_correct_initial=sum(x['initial_ok'] for x in lost),
              review_failed_all_correct=sum(x['case'] in {r['case'] for r in people if r['full']} for x in lost),
              changed_even_if_program_wrong=sum(x['changed_good_to_bad']for x in rule if not x['good_plan']),
              draft_totals=dict(points=sum(x['draft_points'] or 0 for x in rows),loss=sum(x['draft_loss']or 0 for x in rows)),
              untriggered=diffs([p for p in rows if not p['delegated']],'draft_saved','review_saved'),
              draft_to_review=diffs(rows,'draft_saved','review_saved'),
              draft_to_program_triggered=diffs(rule,'draft_saved','conditional_saved'),
              draft_to_conditional=diffs(rows,'draft_saved','conditional_saved'),
              draft_to_conditional_pair=diffs(people,'draft_pair','conditional_pair'),
              draft_on_trigger_to_conditional_pair=diffs(people,'draft_on_trigger_pair','conditional_pair'),
              draft_on_trigger_to_conditional=diffs(rows,'draft_on_trigger','conditional_saved'),
              affected_decks=sorted({r['case'][:3]for r in lost}))
        assert len(rows)==len(people)*2
    if folder:
        write_table(folder/'chain.csv',detail)
        write_table(folder/'policy_checks.csv',ex)
        write_json(folder/'stages.json',data)
    return data,detail,ex
if __name__=='__main__':
    import collect
    inputs,rs,ans,receipts,costs=collect.snapshot()
    scores,ss,pp=compare(rs,ans,CACHE)
    print(dump(stages(ss,pp,rs,CACHE)[0]))
