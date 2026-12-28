"""Supplementary offline explanations. Only uses the local completed decision logs.
No new model calls and no substitution of actions in the benchmark score."""
from collections import Counter,defaultdict
from contextlib import closing
from pathlib import Path
from copy import deepcopy
from decimal import Decimal
from statistics import fmean
import argparse,json,csv
from socialrsi.experiments.socialexec_loop import ledger
from socialrsi.experiments.socialexec_loop.plan import dump,require,sha
from socialrsi.experiments.socialexec_skill.history import report,batch
from socialrsi.experiments.hanabi_gap import scoring,hle,design
from socialrsi.workspace import hanabi_faces as faces
from analyse import save,avg,contrast


def read_rows(root,lane):
    with closing(ledger.open_db(root/lane,True)) as db:
        db.execute('begin')
        records={k:json.loads(v) for k,v in db.execute("select scenario,payload from done")}
        req={(k,t,i):(json.loads(b),a) for k,t,i,b,a in db.execute(
            "select scenario,turn,trial,body,answer from req where state='ok'")}
    return records,req


def compare_native(root,out):
    rows,req=read_rows(root,'G')
    by_game=defaultdict(Counter)
    audited=defaultdict(Counter)
    forecast=defaultdict(list)
    samples=[]
    choices=[]
    def counts(path,z,owner,t,stage):
        attempts=z['attempts']
        invalid=[]
        for i,entry in enumerate(attempts):
            if 'issue' not in entry:continue
            err=entry['issue']
            path['invalid_replies']+=1
            ref=next(w for w in owner['wire'] if (w['turn'],w['trial'])==(t,i))
            key=ref['owner'],t,i
            body,ans=req[key]
            try:reply=json.loads(ans)
            except ValueError:reply=None
            if type(reply) is dict and 'p' in reply and 'unexpected fields' in str(err):
                path['invalid_top_p']+=1
                invalid.append(i)
        if invalid:
            path['turns_with_top_p_rejected']+=1
            path['top_p_recovered']+=int(stage=='done')
            path['top_p_followed_by_program']+=int(stage=='done' and z.get('program',False))
    for s in sorted({k[1:] for k in rows}):
        if not all(a+s in rows for a in 'VH'):continue
        v,h=(rows[a+s] for a in 'VH')
        batch.check_pair(v,h)
        game=v['game']
        for r in (v,h):
            a=r['arm']
            ct=by_game[game+'/'+a]
            act=audited[game+'/'+a]
            if 'failed_attempts' in r:
                counts(act,dict(attempts=r['failed_attempts']),r,r['failed_turn'],'failed')
            if 'payload' not in r:continue
            ts=r['payload']['turns']
            for z in ts:
                counts(act,z,r,z['turn'],'done')
                if z['review'] is not None:act['reviews']+=1
                if z['changed']:act['changes']+=1
                if z['edit']=='back':act['rollbacks']+=1
                if z['edit']=='shadow':act['shadow']+=1
            # When attribution is possible, check the arithmetic of same-prefix payoffs across predictions.
            if game!='rhs' or 'payload' not in v or 'payload' not in h:continue
            seat=r['payload']['seat']
            for z in ts:
                y=z['settled']['y']
                if z['move']==z['base']['move']:continue
                q=z['offline_q']
                response='program' if z['program'] else 'manual'
                win=z['public_feedback'][0]['my_payoff']==1
                require(win==((z['move']['action']==y)==(seat=='seeker')),'binary payoff')
                ct[response+'_changes']+=1
                ct[response+'_wins']+=int(win)
                if q is not None:
                    prob=q if ((z['move']['action']==1)==(seat=='seeker')) else 1-q
                    forecast[a+'/'+response].append(prob)
                    choices.append(dict(case=s,unit=r['opening'][:14],arm=a,executor=response,
                                        won=int(win),expected=prob,even=0.5))
            for d in report.tests(r):
                if not (d['installed'] or d['tracked']):continue
                n=d['next_differences'] or 0
                delta=d['next_delta'] or 0
                require((2*n+delta)%4==0 and abs(delta)<=2*n,'paired score algebra')
                if d['installed']:
                    x=ts[d['turn']-1]
                    follow=ts[d['turn']-1:d['turn']-1+(d['next_turns'] or 0)]
                    require(len(follow)==d['next_turns'],'bad forward count')
                    for z in follow:
                        require(z['version']==x['version'] and z['backup']==x['backup'],'version switch')
                reason=('none' if d['delta'] is None else 'positive' if d['delta']>0 else
                        'negative' if d['delta']<0 else 'tie')
                samples.append(dict(case=s,seat=seat,arm=a,turn=d['turn'],status=d['status'],
                                    shown=d['shown'],first=d['first'],installed=d['installed'],
                                    tracked=d['tracked'],past=d['delta'],direction=reason,
                                    past_changed=d['differences'],next_n=d['next_turns'],
                                    next_changed=n,next_win=(2*n+delta)//4,next_loss=(2*n-delta)//4,
                                    next_delta=d['next_delta']))
    groups={}
    for a in 'VH':
        groups[a]={}
        for reason in ('all','positive','negative','tie','none'):
            xs=[z for z in samples if z['arm']==a and z['installed'] and
                (reason=='all' or z['direction']==reason)]
            groups[a][reason]=dict(installs=len(xs),cases=len({x['case'] for x in xs}),
                           activated=sum(bool(x['next_changed']) for x in xs),
                           wins=sum(z['next_win'] for z in xs),losses=sum(z['next_loss'] for z in xs),
                           future_positive=sum((z['next_delta'] or 0)>0 for z in xs),
                           future_negative=sum((z['next_delta'] or 0)<0 for z in xs),
                           future_same=sum((z['next_delta'] or 0)==0 for z in xs))
    save(out,'rhs_installs.csv',samples)
    comparative={}
    for a in ('H','V'):
        obs=[x for x in choices if x['arm']==a]
        comparative[a]=dict(actual=contrast(obs,'won','even'),conditional=contrast(obs,'expected','even'))
    return dict(on_policy_deviations=by_game,
                selected_action_win_expectation={k:dict(n=len(z),win=avg(z)) for k,z in forecast.items()},
                grouped_by_seed=comparative,review_status=audited,install_followup=groups)


def candidate(obj,state):
    """Only a literal legal manual action with a single extra p and otherwise ordinary keep."""
    if type(obj) is not dict or 'p' not in obj or set(obj)-{'p','move','edit','note','auto'}:return
    if obj.get('edit','keep')!='keep' or type(obj.get('auto')) is not bool:return
    if type(obj.get('note','')) is not str or len(obj.get('note',''))>320:return
    if obj.get('move') not in state['legal_moves']:return
    m=faces.native_move(obj['move'])
    label=m['action_type']
    if label.startswith('REVEAL_'):
        tag=label[7:].lower()
        return tag+':'+str(m[tag])
    return label.lower()+':'+str(m['card_index'])


def rejected_sensitivity(game,c,r,req):
    """At a final action there is no future model decision to simulate.
    Check the very first reply, never select by outcome or stitch across trajectories.
    This is a local scoring countercheck, not the performance of a changed agent."""
    z=[]
    key=r['scenario']
    for p in r['score']['paths']:
        side=p['side']
        rec=r['audit']['continuations'][side]
        attempts=rec.get('attempts',[])
        if not attempts or 'unexpected fields' not in str(attempts[0].get('issue','')):continue
        body,answer=req[key,rec['turn'],0]
        u=json.loads(body['messages'][1]['content'])
        try:raw=json.loads(answer)
        except ValueError:continue
        act=candidate(raw,u['state'])
        if not act:continue
        clone=deepcopy(r['raw'])
        clone['branches'][side]['events']=[dict(kind='action',value=act)]
        scored=scoring.score(game,c,clone)
        alt=next(b for b in scored['paths'] if b['side']==side)
        require(alt['saved'] is not None,'legal terminal suggestion unavailable')
        z.append(dict(case=c.key,budget=c.budget,path=p['path'],early=p['early'],chosen=p['saved'],
                      suggestion=alt['saved'],different=act!=p['action'],program=rec.get('program')))
    return z


def gap_checks(root,out,cache,partial=False):
    bank=design.cases(16)
    fixed=[]
    failures=[]
    choices=[]
    rows={}
    with hle.HLE(cache) as game:
        for k,c in bank.items():
            file=root/'gap_base'/(k+'.json')
            if partial and not file.exists():continue
            r=json.loads(file.read_bytes())
            require(scoring.score(game,c,r['raw'])==r['score'],'fixed score drift')
            q=r['score']
            acts=r['audit']['common']+list(r['audit']['continuations'].values())
            require(all(a['program'] and a['move']==a['base']['move'] and not a['changed'] for a in acts),
                    'unexpected change')
            fixed.append(dict(case=k,budget=c.budget,wait_limit=c.wait,both=q['both'],elapsed=q['elapsed'],
                              saved=sum(p['saved'] for p in q['paths']),ends=len(q['paths']),
                              end_play=sum(p['action'].startswith('play:') for p in q['paths']),
                              points=sum(p['points'] for p in q['paths'])))
        for lane in 'ABX':
            records,req=read_rows(root,lane)
            for key,r in sorted(records.items()):
                c=bank[r['case']]
                require(scoring.score(game,c,r['raw'])==r['score'],'rescoring drift')
                if r['arm']!='H':continue
                failures.extend(rejected_sensitivity(game,c,r,req))
                item=dict(case=c.key,budget=c.budget,unit=c.block,elapsed=r['score']['elapsed'],
                          both=r['score']['both'],problem=r['score']['problem'],wrote_note=bool(r['audit']['enrollment_note']))
                ctr=Counter()
                for p in r['score']['paths']:
                    x=r['audit']['continuations'][p['side']]
                    if x.get('error'):
                        ctr['failed']+=1
                        continue
                    route=('auto' if x['program'] and x.get('review') is None else 'run' if x['program'] else 'manual')
                    ctr[route]+=1
                    ctr[route+'_saved']+=int(p['saved'])
                    ctr['total']+=1
                    ctr['already_protected']+=int(p['early'])
                    ctr['saved']+=int(p['saved'])
                    if x['move']==x['base']['move']:ctr['base_move']+=1
                    if x['program'] and x['move']==x['base']['move']:ctr['program_base']+=1
                    if x['program'] and x['move']['action_type']=='PLAY':ctr['program_play']+=1
                    if not p['early']:
                        ctr[route+'_late']+=1
                        ctr[route+'_late_saved']+=int(p['saved'])
                choices.append(dict(**item,**ctr))
        if not partial:require(len(fixed)==len(choices)==128,'incomplete offline audit')
    for budget in ('tight','open'):
        f=[x for x in fixed if x['budget']==budget]
        h=[x for x in choices if x['budget']==budget]
        a=[x for x in failures if x['budget']==budget]
        def totals(xs):return {k:sum(row.get(k) or 0 for row in xs)
                                  for k in sorted(set().union(*(row.keys() for row in xs))) if k not in
                                   ('case','unit','budget','elapsed','problem','wait_limit')}
        rows[budget]=dict(base_starts=len(f),base=totals(f),workspace_starts=len(h),workspace=totals(h),
                          rejected_last_action=dict(n=len(a),old_unobserved=sum(x['chosen'] is None for x in a),
                          saved_suggestion=sum(x['suggestion'] for x in a),
                          missed_saved=sum(x['chosen'] is False and x['suggestion'] for x in a),
                          saved_missed=sum(x['chosen'] is True and not x['suggestion'] for x in a)))
    save(out,'gap_program.csv',fixed)
    save(out,'gap_executor.csv',choices)
    save(out,'gap_last_rejection.csv',failures)
    return rows


if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('root',type=Path)
    p.add_argument('output',type=Path)
    p.add_argument('cache',type=Path)
    p.add_argument('--partial',action='store_true')
    args=p.parse_args()
    data=dict(native=compare_native(args.root,args.output),gap=gap_checks(args.root,args.output,args.cache,args.partial))
    save(args.output,'secondary.json',data)
    print('Verified local rescores and terminal decisions')
