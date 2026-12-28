"""Local construction of public requests in the factual and no-record copy of a situation."""
from support import *
from native import cases,act
from workspace import Guest,resulting
import design,review

class Missing(Exception):pass

def review_turn(arm,c,x,auto,source,backup,last,ask):
    attempts=[]
    attempt='first'
    while True:
        body=review.wire(arm,c,x,auto,source,backup,last,attempt)
        answer,finish=ask(body,attempt)
        attempts.append(sha(body))
        try:return review.parse(arm,answer),attempts
        except (ValueError,TypeError,RecursionError):
            if attempt!='first':raise Missing('incomplete reply')
            attempt='length' if finish=='length' and not (answer or '').strip() else 'format'

def play(box,native,row,branch,ask):
    case=row['case']
    state=None
    output=dict(case=case,arm=box.arm,turns=[])
    if native:
        param={k:v for k,v in row.items() if k!='case'}
        output.update(kind='native',**param)
        count=50
        state=ADAPTER.initialize(param)
    else:
        output.update(kind='fixed',branch=branch,evaluated_seat=row['role'])
        count=row['s']+8
    auto=[]
    last=None
    revealed=[]
    try:
        for t in range(1,count+1):
            c=view(state) if native else public(row['role'],revealed)
            x=box.step(c)
            assert x['turn']==t
            item=dict(c_hash=sha(dump(c)),packet=x)
            if x['move'] is None:
                ans,attempts=review_turn(box.arm,c,x,auto,box.source,box.backup,last,ask)
                change=box.apply(ans['patch'])
                last=change['result']
                item.update(action=ans['action'],p1=ans['p1'],attempts=attempts,
                            patch=ans['patch'],change=change)
                auto.append(None)
            else:
                item.update(action=x['move'],p1=x['p1'])
                auto.append(x['p1'] if x['forecast'] is not None else None)
            e=act(state,item['action']) if native else design.event(row,branch,t)
            assert e['round']==t
            revealed.append((e['my_choice'],e['opponent_choice']))
            item['event']=e
            output['turns'].append(item)
        if native:
            assert ADAPTER.is_terminal(state)
            output['score']=state.cumulative_payoff
        return output
    finally:
        if state is not None:ADAPTER.close_state(state)

def schedule():
    for kind,rows in [('native',[dict(case=k,**p)for k,p in cases()]),('fixed',design.pairs())]:
        yield kind,[(row,arm)for i,row in enumerate(rows)for arm in (ARMS if i%2==0 else ARMS[::-1])]


def key(g):
    return g['kind']+'/'+g['case']

def path(g):
    return '/'.join([key(g),g['arm'],g.get('branch','play')])

def contexts(g):
    auto=[]
    actions=[]
    source=''
    backup=None
    last=None
    for t in g['turns']:
        e=t['event']
        x=t['packet']
        if 'change'in t:
            c=public(g['evaluated_seat'],actions)
            assert sha(dump(c))==t['c_hash']
            yield t,(c,x,list(auto),source,backup,last)
            new=resulting(source,backup,t['patch'],t['change'])
            if new!=source:backup,source=source,new
            last=t['change']['result']
            auto.append(None)
        else:
            auto.append(x['p1'] if x['forecast'] is not None else None)
        actions.append((e['my_choice'],e['opponent_choice']))

def without_scores(d,r):
    a,b=map(json.loads,(d,r))
    ma=json.loads(a['messages'][1]['content'])
    mb=json.loads(b['messages'][1]['content'])
    assert ma.pop('paired_results') and ma==mb
    a['messages'][1]['content']=dump(ma)
    assert a==b

def copies(games):
    todo={}
    for g in sorted(games,key=path):
        if g['arm']!='D':continue
        for t,ctx in contexts(g):
            if t['packet']['comparison'] is None:continue
            d=review.wire('D',*ctx)
            r=review.wire('R',*ctx)
            without_scores(d,r)
            assert sha(d)==t['attempts'][0]
            ident=key(g)+'/'+sha(d)
            if ident in todo:
                assert review.wire('R',*todo[ident][1])==r
            else:todo[ident]=(key(g),ctx)
    return todo
