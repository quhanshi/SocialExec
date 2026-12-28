"""Offline verification and redacted tables for one completed paired screen. No provider traffic."""
import argparse
from collections import Counter, defaultdict
from contextlib import closing
import csv
from decimal import Decimal
import importlib.util
import json
from pathlib import Path
from statistics import mean, median

from socialrsi.experiments.socialexec_loop import gateway, ledger, plan, prompt
from socialrsi.experiments.socialexec_loop.plan import dump, require, sha
from socialrsi.experiments.socialexec_skill import protocol
from socialrsi.experiments.socialexec_skill.checked import runtime, batch

# Keep attribution identical to the preceding Skill report (manual, fallback, actual override).
def shared_steps():
    src = Path('reports/SocialExec_20261224/skill_paired/tools/extract.py')
    require(sha(src.read_bytes()) == 'dddb728a0f1e047f24b6a1ed865bf07a8b249745aa809047f74a3992ea648579', 'historical extractor changed')
    spec = importlib.util.spec_from_file_location('paired_attribution', src)
    lib = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(lib)
    return lib.clean_steps


def table(dst, rows, default=()):
    keys = list(dict.fromkeys(k for row in rows for k in row)) or list(default)
    with dst.open('w', encoding='utf-8-sig', newline='') as file:
        w = csv.DictWriter(file, fieldnames=keys, lineterminator='\n')
        w.writeheader()
        w.writerows(rows)


def cost(reqs):
    return sum((gateway.estimated_drop(r['usd'],r['model']) for r in reqs if r['state']=='ok'), Decimal(0))


def fields(g, arm, req):
    """Verify old and new protocol envelopes, but export no prompt or reply text."""
    msgs = json.loads(req['body'])['messages']
    require(req['sig'] == sha(req['body']) and gateway.wire(msgs,req['trial']) == req['body'], 'wire drift')
    original = dict(role='system', content=prompt.RULES[g]+'\n'+prompt.INSTRUCTION)
    if arm == 'B':
        require(msgs == protocol.augment([original,msgs[1]],'B',g), 'control changed')
        return json.loads(msgs[1]['content']), None
    require(msgs[0] == dict(role='system',content=prompt.RULES[g]+'\n'+runtime.INSTRUCTION), 'variant changed')
    x = json.loads(msgs[1]['content'])
    require(x.pop('replies_left') == 3-req['trial'], 'wrong reply budget')
    report = x.pop('pytest', None)
    if report is not None:
        require(req['trial'] > 0, 'stale report on first request')
        runtime.check_report(g, report, x.pop('draft_code'))
    protocol.checked([original,dict(role='user',content=dump(x))],g)
    return x,report


def tests_for(key, game, t, reports):
    rows = []
    for trial, attempt in enumerate(t['attempts']):
        if 'pytest' not in attempt:
            continue
        r = attempt['pytest']
        require(reports[(t['turn'],trial+1)] == r, 'test not returned to model')
        require(sha(attempt['reply']['code']) == r['source_sha256'], 'wrong tested function')
        counts, coverage = r.get('counts',{}), r.get('coverage',{})
        rows.append(dict(scenario=key[1:],arm=key[0],game=game,turn=t['turn'],trial=trial+1,
                         status=r['status'],total=r['total'],runtime_or_illegal=counts.get('error',0),
                         warning_cases=counts.get('warning',0),certain_play=counts.get('certain_play',0),
                         moves=coverage.get('explicit_moves',0),forecasts=coverage.get('forecast_only',0),
                         known_plays=coverage.get('decidable_plays',0),
                         skipped=counts.get('defer',0)+counts.get('review',0),
                         submitted_as=attempt['reply'].get('edit'),source=r['source_sha256'][:16],
                         preview=(r.get('preview') or {}).get('status',''),authorized=0,accepted_warning=0,
                         immediate_run=0,auto_next=0,retested=int(bool(rows)),resolved=0))
    if key[0]=='V' and t.get('edit') == 'install':
        actual = t['attempts'][-1]['reply']
        last = [a['pytest'] for a in t['attempts'] if 'pytest' in a][-1]
        require(rows and last['ticket'] == actual['tested'] and last['source_sha256'] == t['version'],
                'installed without exact receipt')
        warned = last['status']=='warning'
        require(not warned or actual.get('accept_warning') is True, 'warning silently committed')
        rows[-1].update(authorized=1,accepted_warning=int(warned),immediate_run=int(t['program']),
                        auto_next=int(t['auto']),resolved=int(last['status']=='pass' and
                        any(z['status'] in ('failed','invalid','warning') for z in rows[:-1])))
    return rows


def comparison(entries):
    pairs=[]
    for k,b in entries.items():
        if k[0]!='B' or not (v:=entries.get('V'+k[1:])):
            continue
        require(b['unit']==v['unit'] and b['game']==v['game'] and b['seat']==v['seat'], 'bad match')
        if not (b['complete'] and v['complete']):
            continue
        pair = dict(scenario=k[1:], game=b['game'], unit=b['unit'], seat=b['seat'],
                    B=b['score'], V=v['score'], delta=v['score']-b['score'])
        for field in ('requests','usd','tokens_in','tokens_out','install','change_move','misfire'):
            for row in (b,v):
                pair[row['arm']+'_'+field] = row[field]
        pairs.append(pair)
    return pairs


def stats(pairs):
    out = {}
    for g in ('ct','hanabi','rhs'):
        sub = [row for row in pairs if row['game']==g]
        if not sub:
            continue
        units = sorted({r['unit'] for r in sub})
        diffs = [r['delta'] for r in sub]
        leave = [mean(r['delta'] for r in sub if r['unit']!=u) for u in units] if len(units)>1 else []
        out[g] = dict(n=len(sub), units=len(units), B=mean(r['B'] for r in sub), V=mean(r['V'] for r in sub),
                      diff=mean(diffs), median=median(diffs), up=sum(d>0 for d in diffs),
                      same=diffs.count(0), down=sum(d<0 for d in diffs),
                      equal_units=mean(mean(r['delta'] for r in sub if r['unit']==u) for u in units),
                      without_one_unit=[min(leave),max(leave)] if leave else None)
    return out


def failure_tags(req):
    if req['finish']=='length':
        return 'length'
    try:
        item=json.loads(req['answer'])
    except Exception:
        return 'not_json'
    if not isinstance(item,dict):
        return 'not_object'
    if 'p' in item:
        return 'extra_top_level_p'
    if 'code' in item or item.get('edit')=='test':
        return 'test_or_source'
    if item.get('edit')=='install' and 'tested' not in item:
        return 'no_ticket'
    if not {'move','auto'} <= set(item):
        return 'missing_decision'
    return 'rejected_decision'


def extract(root, out, live=False):
    with closing(ledger.open_db(root, True)) as db:
        db.execute('BEGIN')
        spec=batch.design_from_db(db)
        require(spec['paired'] and spec['n']==12 and spec['cap']==5000000000, 'wrong study')
        status=ledger.status(db)
        payloads=dict(db.execute('SELECT scenario,payload FROM done'))
        bills=defaultdict(list)
        for r in db.execute('SELECT * FROM req ORDER BY id'):
            bills[r['scenario']].append(dict(r))
        require(set(bills)<=set(spec['order']) and set(payloads)<=set(spec['order']), 'foreign path')
        if not live:
            sealed=json.loads((root/'CLOSED').read_bytes())
            proof=json.loads((root/'verified.json').read_bytes())
            require(proof['design']==sha(dump(spec)) and proof['rows']=={k:sha(v) for k,v in payloads.items()}
                    and set(payloads)==set(spec['order']) and proof['model_calls']==0,'archive incomplete')
            require(all(sealed[k]==status[k] for k in ('states','peak','drop','estimated','usd','peak_guard')),
                    'ledger differs from seal')
    clean_steps=shared_steps()
    entries={}
    starts={}
    checks=[]
    actions=[]
    invoices=[]
    failures=[]
    for arm,j in batch.panel(spec['n'], True):
        key=arm+j.scenario
        game=j.data.benchmark
        reqs=bills[key]
        ok=[r for r in reqs if r['state']=='ok']
        reports={}
        for r in reqs:
            u,report=fields(game,arm,r)
            if r['state']=='ok':
                if r['turn']==1 and r['trial']==0:
                    initial=sha(dump(u))
                    require(starts.setdefault(j.scenario,initial)==initial,'unmatched initial state')
                if report:
                    reports[(r['turn'],r['trial'])]=report
            invoices.append(dict(id=r['id'],arm=arm,scenario=j.scenario,game=game,turn=r['turn'],
                                 trial=r['trial']+1,http=r['http'],state=r['state'],model=r['model'],
                                 finish=r['finish'],tokens_in=r['ni'],tokens_out=r['no'],
                                 usd=str(cost([r])),feedback=int(bool(report)),
                                 seconds=round(r['ended']-r['started'],3) if r['ended'] else None))
        if key not in payloads:
            continue
        data=json.loads(payloads[key])
        require(data['opening']==j.data.opening_sha256 and data['pair']==j.data.pair_key
                and data['arm']==arm and data['game']==game, 'bad binding')
        require([r['sig'] for r in ok]==[r['wire_sha256'] for r in data['wire']], 'billing mismatch')
        core=dict(scenario=j.scenario, game=game, arm=arm, unit=j.spec['base_unit'], seat=j.spec['seat'],
                  complete=int('payload' in data), score=None, requests=len(ok), usd=str(cost(ok)),
                  tokens_in=sum(r['ni'] for r in ok), tokens_out=sum(r['no'] for r in ok),
                  length=sum(r['finish']=='length' for r in ok))
        if not core['complete']:
            last=ok[-1]['turn']
            tags=[failure_tags(r) for r in ok if r['turn']==last]
            failures.append(dict(arm=arm, scenario=j.scenario, game=game, turn=last, cause=data['failed'],
                                 attempts='+'.join(tags), requests=len(ok),usd=core['usd']))
            entries[key]=core
            continue
        g=data['payload']
        turns=g['turns']
        require(g['scenario']==j.scenario and g['seat']==core['seat'] and g['game']==game,'task mismatch')
        steps=clean_steps(key,g)
        require(sum(a['requests'] for a in steps)==len(ok),'unattributed response')
        local_tests=[]
        for t,step in zip(turns,steps):
            items=tests_for(key,game,t,reports)
            local_tests.extend(items)
            step.update(tests=len(items), warning=int(any(i['status']=='warning' for i in items)),
                        role='manual' if not t['program'] else 'changed_by_rule' if step['change_move'] else 'same_as_base')
        checks.extend(local_tests)
        actions.extend(steps)
        fields_sum='control program install swap reset handoff miss_handoff periodic manual_change manual_diff_base revised_exec rule_branch fallback change_move change_p effect reuse reuse_move paired_forecast paired_review play misfire manual_play manual_miss convert convert_miss auto_play auto_miss tests warning'.split()
        core.update({f:sum(row[f] for row in steps) for f in fields_sum})
        core.update(score=g['score'], turns=len(turns), tested_turns=sum(bool(row['tests']) for row in steps),
                    deal=int(g['auxiliary'].get('deal_reached',0)), life_loss=int(g['auxiliary'].get('life_exhausted',0)),
                    play_by_revision=sum(row['change_move']*row['play'] for row in steps),
                    misfire_by_revision=sum(row['change_move']*row['misfire'] for row in steps),
                    manual_misfire=sum(row['misfire']*(not row['program']) for row in steps))
        entries[key]=core
    pairs=comparison(entries)
    totals=stats(pairs)
    if not live:
        require(len(starts)==36 and len(entries)==72,'unmatched panel')
        require(sum((Decimal(r['usd']) for r in entries.values()),Decimal())==Decimal(status['estimated']),
                'cost accounting mismatch')
    summary=dict(protocol=spec['protocol'], design_sha256=sha(dump(spec)), phase='progress' if live else 'verified',
                 paired=len(pairs), scores=totals, failures=failures, tests=len(checks),
                 test_statuses=dict(Counter(r['status'] for r in checks)),
                 tests_installed=sum(x['authorized'] for x in checks), trial_paths=len(entries),
                 models=dict(Counter(r['model'] for r in invoices if r['state']=='ok')),
                 budget_usd=spec['cap']/gateway.UNIT, ledger={k:v for k,v in status.items() if k!='since_last_response'})
    if out is not None:
        require(not live, 'progress is never exported')
        out.mkdir(parents=True,exist_ok=False)
        table(out/'games.csv',list(entries.values()))
        table(out/'pairs.csv',pairs)
        table(out/'actions.csv',actions)
        table(out/'pytest.csv',checks,('scenario','arm','game','turn','trial','status'))
        table(out/'billing.csv',sorted(invoices,key=lambda r:r['id']))
        table(out/'failures.csv',failures,('scenario','arm','game','turn','cause','attempts','requests','usd'))
        (out/'summary.json').write_text(json.dumps(summary,indent=2,ensure_ascii=False)+'\n',encoding='utf8')
    return summary


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('root',type=Path)
    parser.add_argument('--out',type=Path)
    parser.add_argument('--live',action='store_true')
    args=parser.parse_args()
    print(dump(extract(args.root,args.out,args.live)))

