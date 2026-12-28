"""Read-only extraction. Never copy the prompt, reply, note, code, account or a hidden label."""
from collections import Counter,defaultdict
from contextlib import closing
from decimal import Decimal
import argparse
import csv
import hashlib
import json
from pathlib import Path
import sqlite3
import sys

from socialrsi.experiments.socialexec_loop import ledger, gateway, plan, prompt
from socialrsi.experiments.socialexec_loop.plan import require, sha, dump
from socialrsi.experiments.socialexec_skill import protocol
from socialrsi.experiments.socialexec_skill.offline_check import verify_manifest


def cost(payments):
    return float(sum((gateway.estimated_drop(p['usd'],p['model']) for p in payments if p['state']=='ok'),Decimal(0)))


def event_key(game,m):
    if not m: return ''
    if game=='hanabi':
        return m['action_type']+':'+str(m.get('card_index',m.get('color',m.get('rank'))))
    if game=='rhs':
        return str(m['action'])
    return m['action']+(':'+','.join(map(str,m['offer'])) if 'offer' in m else '')


def clean_steps(k,g):
    """The primary game supplies exactly one public own outcome per committed turn."""
    game=g['game']
    rows=[]
    versions={'base':0}
    for i,t in enumerate(g['turns'],1):
        old=t['base']
        active=t['active']
        ctrl=t['review'] is not None
        move=t['move']
        s=t['settled']
        program=t['program']
        actual=t['public_feedback'][0]
        require(i==t['turn']==s['turn'] and bool(t['attempts'])==ctrl,'review count')
        require(not program or active['move']==move, 'overridden automatic action')
        if game=='hanabi':
            require(move==actual['move'] and actual['player']==g['seat'],'misaligned play')
        elif game=='rhs':
            require(move['action']==actual['my_choice'],'misaligned RHS')
        else:
            require(actual['player']==g['seat'],'misaligned negotiation')
        revision=t['version']!='base'
        has_rule=revision and active['status']=='rule'
        same_p=active.get('p')==old.get('p')
        move_change=old['move']!=move
        p_change=bool(has_rule and not same_p)
        installed=t['changed'] and t['edit']=='install'
        if installed:
            versions.setdefault(t['version'],len(versions))
        require(t['version'] in versions,'unaccounted version')
        manual_change=not program and move!=active.get('move')
        han=game=='hanabi'
        play=han and move['action_type']=='PLAY'
        misfire=play and bool(actual['misfire'])
        converted=play and manual_change and (active.get('move') or {}).get('action_type') in ('DISCARD','REVEAL_COLOR','REVEAL_RANK')
        oldrule=t['previous']
        audit=(t.get('review') or {}).get('audit',{})
        handoff=bool(set(t['reasons'])-{'start','manual'})
        rows.append(dict(scenario=g['scenario'],arm=k[0],game=game,turn=i,observed= t['observation_sha256'][:16],
            move=event_key(game,move),base=event_key(game,old['move']),active=event_key(game,active.get('move')),
            control=int(ctrl),requests=len(t['attempts']),program=int(program),auto_next=int(t['auto']),
            install=int(installed),swap=int(t['edit']=='back' and t['changed']),reset=int(t['edit']=='reset' and t['changed']),
            version=versions[t['version']],status=active['status'],review_reason='+'.join(t['reasons']),
            handoff=int(handoff),miss_handoff=int('two_misses' in t['reasons']),periodic=int('eight_auto' in t['reasons']),
            manual_change=int(manual_change),manual_diff_base=int(not program and move_change),
            revised_exec=int(revision and program),rule_branch=int(has_rule and program),
            fallback=int(revision and program and active['status']=='delegate'),
            change_move=int(revision and program and move_change),change_p=int(p_change and program),
            effect=int(revision and program and (move_change or p_change)),
            reuse=int(not ctrl and revision and program and (move_change or p_change)),
            reuse_move=int(not ctrl and revision and program and move_change),
            paired_forecast=int(s['paired']),paired_review=int(bool(audit.get('active') and audit.get('previous'))),
            event_y=s['y'],forecast=s['active'],prior_forecast=s['previous'],base_forecast=old['p'],
            play=int(play),misfire=int(misfire),manual_play=int(play and manual_change),
            manual_miss=int(manual_change and misfire),convert=int(converted),convert_miss=int(converted and misfire),
            auto_play=int(program and play),auto_miss=int(program and misfire)))
    return rows


def submissions(reqs):
    output=[]
    for x in reqs:
        if x['state']!='ok':continue
        try: a=json.loads(x['answer'])
        except (ValueError,TypeError,RecursionError): a=None
        if isinstance(a,dict) and (a.get('edit')=='install' or a.get('code') or
                                  (isinstance(a.get('edit'),dict) and 'install' in a['edit'])):
            output.append((x['turn'],x['trial']))
    return output


def as_episode(key,j,g,reqs,rows):
    submitted=submissions(reqs)
    edits=[t for t in g['turns'] if t['changed'] and t['edit']=='install']
    require(all((t['turn'],len(t['attempts'])-1) in submitted for t in edits),'unknown submission')
    out=dict(scenario=g['scenario'],arm=key[0],game=g['game'],unit=j.spec['base_unit'],seat=g['seat'],
             partner=j.spec['partner'],score=g['score'],termination=g['termination'],turns=len(rows),
             billed=sum(x['state']=='ok' for x in reqs),usd=cost(reqs),
             tokens_in=sum(x['ni'] or 0 for x in reqs),tokens_out=sum(x['no'] or 0 for x in reqs),
             submitted=len(submitted),write_turns=len({t for t,i in submitted}),
             first_valid=sum(len(t['attempts'])==1 for t in edits),
             deal=int(g['auxiliary'].get('deal_reached',0)),life_loss=int(g['auxiliary'].get('life_exhausted',0)))
    flags='control requests program install swap reset handoff miss_handoff periodic manual_change manual_diff_base revised_exec rule_branch fallback change_move change_p effect reuse reuse_move paired_forecast paired_review play misfire manual_play manual_miss convert convert_miss auto_play auto_miss'.split()
    out.update({f:sum(r[f] for r in rows) for f in flags})
    require(out['requests']==out['billed'] and out['install']==len(edits),'request mismatch')
    require(out['rule_branch']+out['fallback']==out['revised_exec'],'rule mismatch')
    return out


def extract(root,out):
    with closing(ledger.open_db(root,True)) as db:
        sealed=json.loads((root/'CLOSED').read_bytes())
        receipt=json.loads((root/'verified.json').read_bytes())
        m=json.loads(db.execute("SELECT v FROM pin WHERE k='design'").fetchone()[0])
        verify_manifest(m,protocol.design())
        done={k:json.loads(v) for k,v in db.execute('select scenario,payload from done')}
        require(receipt['rows']=={k:sha(dump(v)) for k,v in done.items()},'replay mismatch')
        bills=defaultdict(list)
        for row in db.execute('select * from req order by id'):
            bills[row['scenario']].append(dict(row))
        check=ledger.status(db)
        for key in ['estimated','states','drop','usd','peak_guard','peak']:
            require(check[key]==sealed[key],'mismatch '+key)
    actions=[]
    episodes=[]
    statuses=[]
    invoices=[]
    failures=[]
    overrides=[]
    for phase in ['game']:
        for arm,j in protocol.items(phase):
            key=arm+j.scenario
            data=done.get(key)
            rows=bills.get(key,[])
            ok=[r for r in rows if r['state']=='ok']
            for r in rows:
                wire=json.loads(r['body'])['messages']
                game=j.data.benchmark
                default=[dict(role='system',content=prompt.RULES[game]+'\n'+prompt.INSTRUCTION),wire[1]]
                require(protocol.augment(default,arm,game)==wire,'observed prompt mismatch')
                require(r['sig']==sha(r['body']) and r['body']==gateway.wire(wire,r['trial']),'wire drift')
                invoices.append(dict(seq=r['id'],scenario=j.scenario,game=game,arm=arm,turn=r['turn'],trial=r['trial'],
                    http=r['http'],state=r['state'],route=r['model'],finish=r['finish'],ni=r['ni'],no=r['no'],
                    usd=cost([r]),duration_s=round(r['ended']-r['started'],3)))
            state='partial' if rows else 'not_started'
            if data:
                require(data['opening']==j.data.opening_sha256 and data['pair']==j.data.pair_key,'pair drift')
                require([r['sig'] for r in ok]==[v['wire_sha256'] for v in data['wire']],'billing alignment')
                state=data.get('failed','complete')
                if data.get('failed'):
                    final_turn=data['wire'][-1]['turn']
                    for x in ok:
                        if x['turn']!=final_turn:
                            continue
                        try:
                            raw=json.loads(x['answer'])
                        except (ValueError, RecursionError, TypeError):
                            raw=None
                        tags=[]
                        if x['finish']=='length':
                            tags.append('length')
                        if type(raw)!=dict:
                            tags.append('no_json_object')
                        else:
                            tags.extend('extra_'+k if k in ('p','review','type','reason','analysis','confidence') else 'extra_other'
                                        for k in sorted(set(raw)-{'move','auto','edit','code','note'}))
                            if isinstance(raw.get('edit'),dict):
                                tags.append('nested_edit')
                            if not {'move','auto'}<=set(raw):
                                tags.append('missing')
                        failures.append(dict(scenario=j.scenario,arm=arm,game=j.data.benchmark,turn=final_turn,
                            trial=x['trial'],finish=x['finish'],issue='+'.join(tags) or 'validation_rejected'))
                if 'payload' in data:
                    clean=clean_steps(key,data['payload'])
                    actions.extend(clean)
                    # Offline audit only. Never execute the submitted source or read the acting hand.
                    for step in clean:
                        if not (step['game']=='hanabi' and step['play'] and step['change_move']):
                            continue
                        detail=dict(scenario=j.scenario,arm=arm,turn=step['turn'],slot=int(step['move'].split(':')[1]),
                                initial=step['base'],misfire=step['misfire'],observed=step['control'],
                                colors='',ranks='',progress='',playable='',types='',next_edit='')
                        turn=step['turn']
                        detail['next_edit']=next((x['turn'] for x in data['payload']['turns'][turn:] if x['changed']),'')
                        if step['control']:
                            rr=[x for x in ok if x['turn']==turn][-1]
                            board=json.loads(json.loads(rr['body'])['messages'][1]['content'])['state']
                            know=board['own_card_knowledge'][detail['slot']]
                            colors=know['plausible_colors']
                            ranks=know['plausible_ranks']
                            fire=board['fireworks']
                            hits=sum(r==fire[c] for r in ranks for c in colors)
                            total=len(colors)*len(ranks)
                            require(total>0 and (hits>0 or step['misfire']) and (hits!=total or not step['misfire']),
                                    'visible card consistency')
                            detail.update(colors=' '.join(colors),ranks=' '.join(map(str,ranks)),
                                          progress=' '.join(str(fire[c]) for c in colors),playable=hits,types=total)
                        overrides.append(detail)
                    episodes.append(as_episode(key,j,data['payload'],rows,clean))
            statuses.append(dict(scenario=j.scenario,game=j.data.benchmark,arm=arm,state=state,paid=len(ok),
                usd=cost(rows),opening=j.data.opening_sha256[:16],first_input=(data['wire'][0]['visible_sha256'][:16]
                if data and data['wire'] else '')))
    out.mkdir(parents=True,exist_ok=True)
    for name,data in [('actions',actions),('games',episodes),
                      ('coverage',statuses),('failures',failures),('play_overrides',overrides),('billing',sorted(invoices,key=lambda r:r['seq']))]:
        with (out/(name+'.csv')).open('w',newline='',encoding='utf-8-sig') as fo:
            if data:
                w=csv.DictWriter(fo,fieldnames=list(data[0]))
                w.writeheader()
                w.writerows(data)
    meta={'protocol':m['protocol'],'model':m['model'],'guide':m['guide'],'code':m['code'],'plan_sha256':sha(dump(m)),
          'receipt':{k:sealed[k] for k in ('peak','peak_guard','states','usd','estimated','drop','duration')},
          'verified_games':len(receipt['rows']),'verified_pairs':receipt['twins'],'cap':m['max_usd']}
    (out/'receipt.json').write_text(json.dumps(meta,indent=2,sort_keys=True),encoding='utf8')
    print('verified and exported',len(episodes),'games',len(actions),'turns',len(invoices),'receipts')


if __name__=='__main__':
    p=argparse.ArgumentParser(description='Extract redacted data from a sealed private experiment')
    p.add_argument('root',type=Path)
    p.add_argument('out',type=Path)
    args=p.parse_args()
    extract(args.root,args.out)
