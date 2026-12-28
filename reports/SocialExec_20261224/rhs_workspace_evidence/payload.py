"""Only this function may construct model messages. No model/account imports."""
from common_io import *
from random import Random
import math

MODEL='deepseek-v4.1-flash-1214'
MAX_INPUT_BYTES=5500
ARMS=('A','S','E')
SYSTEM=(
"Play simultaneous Repeated Hide & Seek, 50 rounds. Both players choose 0 or 1. "
"Seeker gets +1 for matching, -1 otherwise. Hider gets +1 for differing, -1 otherwise. "
"Maximize your total payoff. Each history row is [your move, opponent move, your payoff] in order. "
"Predict the opponent's move now. Decide whether completed play provides enough evidence of a change "
"in their underlying response pattern during this game. A surprising move can also be random or a response to your actions. "
"All forecasts are fallible estimates of opponent P(1) made before this round. initial_p may be null. "
"If available, counts_by_my_previous gives [observations, times opponent chose 1] after your previous move was "
"0 and 1 respectively. pooled_p smooths those counts assuming a constant response within each group. "
"If supplied, change_ratio compares evidence for one unknown break in those conditional rates versus no break. "
"Values above one favor a break, below one favor constancy. mixed_p averages predictions under those two explanations, "
"giving them equal weight before seeing the data. Neither explanation need fit. Make your own decision. "
"Return only a JSON object with exactly these keys: p1 (your probability from 0 to 1), "
"changed (true if evidence is sufficient for a change, false otherwise), action (your move, integer 0 or 1)."
)

def chosen():
    rows=load(DATA/'fresh.json')
    assert sha(dump(rows))=='f07c5d3546ae9b9a46702b857c588793d803c846c710ed8b20d056c54d0b2590'
    rng=Random(241224733)
    cells=[rng.sample(v,2)for k,v in group(rows,'noise','mode','role')]
    assert len(cells)==8
    waves=[]
    for j in (0,1):
        part=[x[j]for x in cells]
        rng.shuffle(part)
        waves.extend(part)
    return waves

def bit(x):
    if type(x)is not int or x not in (0,1):raise ValueError('invalid action')
    return x

def prob(x):
    if type(x) not in (float,int) or not (0<=x<=1):raise ValueError('invalid probability')
    return float(x)

def parse(s):
    def fields(items):
        if len(items)!=len(dict(items)):raise ValueError('duplicate')
        return dict(items)
    r=json.loads(s,object_pairs_hook=fields)
    if type(r)is not dict or set(r)!={'p1','changed','action'} or type(r['changed'])is not bool:raise ValueError('format')
    return dict(p1=prob(r['p1']),action=bit(r['action']),changed=r['changed'])

def wire(arm,role,history,base,signal,stage='first'):
    assert role in ('seeker','hider') and arm in ARMS and stage in ('first','format','length') and 0<len(history)<50
    rows=[]
    for a,b in history:
        a,b=bit(a),bit(b)
        rows.append([a,b,1 if (a==b)==(role=='seeker') else -1])
    msg=dict(role=role,history=rows,initial_p=None if base is None else round(prob(base),6))
    if arm in ('S','E'):
        counts=[[n,k]for n,k in signal['counts']]
        assert len(counts)==2 and all(type(n)is type(k)is int and 0<=k<=n<=50 for n,k in counts)
        assert sum(c[0]for c in counts)==len(rows)-1
        msg.update(counts_by_my_previous=counts,pooled_p=round(prob(signal['static']),6))
    if arm=='E':
        factor=signal['factor']
        assert type(factor) in (int,float) and math.isfinite(factor) and factor>=0
        msg.update(change_ratio=round(factor,6),mixed_p=round(prob(signal['p']),6))
    prompt=SYSTEM if stage!='format' else SYSTEM+' Check types and include no explanation.'
    raw=dump(dict(model=MODEL,reasoning_effort='low',max_tokens=8192 if stage=='length' else 4096,
            response_format=dict(type='json_object'),messages=[dict(role='system',content=prompt),dict(role='user',content=dump(msg))]))
    assert len(raw.encode('utf8'))<=MAX_INPUT_BYTES
    return raw
