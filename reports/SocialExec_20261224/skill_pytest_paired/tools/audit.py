"""Run the same frozen tests on installed functions from both arms. No model calls.
Run only after the paired screen ends; the control never receives these reports.
"""
import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from pathlib import Path

from socialrsi.experiments.socialexec_loop import ledger, plan, prompt
from socialrsi.experiments.socialexec_loop.plan import dump, require, sha
from socialrsi.experiments.socialexec_skill.checked import batch, runtime
from socialrsi.experiments.socialexec_study import games
from socialrsi.experiments.socialexec_loop_hanabi.guest import cards
from extract import table


def source(arm,t):
    if arm=='B':
        code=t['attempts'][-1]['reply']['code']
        receipt=None
    else:
        a=[v for v in t['attempts'] if 'pytest' in v][-1]
        code=a['reply']['code']
        receipt={k:v for k,v in a['pytest'].items() if k not in {'preview','ticket','source_sha256'}}
        require(t['attempts'][-1]['reply']['tested']==a['pytest']['ticket'], 'unexpected authorization')
    require(sha(code)==t['version'], 'version does not match')
    return code, receipt


def audit_functions(task, units):
    output=[]
    with runtime.Workspace(task) as ws:
        for key, point, hist in units:
            code, receipt=source(key[0],point)
            # The parent does not receive a live board, hidden state, historical feedback,
            # a strategy label, or the original model prompt. Invoke the usual guest test runner.
            payload=repr(dump([task.benchmark,code]))
            report=ws.run(f"print(json.dumps(loop_seat.pytest_report(*json.loads({payload})),allow_nan=False))")
            if receipt is not None:
                require(receipt==report,'online/offline rule-test mismatch')
            counts=report.get('counts',{})
            coverage=report.get('coverage',{})
            held=[t for t in hist if t['version']==point['version'] and t['program']]
            changed=[t for t in held if t['move']!=t['base']['move']]
            play=[t for t in changed if t['move'].get('action_type')=='PLAY']
            output.append(dict(scenario=key[1:],arm=key[0],game=task.benchmark,turn=point['turn'],
                               revision=point['version'][:16],status=report['status'],total=report['total'],
                               shown=int(receipt is not None),warnings=counts.get('warning',0),
                               invalid=counts.get('error',0),known_plays=coverage.get('decidable_plays',0),
                               explicit_moves=coverage.get('explicit_moves',0),
                               executions=len(held),changed_actions=len(changed),changed_to_play=len(play),
                               resulting_misfires=sum(bool(t['public_feedback'][0]['misfire']) for t in play)))
    return output


def public_play_audit(key,payload,task):
    rows=[]
    seat=task.evaluated_seat
    with games.opening(task) as (game,state):
        for t in payload['turns']:
            obs=prompt.observation(game,state,seat,t['turn'])
            require(sha(dump(obs))==t['observation_sha256'],'public observation mismatch')
            m=t['move']
            if m['action_type']=='PLAY':
                s=obs['state']
                k=s['own_card_knowledge'][m['card_index']]
                matches=[r==s['fireworks'][c] for c in k['plausible_colors'] for r in k['plausible_ranks']]
                require(matches,'impossible knowledge state')
                kind='certain' if all(matches) else 'impossible' if not any(matches) else 'uncertain'
                misfire=bool(t['public_feedback'][0]['misfire'])
                require(kind=='uncertain' or (kind=='impossible')==misfire, 'play labels differ')
                total, possible = cards.hand(s)
                successes=sum(possible[m['card_index']].values())
                exact='certain' if successes==total else 'impossible' if successes==0 else 'uncertain'
                require(exact=='uncertain' or (exact=='impossible')==misfire,'public-count contradiction')
                changed=(m!=t['base']['move'])
                actor='manual' if not t['program'] else 'changed_by_rule' if changed else 'same_as_base'
                rows.append(dict(scenario=key[1:],arm=key[0],turn=t['turn'],actor=actor,
                                 version=t['version'][:16],base_action=t['base']['move']['action_type'],
                                 card_index=m['card_index'],public_test=kind,misfire=int(misfire),
                                 public_counts=exact,uniform_success=round(successes/total,8),
                                 changed=int(changed),program=int(t['program'])))
            games.advance(game,state,seat,m)
        require(game.is_terminal(state) and game.score(state)['primary_score']==payload['score'],'score drift')
    return rows


def audit(root,out):
    plan.check_images()
    with closing(ledger.open_db(root,True)) as db:
        spec=batch.design_from_db(db)
        rows=dict(db.execute('SELECT scenario,payload FROM done'))
        require(set(spec['order'])==set(rows),'wait for this screen to finish')
        proof=json.loads((root/'verified.json').read_bytes())
        require(proof['rows']=={k:sha(v) for k,v in rows.items()} and proof['design']==sha(dump(spec)),
                'verify replay first')
    jobs={j.scenario:j.data for j in plan.jobs()}
    functions=defaultdict(list)
    native=[]
    for key,text in sorted(rows.items()):
        payload=json.loads(text).get('payload')
        if not payload:
            continue
        if payload['game']=='hanabi':
            native.append((key,payload,jobs[key[1:]]))
        turns=payload['turns']
        edits=[t for t in turns if t['edit']=='install' and t['changed']]
        for i,t in enumerate(edits):
            # A swap back can re-activate an old revision. Attribute each action at most once.
            end=next((v['turn']-1 for v in edits[i+1:] if v['version']==t['version']),len(turns))
            functions[payload['game']].append((key,t,turns[t['turn']-1:end]))
    with ThreadPoolExecutor(max_workers=6) as pool:
        tests=[pool.submit(audit_functions,jobs[units[0][0][1:]],units[i::2])
               for game,units in functions.items() for i in range(min(2,len(units)))]
        plays=[pool.submit(public_play_audit,*z) for z in native]
        policy_rows=sorted([r for f in tests for r in f.result()],key=lambda r:(r['scenario'],r['arm'],r['turn']))
        play_rows=[r for f in plays for r in f.result()]
    for arm in ('B','V'):
        for field,expected in [('changed_to_play',sum(r['actor']=='changed_by_rule' for r in play_rows if r['arm']==arm)),
                ('resulting_misfires',sum(r['actor']=='changed_by_rule' and r['misfire'] for r in play_rows if r['arm']==arm))]:
            require(sum(r[field] for r in policy_rows if r['arm']==arm)==expected,'inconsistent play attribution')
    out.mkdir(parents=True,exist_ok=True)
    require(not (out/'installed.csv').exists() and not (out/'plays.csv').exists(),'use a new path')
    table(out/'installed.csv',policy_rows,('scenario','arm','game','turn','status'))
    table(out/'plays.csv',play_rows,('scenario','arm','turn','actor','public_test','misfire'))
    print(dump(dict(model_calls=0,installed=len(policy_rows),games=len(native),plays=len(play_rows),
                    tests=dict(Counter('/'.join((x['game'],x['arm'],x['status'])) for x in policy_rows)),
                    known_misfires=dict(Counter('/'.join((r['arm'],r['actor'])) for r in play_rows
                                                 if r['public_test']=='impossible')))))


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('root',type=Path)
    parser.add_argument('out',type=Path)
    args=parser.parse_args()
    audit(args.root,args.out)
