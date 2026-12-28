"""Build the model request from the public prefix and a seat's own review record only."""
import json
from support import dump,sha,ARMS

MODEL='deepseek-v4.1-flash-1214'
MAX_INPUT_BYTES=14000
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
OPTIONS=(
    "You also control the workspace's prediction rule, effective NEXT turn. Return keys action, p1, patch. "
    "Set patch to \"keep\" to continue the active rule, \"back\" to exchange active and previous versions "
    "if one exists, \"reset\" to restore the initial program, or a JSON-escaped Python string to install "
    "a complete replacement function. An empty source is the initial program. Null previous_source means "
    "no prior version. Only your own in-game revisions are shown. Compare the two rules using available "
    "observations. When paired_results is present, use the actual paired performance and strength of "
    "evidence to decide whether to continue, go back or revise. Its rows are [completed turn, revealed "
    "opponent choice, active P(1), previous P(1)] from the same histories since the last review. "
    "Brier is mean squared error against revealed choices (lower is better, missing = 0.5 probability). "
    "Hits are out of directed forecasts. Consider short samples and randomness. No forced switch. "
    "Revise only if the evidence supports a useful lasting improvement. "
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

def wire(arm,c,packet,auto,source,backup,last,attempt='first'):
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
    assert source.isascii() and len(source)<=2400
    assert last is None or last in ('install','reset','keep','unchanged','back') or last.startswith('reject:')
    valid=lambda s:s in ('base','delegate','tie','override') or s.startswith('error:')
    assert valid(packet['status'])
    msg.update(active_source=source,active_status=packet['status'],last_edit=last,
               previous_source=backup,previous_p1=None,previous_status=None)
    if backup is not None:
        assert backup!=source and backup.isascii() and len(backup)<=2400
        assert packet['backup']==(sha(backup) if backup else 'base')
        _,q,y,status=packet['other']
        assert valid(status)
        msg.update(previous_p1=probability(q) if y is not None or status=='tie' else None,previous_status=status)
        z=packet['comparison']
        if arm=='D':
            size=z['n']
            assert type(size) is int and 1<=size<=8 and len(z['rounds'])==size
            rows=[]
            for j,(t,b,p0,p1)in enumerate(z['rounds'],n-size+1):
                assert t==j and bit(b)==history[j-1][1]
                rows.append([j,b,probability(p0),probability(p1)])
            evidence=dict(n=size,rounds=rows)
            for label in ('active','previous'):
                data=z[label]
                assert all(type(data[k]) is int and 0<=data[k]<=size for k in ('hits','directed','no_probability'))
                evidence[label]=dict(hits=data['hits'],directed=data['directed'],
                    no_probability=data['no_probability'],brier=probability(data['brier']))
            msg['paired_results']=evidence
    else:
        assert packet['backup'] is None and packet['comparison'] is None and packet['other'] is None
    prompt=SYSTEM+OPTIONS
    if attempt=='format':prompt+=" Strictly follow the requested JSON schema. Include no explanation or other text."
    body=dump(dict(model=MODEL,reasoning_effort='low',max_tokens=32768 if attempt=='length' else 16384,
                   response_format=dict(type='json_object'),
                   messages=[dict(role='system',content=prompt),dict(role='user',content=dump(msg))]))
    if len(body.encode())>MAX_INPUT_BYTES:raise ValueError('input too large')
    return body

def parse(arm,answer):
    d=json.loads(answer)
    if type(d) is not dict or not set(d)=={'action','p1','patch'}:
        raise ValueError('schema')
    a=bit(d.get('action'))
    p=probability(d.get('p1'))
    patch=d['patch']
    if type(patch) is not str or not patch.isascii() or len(patch)>2400:
        patch='invalid patch'
    return dict(action=a,p1=p,patch=patch)
