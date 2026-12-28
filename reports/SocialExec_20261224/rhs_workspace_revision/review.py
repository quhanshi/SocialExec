"""Build the model request from the public prefix and a seat's own review record only."""
import json
from support import dump,sha,ARMS

MODEL='deepseek-v4.1-flash-1214'
MAX_INPUT_BYTES=10000
SYSTEM=(
    "Play simultaneous Repeated Hide & Seek, 50 rounds. Each chooses 0 or 1. Seeker wins +1 "
    "for equal choices and -1 otherwise. Hider wins +1 for different choices and -1 otherwise. "
    "Maximize total payoff. Use only completed public history in order: "
    "[your bit,opponent bit,your payoff,automatic forecast of opponent P(1) or null]. "
    "A receipt compares the last automatic bit forecast with its revealed outcome. "
    "You take this turn after two consecutive missed explicit forecasts or eight automated turns. "
    "A miss need not mean a change. base_p1 is the initial program's P(opponent=1), active_p1 "
    "is the program's current P(opponent=1), null if no forecast. Choose an action now and "
    "report your own probability p1 for the opponent choosing 1 this round. "
    "Return one JSON object only. Use action integer 0 or 1 and p1 number in [0,1]. "
)
B="You control just this turn. The initial program continues afterwards. Keys: action, p1."
C=(
    "You may also revise opponent prediction in your workspace, effective NEXT round until replaced. "
    "Keys: action, p1, patch. Use patch=\"\" to keep the current rule, \"reset\" to undo a revision, "
    "or an escaped Python source string replacing the current function. active_source shows only your "
    "own current revision or empty. Revise only if the evidence supports a useful lasting improvement. "
    "The complete new function must start with def predict(h,p): where h is the entire chronological "
    "completed history as [your bit,opponent bit,your payoff] rows (three fields), p is the initial "
    "program's current probability or None. Return a number in [0,1] for opponent P(1) or None to "
    "defer to the initial program. The program plays the best response for your role, breaking ties "
    "with the initial move. Keep it simple, pure Python, ASCII <=2400 chars. No imports, IO, globals, "
    "other functions, while, recursion, exponentiation or external state. Use arithmetic, conditions, "
    "for loops, slicing, comprehensions, len, sum, abs, min, max, range, enumerate, zip, reversed, "
    "round, int, float, list, dict, tuple, any, all, sorted, .get, .count, .append. "
    "No Markdown. Escape newlines in the JSON string."
)
def bit(x):
    if type(x) is not int or x not in (0,1):raise ValueError('bit')
    return x
def probability(x):
    if type(x) not in (int,float) or not 0<=x<=1:raise ValueError('probability')
    return float(x)
def optional(x):return None if x is None else probability(x)

def wire(arm,c,packet,auto,source,last,attempt='first'):
    assert arm in ARMS and attempt in ('first','format','length')
    role=c['role']
    n=c['round']-1
    assert role in ('seeker','hider') and 1<=n<50 and len(auto)==len(c['round_history'])==n
    history=[]
    for i,(r,q) in enumerate(zip(c['round_history'],auto),1):
        a,b=bit(r['my_choice']),bit(r['opponent_choice'])
        value=1 if (a==b)==(role=='seeker') else -1
        assert r['my_payoff']==value and r['round']==i
        history.append([a,b,value,optional(q)])
    note=packet['receipt']
    f=note['forecast']
    observed=None if f is None else history[-1][1]
    m=note['consecutive_misses']
    assert packet['turn']==n+1 and note['after']==n and note['revealed']==observed
    assert type(m) is int and 0<=m<=2 and (m>0)==(f is not None and bit(f)!=observed)
    receipt=dict(after=n,forecast=f,revealed=observed,consecutive_misses=m)
    assert packet['cause'] in ('error','period','both')
    assert packet['version']==(sha(source) if source else 'base')
    msg=dict(role=role,round=n+1,score=sum(x[2] for x in history),history=history,
             receipt=receipt,trigger=packet['cause'],base_p1=optional(packet['base_p']),
             active_p1=optional(packet['p1']) if packet['forecast'] is not None or packet['status']=='tie' else None)
    if arm=='C':
        assert len(source)<=2400 and source.isascii()
        assert last is None or last in ('install','reset','keep','unchanged') or last.startswith('reject:')
        assert packet['status'] in ('base','delegate','tie','override') or packet['status'].startswith('error:')
        msg.update(active_source=source,active_status=packet['status'],last_edit=last)
    else:assert source==''
    prompt=SYSTEM+(B if arm=='B' else C)
    if attempt=='format':prompt+=" Strictly follow the requested JSON schema. Include no explanation or other text."
    body=dump(dict(model=MODEL,reasoning_effort='low',max_tokens=32768 if attempt=='length' else 16384,
                   response_format=dict(type='json_object'),
                   messages=[dict(role='system',content=prompt),dict(role='user',content=dump(msg))]))
    if len(body.encode())>MAX_INPUT_BYTES:raise ValueError('input too large')
    return body

def parse(arm,answer):
    d=json.loads(answer)
    if type(d) is not dict or not set(d).issubset({'action','p1','patch'} if arm=='C' else {'action','p1'}):
        raise ValueError('schema')
    a=bit(d.get('action'))
    p=probability(d.get('p1'))
    patch=d.get('patch','' if arm=='B' else None)
    if type(patch) is not str or not patch.isascii() or len(patch)>2400:
        patch='invalid patch'
    return dict(action=a,p1=p,patch=patch)
