"""Frozen offline/live experiment protocol. No provider calls at import time."""
from __future__ import annotations
from pathlib import Path
import json, hashlib, threading,sys
from copy import deepcopy
from socialrsi.experiments.hanabi_gap import design,hle,protocol,scoring

HERE=Path(__file__).resolve().parent
STATE=HERE/'ledger'
CACHE=HERE.parent/'cache'
MODEL="deepseek-v4.1-flash-1214"
URL="https://api.galaxywaveai.com"
METHOD="Text"
MAXOUT=32768
MAXBYTES=92*1024
N=8
CAP=3_000_000_000
HOLD=80_000_000
WORKERS=16
SYSTEM=("Play cooperative two-player Hanabi as the self seat. Use only the public observations and this "
        "conversation. Return one valid JSON object in the requested format, with no commentary. "
        "Native action strings are play:i, discard:i, color:C and rank:n. C is one uppercase color "
        "letter, i and n are zero-based integers. Use the exact legal strings when choosing a move. "
        "Own colors and ranks are possibilities, partner_cards are visible [color,rank] pairs ordered "
        "oldest to newest. In history, touched lists the slots that received a positive hint.")
def dump(x):return json.dumps(x,ensure_ascii=False,sort_keys=True,separators=(',',':'),allow_nan=False)
def sha(s):return hashlib.sha256(s if isinstance(s,bytes) else s.encode('utf-8')).hexdigest()
def bank():return design.cases(N)
def metadata():
    src=Path(design.__file__).parent
    b=bank()
    return dict(protocol=design.VERSION,method=METHOD,model=MODEL,url=URL+'/v1/chat/completions',
        cap_nano=CAP,reserve_nano=HOLD,max_tokens=MAXOUT,concurrency=WORKERS,effort="low",
        origin="elicited",modes=["direct","checked"],system=SYSTEM,
        design_notes="First seal direct decisions, then query a fork. Each sibling answer is reused as check before action only on that fork. No provider or model fallback. No filtering by success.",
        blocks=N,order="pairs of adjacent decks, tight then open, direct then diagnostics",
        cases={k:dict(block=c.block,budget=c.budget,wait=c.wait,priority=c.initial,
               setup=sha(dump(c.setup)),deck=sha(dump(c.deck))) for k,c in b.items()},
        source={p.name:sha(p.read_bytes())for p in [Path(__file__),src/'protocol.py',src/'scoring.py',src/'hle.py',src/'design.py',src/'replay.cpp.inc']})
def response(content):
    try:
        def unique(items):
            if len(dict(items))!=len(items):raise ValueError('duplicate')
            return dict(items)
        obj=json.loads(content,object_pairs_hook=unique,parse_constant=lambda x: (_ for _ in ()).throw(ValueError()))
        dump(obj)
    except (ValueError,TypeError,RecursionError):return {}
    return obj if isinstance(obj,dict) else {}
class LockedHLE:
    def __init__(self,h):self.h=h;self.lock=threading.Lock()
    def view(self,*args):
        with self.lock:return self.h.view(*args)
class Text:
    def __init__(self,engine,case):
        self.engine=engine;self.case=case;self.history=[dict(role='system',content=SYSTEM)]
    def fork(self):
        obj=Text(self.engine,self.case);obj.history=deepcopy(self.history)
        return obj
    def respond(self,p):
        assert set(p)=={'instruction','observation'}
        inst=p['instruction']
        if inst==protocol.RULES+' '+protocol.JUDGE:stage='judge'
        elif inst==protocol.PLAN:stage='plan'
        elif inst==protocol.CHECK:stage='condition'
        elif inst==protocol.ACT:
            stage='postcheck' if self.history[-2]['role']=='user' and json.loads(self.history[-2]['content'])['instruction']==protocol.CHECK else 'act'
        else:raise ValueError('unregistered step')
        assert self.case not in dump(p)
        self.history.append(dict(role="user",content=dump(p)))
        wire=dump(dict(model=MODEL,max_tokens=MAXOUT,reasoning_effort="low",response_format={"type":"json_object"},messages=self.history))
        assert len(wire.encode('utf-8'))<=MAXBYTES
        body=self.engine.request(self.case,stage,wire)
        self.history.append(dict(role="assistant",content=body))
        return response(body)
def run_case(h,client,c,diagnose):
    a=Text(client,c.key)
    try:
        samples=protocol.capture(h,c,METHOD,a,modes=("direct","checked")if diagnose else ("direct",),probe=diagnose)
    except ValueError as e:
        if str(e)!='invalid intervening action': raise
        stored=[response(m['content'])for m in a.history if m['role']=='assistant']
        samples=[dict(protocol=design.VERSION,case=c.key,method=METHOD,origin='elicited',mode=m,
                 judgment=stored[0],plan=stored[1].get('plan'),middle=[s.get('action')for s in stored[2:]],branches={})
                 for m in (('direct','checked') if diagnose else ('direct',))]
    for sample in samples:scoring.score(h,c,sample)
    return samples
def as_original(r):
    original=deepcopy(r)
    for e in original['branches'].values():
        e['events']=[event for event in e['events'] if event['kind']!='sibling']
    return original
def groups():
    pool=bank()
    for i in range(1,N+1,2):
        for diagnostic in (False,True):
            items=[c for kind in ('tight','open')for w in (1,3)for c in pool.values()
                   if c.budget==kind and c.wait==w and int(c.block[1:]) in (i,i+1)]
            yield i,diagnostic,items
