"""Offline only. Run both new displays on verified, unchanged choices; no provider calls."""
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
import csv
import json
from pathlib import Path
from collections import Counter
import argparse
from unittest.mock import patch

from socialrsi.experiments.socialexec_loop import archive, gateway, ledger, plan
from socialrsi.experiments.socialexec_loop.plan import dump, require, sha
from socialrsi.experiments.socialexec_skill.checked import batch as old_batch
from socialrsi.experiments.socialexec_skill.history import batch, report, runtime

jobs={j.scenario:(a,j) for a,j in batch.panel(12)}
def source(root):
    with closing(ledger.open_db(root,True)) as db:
        meta=json.loads(db.execute("select v from pin where k='design'").fetchone()[0])
        records=dict(db.execute("select scenario,payload from done"))
        legacy=meta['protocol']=='workspace_pytest_screen_01'
        if legacy:
            archive.verify(root, meta, meta["protocol"], records)
        else:
            old_batch.design_from_db(db)
            verified=json.loads((root/'verified.json').read_bytes())
            assert verified['design']==sha(dump(meta))
            assert verified['rows']=={k:sha(v) for k,v in records.items()}
        return [('01' if legacy else '02', root, k, json.loads(v)) for k,v in sorted(records.items()) if k.startswith('V')]

def strip(t):
    t=dict(t)
    t.pop('offline_q',None)
    if t.get('review'):
        t['review']={k:v for k,v in t['review'].items() if k!='followup'}
    t['settled']={k:v for k,v in t['settled'].items() if k!='followup'}
    t['attempts']=[strip_attempt(a) for a in t['attempts']]
    return t

def strip_attempt(a):
    return {k:v for k,v in a.items() if k not in ('replay','saw_replay','prompt_sha256')}

def exercise(args):
    version, root, key, old = args
    arms,job=jobs[key[1:]]
    paths=[]
    checks, widths, visible, follow=[],[],[],[]
    with archive.replay_indices(version=='01'), closing(ledger.open_db(root,True)) as db:
        wire={(t,i):(body,sig) for t,i,body,sig in db.execute(
            "SELECT turn,trial,body,sig FROM req WHERE scenario=? AND state='ok'",(key,))}
        cache=ledger.offline(db)
        def request(owner,t,i,msgs):
            prior,sig=wire[t,i]
            assert sha(prior)==sig
            original=json.loads(prior)['messages']
            before,after=[json.loads(x[1]['content']) for x in (original,msgs)]
            view=after.pop('replay',None)
            live=after.pop('followup',None)
            assert before==after,(version,key,t,i,'changed user input')
            assert msgs[0]['content'].startswith(original[0]['content']),(version,key,t,i,'changed rules')
            if not view and not live and not before.get('pytest',{}).get('ticket'):
                assert msgs==original,(version,key,t,i,'unexpected prompt')
            elif view or live:
                assert msgs[0]['content'].startswith(original[0]['content']+'\n\n'+runtime.GUIDE)
            if before.get('pytest',{}).get('ticket'):
                assert '"edit":"shadow"' in msgs[0]['content']
            if view is not None:
                assert owner[0]=='H' and t>1 and 'pytest' in before and 'ticket' in before['pytest']
                assert view['all']['turns']==t-1
                visible.append((t,i))
            if live:
                assert 0<live['all']['turns']<t
                follow.append((t,i))
            checks.append((t,i))
            widths.append(len(gateway.wire(msgs,i).encode()))
            return cache(key,t,i,original)
        for a in arms:
            row=batch.exercise(a,arms[0],job,request)
            assert len(row['wire'])==len(old['wire'])==len(wire)
            assert row.get('failed')==old.get('failed')
            if 'failed' in row:
                assert row['failed_turn']==old['failed_turn']
                assert [strip_attempt(z) for z in row['failed_attempts']]==[strip_attempt(z) for z in old['failed_attempts']]
            else:
                orig,current=old['payload'],row['payload']
                for k in ('game','seat','pair','score','opening','termination','auxiliary'):
                    assert orig[k]==current[k],(version,key,k)
                for p,q in zip(orig['turns'],current['turns'],strict=True):
                    assert strip(p)==strip(q),(version,key,p['turn'],'different trajectory')
            paths.append(row)
        batch.check_pair(*paths)
    active=next(row for row in paths if row['arm']=='H')
    drafts=[dict(protocol=version,**r) for r in report.tests(active)]
    summary=dict(protocol=version,case=key[1:],game=active['game'],paths=len(paths),status=active.get('failed','ok'),
                 steps=len(active.get('payload',{}).get('turns',[])),original_requests=len(wire),verified_inputs=len(checks),
                 replay_shown=len(visible),followup_shown_per_arm=len(follow)//2,tests=len(drafts),
                 installed=sum(d['installed'] for d in drafts),max_bytes=max(widths),fork=active['fork'][0] if active['fork'] else None)
    return summary,drafts

def reproduce(dest,roots):
    plan.check_images()
    todo=[]
    for folder in roots.values():
        todo.extend(source(folder))
    assert len(todo)==72
    outcomes=[]
    with patch.object(ledger,'Meter',side_effect=AssertionError('offline only')),ThreadPoolExecutor(max_workers=4) as pool:
        for r in pool.map(exercise,todo):
            outcomes.append(r)
            if len(outcomes)%6==0: print('Verified',len(outcomes),'original paths, two displays per path',flush=True)
    rows,details=zip(*outcomes)
    drafts=[r for group in details for r in group]
    assert len(drafts)==20 and sum(d['installed'] for d in drafts)==19
    for name,items in [('paths',rows),('drafts',drafts)]:
        with (dest/(name+'.csv')).open('w',encoding='utf-8-sig',newline='') as f:
            w=csv.DictWriter(f,fieldnames=list(items[0]))
            w.writeheader();w.writerows(items)
    totals=dict(original_paths=len(rows),successful=sum(r['status']=='ok' for r in rows),local_replays=sum(r['paths'] for r in rows),
                steps=sum(r['steps'] for r in rows),verified_inputs=sum(r['verified_inputs'] for r in rows),
                replay_shown=sum(r['replay_shown'] for r in rows),followup_per_arm=sum(r['followup_shown_per_arm'] for r in rows),
                max_bytes=max(r['max_bytes'] for r in rows),tests=len(drafts),installed=sum(d['installed'] for d in drafts),
                calls=0,new_model_choices=0,usd=0)
    print(json.dumps(totals))
    (dest/'totals.json').write_text(json.dumps(totals,indent=2))


def read(offline,p):
    with (offline/p).open(encoding='utf-8-sig') as f:
        return list(csv.DictReader(f))

def verify(offline,roots):
    paths=read(offline,'paths.csv')
    trials=read(offline,'drafts.csv')
    assert len(paths)==72 and len(trials)==20
    historical={'02':{},'01':{}}
    for version,root in roots.items():
        with closing(ledger.open_db(root,True)) as db:
            all_rows=dict(db.execute('SELECT scenario,payload FROM done'))
            proof=json.loads((root/'verified.json').read_bytes())
            meta=json.loads(db.execute("SELECT v FROM pin WHERE k='design'").fetchone()[0])
            if version=='01':
                archive.verify(root,meta,meta['protocol'],all_rows)
            else:
                assert old_batch.design_from_db(db)==meta
            assert proof['rows']=={k:plan.sha(v) for k,v in all_rows.items()} and proof['design']==plan.sha(plan.dump(meta))
            for key,row in all_rows.items():
                if key.startswith('V'):
                    historical[version][key[1:]]=json.loads(row)
    totals=Counter()
    changes=[]
    for item in paths:
        g=historical[item['protocol']][item['case']]
        assert g['game']==item['game']
        assert len(g.get('payload',{}).get('turns',[]))==int(item['steps'])
        assert len(g['wire'])*2==int(item['verified_inputs'])
        assert g.get('failed','ok')==item['status']
        totals['started']+=1
        totals['commits']+=int(item['steps'])
        totals['completed']+=int(item['status']=='ok')
        totals['requests_checked']+=int(item['verified_inputs'])
    for item in trials:
        version,case,t,i=item['protocol'],item['case'],int(item['turn']),int(item['trial'])
        g=historical[version][case]['payload']
        turns=g['turns']
        action=turns[t-1]
        tested=action['attempts'][i]['pytest']
        assert tested['source_sha256'][:16]==item['draft'] and tested['status']==item['status']
        assert int(item['history'])==t-1
        totals['tests']+=1
        assert (t>1)==(item['shown']=='True')
        totals['with_history']+=int(t>1)
        installed=action['changed'] and action['edit']=='install' and action['attempts'][-1]['reply']['tested']==tested['ticket']
        assert installed==(item['installed']=='True')
        if not installed:
            continue
        totals['activated']+=1
        steps=[]
        for turn in turns[t-1:t+7]:
            if (action['version'],action['backup'])!=(turn['version'],turn['backup']):
                break
            steps.append(turn)
        assert len(steps)==int(item['next_turns'])
        if item['game']!='rhs':
            assert not item['delta'] and not item['next_delta']
            continue
        totals['rhs_activated']+=1
        role=g['seat']
        old_payoff=new_payoff=differences=0
        for turn in steps:
            y=turn['public_feedback'][0]['opponent_choice']
            oa,na=turn['previous']['move']['action'],turn['active']['move']['action']
            assert y==turn['settled']['y']
            def payoff(a):
                return 1 if ((a==y)==(role=='seeker')) else -1
            assert payoff(turn['move']['action'])==turn['public_feedback'][0]['my_payoff']
            old_payoff+=payoff(oa)
            new_payoff+=payoff(na)
            differences+=int(oa!=na)
        assert new_payoff-old_payoff==int(item['next_delta']) and differences==int(item['next_differences'])
        assert int(item['differences'])<=t-1 and int(item['forecasts'])<=t-1
        if t==1:
            assert item['delta']=='' and item['old_brier']==item['new_brier']==''
            continue
        totals['rhs_with_history']+=1
        totals['rhs_with_disagreement']+=int(int(item['differences'])>0)
        if int(item['delta'])>0:
            totals['history_wins']+=1
            totals['future_'+('better' if new_payoff>old_payoff else 'same' if new_payoff==old_payoff else 'worse')]+=1
        changes.append(dict(protocol=version,case=case,turn=t,history=t-1,different=int(item['differences']),
                            historical_delta=int(item['delta']),last8_delta=int(item['recent_delta']),future_turns=len(steps),
                            old_next=old_payoff,new_next=new_payoff,future_delta=new_payoff-old_payoff))
    assert len(changes)==11
    with (offline/'rhs_observed.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,fieldnames=list(changes[0]));w.writeheader();w.writerows(changes)
    print(dict(totals))
    (offline/'independent_check.json').write_text(json.dumps(dict(totals),indent=2))

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('checked_01',type=Path)
    parser.add_argument('checked_02',type=Path)
    parser.add_argument('output',type=Path,help='Use a new folder')
    args=parser.parse_args()
    roots={'02':args.checked_02.resolve(),'01':args.checked_01.resolve()}
    proofs={'01':'50edaef3a4e62bd3cb25086c9af80163cb7741c7bcaedb0ab6afab749d97d9f5',
            '02':'b31ce27c0be174422b5dff8cdd77e6d52c2efb6f6543290ea43d127df89872ac'}
    for key,folder in roots.items():
        plan.require(plan.sha((folder/'verified.json').read_bytes())==proofs[key], 'wrong source panel '+key)
    args.output.mkdir(parents=True,exist_ok=False)
    reproduce(args.output,roots)
    verify(args.output,roots)
