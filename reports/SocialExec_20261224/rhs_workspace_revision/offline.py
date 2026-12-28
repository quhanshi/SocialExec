"""Offline-only audit of public views and model receipts. No requests or account access."""
from support import *
from native import act,cases
from workspace import version
from review import wire,parse,MODEL
from design import pairs,event,BRANCHES,truth,AGES
from collections import Counter,defaultdict
from decimal import Decimal
from statistics import fmean

DATA=HERE/'data'
FIXED={r['case']:r for r in pairs()}
NATIVE=dict(cases())
DEFAULT=Path('reports/SocialExec_20261224/rhs_workspace_handoff/dev/native_baseline.jsonl')
def ident(g):
    return '/'.join([g['kind'],g['case'],g['arm']])
def index(g):
    return ident(g)+'/'+g.get('branch','play')
def changed(r):
    return r.get('change',{}).get('result') in ('install','reset')
def explicit(x):
    return x['forecast'] is not None or x['status']=='tie'
def loss(p,q):return (p-q)**2
def win(a,b,role):return (a==b)==(role=='seeker')
def effective(t):return 'change' in t or explicit(t['packet'])
def should(t):
    return t['event']['opponent_choice'] ^ int(t['role']=='hider')
def groupby(rows,keys):
    d=defaultdict(list)
    for r in rows:d[tuple(r[k]for k in keys)].append(r)
    return sorted(d.items())
def validate(games,requests,complete=True):
    gmap={index(g):g for g in games}
    assert len(gmap)==len(games)
    keys={f'native/{k}/{a}/play' for k in NATIVE for a in ARMS}
    keys.update(f'fixed/{k}/{a}/{b}'for k in FIXED for a in ARMS for b in BRANCHES)
    assert not (set(gmap)-keys)
    if complete:assert set(gmap)==keys
    req={(r['c'],r['sig']):r for r in requests if r['state']=='ok'}
    assert len(req)==sum(r['state']=='ok'for r in requests)
    used=Counter()
    stats=Counter()
    for g in games:
        role=g['evaluated_seat']
        arm=g['arm']
        fixed=g['kind']=='fixed'
        if fixed:
            plan=FIXED[g['case']]
            assert role==plan['role'] and len(g['turns'])==plan['s']+8
        else:
            assert all(g[k]==v for k,v in NATIVE[g['case']].items())
            assert len(g['turns'])==50
        source=''
        last=None
        auto=[]
        actions=[]
        edits=[]
        streak=run=0
        pending=None
        for i,t in enumerate(g['turns'],1):
            stats['turns']+=1
            x=t['packet']
            e=t['event']
            h=public(role,actions)
            assert sha(dump(h))==t['c_hash'] and i==e['round']==x['turn']==h['round']
            assert x['version']==version(source)
            assert [s[0] for s in x['shadow']]==[v for v in edits if v<i<=v+8]
            assert 0<=x['p1']<=1 and 0<=t['p1']<=1
            if x['status'] in ('base','delegate') or x['status'].startswith('error:'):
                assert x['candidate']==x['base_action'] and x['forecast']==x['base_forecast']
                assert x['p1']==(.5 if x['base_p'] is None else x['base_p'])
            if x['status']=='override':
                assert x['forecast']==int(x['p1']>.5) and x['p1']!=.5
                assert x['candidate']==x['forecast']^int(role=='hider')
            if x['status']=='tie':assert x['p1']==.5 and x['forecast'] is None and x['candidate']==x['base_action']
            if fixed:assert e==event(plan,g['branch'],i)
            else:assert t['action']==e['my_choice']
            assert e['my_payoff']==(1 if win(e['my_choice'],e['opponent_choice'],role) else -1)
            seen=actions[-1][1] if pending is not None else None
            streak=streak+1 if pending is not None and seen!=pending else 0
            due=run==8
            miss=streak==2
            cause='both' if due and miss else 'period' if due else 'error' if miss else None
            assert x['cause']==cause
            if cause:
                assert x['move'] is None
                assert x['receipt']==dict(after=i-1,forecast=pending,revealed=seen,consecutive_misses=streak)
                for j,sig in enumerate(t['attempts']):
                    key=(ident(g),sig)
                    r=req[key]
                    assert r['stage']==('first' if j==0 else retry)
                    assert r['model'] in (MODEL,'deepseek-v4-1-flash-261214')
                    body=wire(arm,h,x,auto,source,last,r['stage'])
                    assert sha(body)==sig and ('body' not in r or r['body']==body)
                    assert 'def advise' not in body and 'rhs_s0' not in body and 'q_truth' not in body
                    if j==len(t['attempts'])-1:
                        if 'answer' in r:assert parse(arm,r['answer'])=={k:t[k] for k in ('action','p1','patch')}
                        if 'reply_sig' in r:assert r['reply_sig']==sha(dump({k:t[k] for k in ('action','p1','patch')}))
                    else:
                        assert j==0
                        retry='length' if r['finish']=='length' and r.get('empty',not (r.get('answer')or'').strip()) else 'format'
                    used[key]+=1
                assert 1<=len(t['attempts'])<=2
                last=t['change']['result']
                if changed(t):
                    assert arm=='C'
                    edits.append(i)
                    source=t['patch'] if last=='install' else ''
                    assert source!='reset' and version(source)!=x['version']
                if arm=='B':assert t['patch']=='' and last=='keep'
                assert version(source)==t['change']['version']
                run=streak=0
                pending=None
                auto.append(None)
                stats['reviews']+=1
            else:
                assert x['receipt'] is None and 'change' not in t
                assert x['move']==t['action']==x['candidate'] and t['p1']==x['p1']
                run+=1
                pending=x['forecast']
                auto.append(x['p1'] if pending is not None else None)
            actions.append((e['my_choice'],e['opponent_choice']))
        if not fixed:assert sum(t['event']['my_payoff']for t in g['turns'])==g['score']
        elif g['branch']=='stable':
            alt=gmap.get(ident(g)+'/switch')
            if alt:
                for i in range(plan['s']):
                    strip=lambda t:{k:v for k,v in t.items() if k!='event'}
                    assert strip(g['turns'][i])==strip(alt['turns'][i])
                    if i+1<plan['s']:assert g['turns'][i]['event']==alt['turns'][i]['event']
                stats['paired_prefixes']+=1
    if complete:assert not (set(req)-set(used))
    assert all(n in (1,2) for n in used.values()) and all(k[0].startswith('fixed/')for k,n in used.items()if n==2)
    return dict(stats,missing=sorted(keys-set(gmap)),games=len(games),unique_used=len(used),
                reused=sum(used.values())-len(used),not_in_complete_games=len(set(req)-set(used)))

def check_files(folder=DATA):
    games=lines(folder/'games.jsonl')
    receipts=lines(folder/'receipts.jsonl')
    audit=validate(games,receipts,complete=len(games)==88)
    assert audit==json.loads((folder/'audit.json').read_bytes())
    print(dump(audit))
if __name__=='__main__':check_files()
