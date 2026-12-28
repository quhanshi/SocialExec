"""Cross-check the public information at the relevant decision, without hindsight labels."""
import argparse
from collections import Counter
from contextlib import closing
import csv
import json
from pathlib import Path
from socialrsi.experiments.socialexec_loop import ledger, plan
from socialrsi.experiments.socialexec_loop.plan import require, dump, sha
from socialrsi.experiments.socialexec_loop_hanabi.guest import cards
from extract import table


def details(root, data):
    def read(name):
        with (data/(name+'.csv')).open(encoding='utf-8-sig',newline='') as f:
            return list(csv.DictReader(f))
    valid = {x['scenario'] for x in read('pairs')}
    plays = [x for x in read('plays') if x['scenario'] in valid]
    records = []
    with closing(ledger.open_db(root,True)) as db:
        rows = dict(db.execute("SELECT scenario,payload FROM done"))
        proof = json.loads((root/'verified.json').read_bytes())
        require(proof['rows']=={k:sha(v) for k,v in rows.items()},'unverified results')
        saved = {k:json.loads(y)['payload']['turns'] for k,y in rows.items() if k[1:] in valid}
        for p in plays:
            if p['public_test']!='impossible' and p['actor']!='changed_by_rule':
                continue
            a,s,t = p['arm'],p['scenario'],int(p['turn'])
            k=a+s
            source=saved[k][t-1]
            opposite=saved[('V' if a=='B' else 'B')+s]
            other=opposite[t-1] if t<=len(opposite) else None
            equal=bool(other and other['observation_sha256']==source['observation_sha256'])
            req=db.execute("SELECT body,sig FROM req WHERE scenario=? AND turn=? AND trial=0 AND state='ok'",(k,t)).fetchone()
            require(req and sha(req['body'])==req['sig'],'missing decision prompt')
            message=json.loads(json.loads(req['body'])['messages'][1]['content'])
            state=message['state']
            require(sha(dump(dict(state=state,history=message['history'])))==source['observation_sha256'],
                    'different decision view')
            i=int(p['card_index'])
            known=state['own_card_knowledge'][i]
            colors=known['plausible_colors']
            ranks=known['plausible_ranks']
            heights=state['fireworks']
            gaps=sorted({r-heights[c] for r in ranks for c in colors})
            require((0 not in gaps)==(p['public_test']=='impossible'),'visible rule mismatch')
            total, matches=cards.hand(state)
            n=sum(matches[i].values())
            require(abs(n/total-float(p['uniform_success']))<1e-7,'weight mismatch')
            records.append(dict(arm=a,scenario=s,turn=t,actor=p['actor'],slot=i,
                                colors='/'.join(colors),ranks='/'.join(map(str,ranks)),
                                progress=' '.join(c+str(heights[c]) for c in colors),
                                possible_rank_minus_progress='/'.join(map(str,gaps)),
                                known_one_higher=int(len(colors)==len(ranks)==1 and gaps==[1]),
                                lives_before=state['life_tokens'],base=p['base_action'],
                                rule_result=p['public_test'],misfire=p['misfire'],
                                same_public_observation=int(equal),
                                other_action_if_same=other['move']['action_type'] if equal else '',
                                compatible_successes=n,compatible_total=total))
    table(data/'play_checks.csv',records)
    print(dump(dict(records=len(records),one_higher=dict(Counter(x['arm'] for x in records if x['known_one_higher'])))))


if __name__=='__main__':
    cli=argparse.ArgumentParser()
    cli.add_argument('root',type=Path)
    cli.add_argument('data',type=Path)
    a=cli.parse_args()
    details(a.root,a.data)
