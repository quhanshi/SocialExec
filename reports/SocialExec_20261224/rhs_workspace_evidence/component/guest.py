"""Container only. The initial strategy and all three controls get the same public prefix."""
import json
import random
import strategy
from probe import forecast

def run(c):
    assert set(c)=={'role','round','seat','people','round_no','max_rounds','round_history','cumulative_payoff'}
    history=c['round_history']
    assert c['role']==c['seat'] and c['round']==c['round_no']==1+len(history)
    assert all(set(v)=={'round','my_choice','opponent_choice','my_payoff'} and v['round']==i for i,v in enumerate(history,1))
    random.seed(json.dumps(c,sort_keys=True,separators=(',',':')))
    move,e=strategy.advise(c,history,{})
    pred=e.get('pred')
    p=None if pred is None else e.get('score',.6) if pred else 1-e.get('score',.6)
    bits=[(v['my_choice'],v['opponent_choice']) for v in history]
    return forecast(bits,c['role'],move['action'],p)
