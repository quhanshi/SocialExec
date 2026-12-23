"""Aggregate paired replays without conflating seeds, retries and decisions."""
import csv
import statistics
from collections import Counter, defaultdict
from trace_audit import HERE, QUEUES, ROOT, write, avg


def rows(path):
    with path.open(encoding='utf-8-sig') as f:
        return list(csv.DictReader(f))


def summarize():
    boards = defaultdict(dict)
    for label in QUEUES:
        for e in rows(HERE / label / "ct_episodes.csv"):
            if e["arm"] in ("A","F4"):
                k = (e["item"], e["seat"], e["partner"], e["seed"])
                boards[k][label+"_"+e["arm"]] = float(e["score"])
    assert len(boards) == 24 and all(len(v) == 4 for v in boards.values())
    repl = []
    for k, scores in sorted(boards.items()):
        d1, d2 = (scores[p+"_F4"] - scores[p+"_A"] for p in ("p1","p2"))
        repl.append(dict(item=k[0],seat=k[1],partner=k[2],seed=k[3],**scores,
                         p1_diff=d1,p2_diff=d2,average_diff=(d1+d2)/2))
    write(HERE, 'ct_repeats', repl)

    conditions = []
    for label in QUEUES:
        audit = ROOT / "runs/parallel" / QUEUES[label] / 'audit'
        paired = [s for s in rows(audit / 'scores.csv') if s['complete_pair']=='True']
        for a in rows(audit / 'arms.csv'):
            b, arm = a['benchmark'], a['arm_alias']
            eps = [e for e in rows(HERE/label/(b+'_episodes.csv')) if e['arm'] == arm]
            assert abs(float(a['paired_score_mean']) - statistics.mean(
                float(e['score']) for e in paired if e['benchmark']==b and e['arm_alias']==arm)) < 1e-7
            assert len(eps) == int(a['completed']) - int(a['parse_failures'])
            for group in ['all'] + sorted({e['partner'] for e in eps}):
                g = [e for e in eps if group in ('all', e['partner'])]
                row = dict(batch=label,benchmark=b,arm=arm,partner=group,scored=len(g),
                           valid_mean=avg([float(r['score']) for r in g]))
                for k in ('deal','sent_mutual','wins','conditional_wins','switches','own_points',
                          'partner_points','own_miss','partner_miss','hints_answered','partner_scored_after_hint',
                          'partner_missed_after_hint','missed_safe_hint'):
                    if g and g[0].get(k):
                        row[k] = round(sum(float(e[k]) for e in g),4)
                conditions.append(row)
    write(HERE,'strata', conditions)

    costs = []
    for label in QUEUES:
        audit = ROOT / "runs/parallel" / QUEUES[label] / 'audit'
        arms = rows(audit / 'arms.csv')
        for a in arms:
            b, arm = a['benchmark'], a['arm_alias']
            base, = [e for e in arms if e['benchmark']==b and e['arm_alias']=='A']
            def weighted(x, w):
                return int(x['input_tokens']) + w * int(x['output_tokens'])
            costs.append(dict(batch=label,benchmark=b,arm=arm,score=round(float(a['paired_score_mean']),4),
                              paired_conditions=a['complete_pairs'],decisions=a['turns'],
                              inputs=a['input_tokens'], outputs=a['output_tokens'],calls=a['model_calls'],
                              repeats_static=a['repeat_library_doc_turns'],repeat_task_same=a['same_task_doc_turns'],
                              repeat_task_changed=a['changed_task_doc_turns'], pool_calls=a['pool_helper_calls'],
                              reruns=a['script_reuse_turns'],old_files=a['script_available_turns'],
                              submissions=a['program_submissions'], literal_auto=a['literal_submissions'],
                              ratio_output_4x=round(weighted(a,4)/weighted(base,4),3),
                              ratio_output_5x=round(weighted(a,5)/weighted(base,5),3)))
    write(HERE, 'costs', costs)

    branches=[]
    for label in QUEUES:
        t = rows(HERE/label/'hanabi_events.csv')
        for arm in ['all'] + sorted({r['arm'] for r in t}):
            h = [r for r in t if r['partner']=='hle_simple' and r['next_miss']=='1' and arm in ('all',r['arm'])]
            counts = Counter(r['discard_test'] for r in h)
            branches.append(dict(batch=label,arm=arm,miss_after_hint=len(h),
                                 no_playable=sum(r['playable']=='0' for r in h),
                                 playable_but_no_safe_hint=sum(r['playable']!='0' and r['safe_count']=='0' for r in h),
                                 had_safe_hint=sum(r['safe_count']!='0' for r in h),
                                 discard_illegal=counts['illegal'], discard_no_miss=counts['no_miss'],
                                 discard_miss=counts['miss'],discard_terminal=counts['terminal']))
    write(HERE, 'hint_alternatives', branches)


if __name__ == '__main__':
    summarize()
