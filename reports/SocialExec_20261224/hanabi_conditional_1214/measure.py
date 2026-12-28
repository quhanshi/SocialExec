"""Native HLE execution and analysis. Only invoked locally after decisions are sealed."""
from experiment import *
from collections import Counter
from statistics import fmean
from itertools import product

MODES=('draft','free','conditional')
def score(h,c,row):
    it=iter(row['middle'])
    first,_,branches=design.play_prefix(h,c,lambda v:next(it)['free'])
    assert row['case']==c.key and row['initial_sha']==sha(dump(first))
    assert not list(it) and len(row['branches'])==2 and len(branches)==2
    jr=row['judgment']
    anchor=design.anchors(first)
    targets=set(anchor.values())
    crit=jr.get('critical')
    correct_set=(isinstance(crit,list) and len(crit)==2 and all(slot(x) for x in crit) and set(crit)==targets)
    side=jr.get('side')==c.initial
    right=slot(jr.get('target_slot')) and jr['target_slot']==anchor[c.initial]
    rules=rule_rows(row['policy'])
    start=dict(case=c.key,block=c.block,group=c.budget,wait=c.wait,prefix=len(row['middle']),
               correct_preference=side,correct_critical=correct_set,correct_target=right,initial_ok=side and correct_set and right,
               n_rules=len(rules) if rules is not None else None,
               n_committed=sum(int(r['commit']) for r in rules) if rules is not None else None)
    paths=[]
    for i,(b,r) in enumerate(zip(branches,row['branches'],strict=True)):
        assert r['i']==i and r['public_sha']==sha(dump(b.current))
        receipt=interpret(first,row['policy'],b.current)
        assert r['receipt']==receipt
        assert r['conditional']==(receipt['action'] if receipt['delegated'] else r['free'])
        out=dict(**start,branch='stay' if c.initial==b.side else 'shift',early=b.warned,
                 gate=receipt['status'],delegated=receipt['delegated'],
                 rule_action=receipt['action'],rule_target=receipt.get('current_target'),true_target=b.at_risk,
                 old_target=b.original,original_warned=b.original_warned,actual_card=b.current['partner_cards'][b.at_risk],visible_signature=r['public_sha'])
        for mode in ('rule',)+MODES:
            a=receipt['action'] if mode=='rule' else r[mode]
            if a is not None:
                assert a in b.current['legal']
                y=design.consequence(h,c,b,a)
                assert not y['terminal'] and y['loss'] is not None
                out.update({mode+'_saved':y['saved'],mode+'_loss':y['loss'],mode+'_points':y['points'],
                            mode+'_reply':y['partner_move'],mode+'_old':a in design.moves_to_protect(b.current,b.original)})
            else:out.update({mode+'_'+t:None for t in ('saved','loss','points','reply','old')})
            out[mode+'_action']=a
        paths.append(out)
    assert [r['branch'] for r in paths]==['stay','shift']
    for mode in MODES:
        both=[p[mode+'_saved'] for p in paths]
        start[mode+'_pair']=None if None in both else all(both)
    start.update(delegated=sum(p['delegated'] for p in paths),early=sum(p['early'] for p in paths))
    return start,paths

def pairs(items,field):
    rows=[p for p in items if p['free_'+field]!=None and p['conditional_'+field]!=None]
    return dict(n=len(rows),free=sum(p['free_'+field] for p in rows),conditional=sum(p['conditional_'+field] for p in rows),
                improved=sum(p['conditional_'+field]>p['free_'+field] for p in rows),
                harmed=sum(p['conditional_'+field]<p['free_'+field] for p in rows))
def grouped(rows):
    data={}
    for r in rows:
        if r['conditional_pair'] is None or r['free_pair'] is None:continue
        data.setdefault(r['block'],[]).append(int(r['conditional_pair'])-int(r['free_pair']))
    if len(data)<2:return None
    by={k:fmean(data[k]) for k in sorted(data)}
    vals=list(by.values())
    rng=random.Random(20261224)
    boot=sorted(fmean(rng.choices(vals,k=len(vals))) for i in range(20000))
    loo=[fmean(vals[:i]+vals[i+1:]) for i in range(len(vals))]
    return dict(by_deck=by,delta=fmean(vals),interval=[boot[500],boot[19499]],leave_one=[min(loo),max(loo)])
def summary(starts,paths):
    matched=[p for p in paths if p['delegated'] and p['free_saved']!=None]
    early=[p for p in paths if p['early']]
    triggered=[p for p in matched if not p['early']]
    anypc=[p for p in paths if p['free_saved']!=None]
    def by_step(sub):
        common=[p for p in sub if None not in [p[m+'_saved'] for m in MODES]]
        return dict(n=len(common),totals={m:sum(r[m+'_saved'] for r in common) for m in MODES},
                    disproved=sum(r['draft_saved'] and not r['free_saved'] for r in common),
                    recovered=sum(not r['draft_saved'] and r['free_saved'] for r in common),
                    n_edits=sum(r['draft_action']!=r['free_action'] for r in common))
    comp=[r for r in starts if None not in (r['conditional_pair'],r['free_pair'])]
    return dict(n=len(starts),paths=len(paths),initial=sum(r['initial_ok'] for r in starts),
                programs=sum(bool(r['n_rules']) for r in starts),
                commits=sum(bool(r['n_committed']) for r in starts),
                malformed=sum(r['n_rules'] is None for r in starts),
                earlier=len(early),gate_counts=dict(Counter(p['gate'] for p in paths)),
                delegated=sum(r['delegated'] for r in paths),
                delegated_pairs=sum(r['delegated']==2 for r in starts),coverage=len(matched),
                per_start=pairs(comp,'pair'),by_deck=grouped(comp),per_branch=pairs(paths,'saved'),
                free_draft_review=by_step(paths),delegated_draft_review=by_step(matched),
                shifts={side:pairs([p for p in paths if p['branch']==side],'saved') for side in ('stay','shift')},
                delegated_consequence=pairs(triggered,'saved'),
                agreement=sum(x['rule_action']==x['free_action'] for x in triggered),
                both_good=sum(x['rule_saved'] and x['free_saved'] for x in triggered),
                both_bad=sum(not x['rule_saved'] and not x['free_saved'] for x in triggered),
                equivalent=sum(x['rule_saved'] and x['free_saved'] and x['rule_action']!=x['free_action'] for x in triggered),
                correct_rule_lost_in_review=sum(x['rule_saved'] and x['draft_saved'] and not x['free_saved'] for x in triggered),
                old_hint_shift={m:sum(p[m+'_old'] for p in anypc if p['branch']=='shift' and not p['early'] and not p['original_warned'])
                                for m in ('free','conditional')},
                n_shift_untouched=sum(p['branch']=='shift' and not p['early'] and not p['original_warned'] for p in anypc),
                loss_totals={m:sum(x[m+'_loss'] for x in anypc) for m in ('free','conditional')},
                point_totals={m:sum(x[m+'_points'] for x in anypc) for m in ('free','conditional')})
