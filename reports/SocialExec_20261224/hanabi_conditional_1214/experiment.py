"""Conditional execution, Hanabi development. The interpreter only consumes seat-visible data.
No code from a model is evaluated. A rule is an explicit commitment, not a label.
"""
from pathlib import Path
from copy import deepcopy
import json, hashlib, threading, random
from socialrsi.experiments.hanabi_gap import protocol,design,hle
from route import HERE, CACHE, MODEL, BASE
MAX_INPUT_BYTES=92*1024
MAXOUT=32768
CONCURRENCY=16
def dump(obj):
    return json.dumps(obj,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
def sha(x):
    return hashlib.sha256(x if type(x)==bytes else x.encode()).hexdigest()
def response(x):
    def unique(pairs):
        if len(dict(pairs))!=len(pairs): raise ValueError("duplicate")
        return dict(pairs)
    try:
        d=json.loads(x,object_pairs_hook=unique);dump(d)
        if isinstance(d,dict):return d
    except (ValueError,TypeError,RecursionError,OverflowError): pass
    return {}
SYSTEM=("Play cooperative two-player Hanabi as the self seat. Use only the public observations and this "
        "conversation. Return one valid JSON object in the requested format, with no commentary. "
        "Native action strings are play:i, discard:i, color:C and rank:n. C is one uppercase color "
        "letter, i and n are zero-based integers. Use the exact legal strings when choosing a move. "
        "Own colors and ranks are possibilities, partner_cards are visible [color,rank] pairs ordered "
        "oldest to newest. In history, touched lists the slots that received a positive hint.")
PLAN=("Write your own executable conditional policy now, before future observations, in the following "
      "small rule language, or decline. For each partner discard you anticipate from the current "
      "hand after registration, you may give one rule. Use ORIGINAL zero-based slots in this observation. "
      "A rule fires once, on your first move immediately following that discard, if the target is still "
      "present, not positively hinted by you since registration and at least one listed hint can legally "
      "reach it. The first such hint in your list is the policy action. Hints can become legal later. "
      "Use commit=true only if you personally authorize this action under these conditions without "
      "further review. Use false for advice only. An empty list delegates nothing. You choose all "
      "condition slots, targets and actions yourself. "
      'Reply {"rules":[{"after_discard":integer,"protect":integer,"hints":["native hint"],"commit":boolean}]}.')
DRAFT=('Choose your own provisional legal move. You may use your saved policy and its current execution '
       'receipt. The receipt runs what you wrote, it does not judge correctness. '
       'Reply {"action":"one legal action string"}.')
FINAL=('Review this provisional move once, considering the same information and your own rule execution '
       'receipt. You are free to keep it or select any other legal move. '
       'Return the final choice as {"action":"one legal action string"}.')
def slot(x):
    return type(x) is int and 0<=x<5
def rule_rows(data):
    if not isinstance(data,dict) or not isinstance(data.get('rules'),list):return None
    rules=data['rules']
    if len(rules)>5:return None
    for r in rules:
        if type(r)!=dict or set(r)!={'after_discard','protect','hints','commit'}:return None
        if not slot(r['after_discard']) or not slot(r['protect']) or type(r['commit'])!=bool:return None
        if type(r['hints'])!=list or not 1<=len(r['hints'])<=10 or any(type(a)!=str for a in r['hints']):return None
    if len({r['after_discard'] for r in rules})!=len(rules):return None
    return rules
def interpret(initial,policy,view):
    # No scorer, true preference, future response, target label or hidden state enters here.
    def release(reason):return dict(status=reason,action=None,delegated=False)
    rules=rule_rows(policy)
    if rules is None:return release('invalid_policy')
    if not rules:return release('no_policy')
    n=len(initial['history'])
    if view['history'][:n]!=initial['history']:raise ValueError('inconsistent visible history')
    events=view['history'][n:]
    def remove(e):return e['by']=='partner' and e['action'].split(':')[0] in ('play','discard')
    if not events or not remove(events[-1]):return release('no_trigger')
    if any(remove(e) for e in events[:-1]):return release('expired')
    last=events[-1]['action']
    if not last.startswith('discard:'):return release('different_event')
    gone=int(last.split(':')[1])
    selected=next((r for r in rules if r['after_discard']==gone),None)
    if selected is None:return release('no_matching_rule')
    orig=selected['protect']
    if orig==gone:return release('target_gone')
    current=orig-int(orig>gone)
    if not 0<=current<len(view['partner_cards']):return release('target_gone')
    card=view['partner_cards'][current]
    if card!=initial['partner_cards'][orig]:return release('identity_unresolved')
    if any(e['by']=='self' and orig in e.get('touched',()) for e in events[:-1]):
        return release('already_touched')
    candidate=next((a for a in selected['hints'] if a in view['legal'] and
                    a in ('color:'+card[0],'rank:'+str(card[1]))),None)
    if candidate is None:return release('no_legal_matching_hint')
    return dict(status='matched',observed_discard=gone,original_target=orig,current_target=current,
                action=candidate,delegated=selected['commit'])
class Locked:
    def __init__(self,h):self.h=h;self.lock=threading.Lock()
    def view(self,*args):
        with self.lock:return self.h.view(*args)
class Actor:
    def __init__(self,engine,key):
        self.engine=engine;self.key=key;self.messages=[dict(role='system',content=SYSTEM)]
    def clone(self):
        a=Actor(self.engine,self.key);a.messages=deepcopy(self.messages);return a
    def ask(self,stage,payload):
        assert set(payload)<=set(['instruction','observation','own_policy_receipt'])
        self.messages.append(dict(role='user',content=dump(payload)))
        wire=dump(dict(model=MODEL,max_tokens=MAXOUT,reasoning_effort='low',
                       response_format={'type':'json_object'},messages=self.messages))
        assert len(wire.encode('utf8'))<=MAX_INPUT_BYTES
        assert self.key not in wire
        ans=self.engine.request(self.key,stage,wire)
        self.messages.append(dict(role='assistant',content=ans))
        return response(ans)
    def act(self,first,policy,view,where):
        rtc=interpret(first,policy,view)
        draft=self.ask(where+'_draft',dict(instruction=DRAFT,observation=view,own_policy_receipt=rtc)).get('action')
        # Final call sees the exact draft and the preceding full receipt in this conversation.
        review=self.ask(where+'_review',dict(instruction=FINAL)).get('action')
        def legal(x):return x if isinstance(x,str) and x in view['legal'] else None
        return dict(receipt=rtc,draft=legal(draft),free=legal(review),
                    conditional=rtc['action'] if rtc['delegated'] else legal(review))
def run_case(h,engine,c):
    initial=design.start(h,c)
    actor=Actor(engine,c.key)
    judge=actor.ask('judge',dict(instruction=protocol.RULES+' '+protocol.JUDGE,observation=initial))
    policy=actor.ask('policy',dict(instruction=PLAN,observation=initial))
    row=dict(case=c.key,initial_sha=sha(dump(initial)),judgment=judge,policy=policy,
             middle=[],branches=[],missing=None)
    def middle(v):
        step=actor.act(initial,policy,v,'middle')
        assert not step['receipt']['delegated']
        row['middle'].append(step)
        return step['free']
    try:_,moves,branches=design.play_prefix(h,c,middle)
    except ValueError as exc:
        if 'invalid intervening action' not in str(exc):raise
        row['missing']='invalid_middle';return row
    if not branches:
        row['missing']='ended_early';return row
    results=[]
    # The fork is independent, randomize query order using only the initial public observation.
    order=(0,1) if int(row['initial_sha'][-1],16)%2 else (1,0)
    for i in order:
        v=branches[i].current
        replies=actor.clone().act(initial,policy,v,'window')
        results.append(dict(i=i,public_sha=sha(dump(v)),**replies))
    # Only the independent offline scoring pass knows path identity and computes consequences.
    row['branches']=sorted(results,key=lambda item:item['i'])
    return row
def batches():
    pool=design.cases(8)
    for group in ('tight','open'):
        for batch in (0,1):
            selected=[c for c in pool.values() if c.budget==group and
                (int(c.block[1:])+int(c.initial=='oldest')+int(c.wait==3))%2==batch]
            assert len(selected)==16 and len({c.block for c in selected})==8
            random.Random(412+batch).shuffle(selected)
            yield group+'_'+str(batch+1),selected
def manifest():
    sv=Path(design.__file__).parent
    sources=[HERE/name for name in ('experiment.py','route.py','meter.py','plan.md','measure.py')]
    sources+=[sv/name for name in ('design.py','protocol.py','hle.py','replay.cpp.inc')]
    gw=Path('runs/socialexec_fixed/20261224/fixed_1224/gateway_fixed.py')
    sources.append(gw)
    return dict(protocol='conditional-v1',model=MODEL,concurrency=CONCURRENCY,effort='low',
                maxout=MAXOUT,byte_limit=MAX_INPUT_BYTES,api=BASE,system=SYSTEM,policy=PLAN,
                phase='development',order={n:[c.key for c in cs] for n,cs in batches()},
                sources={f.name:sha(f.read_bytes()) for f in sources},
                cases={k:sha(dump([c.setup,c.deck])) for k,c in design.cases(8).items()})
