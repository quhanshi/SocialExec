"""Applies the fixed two-miss/eight-round handoff inside the seat. No scoring information."""
import monitor
from guest import run
from rhs_view import signal

def start():
    global state
    state={}
    return True

def prepare(c):
    history=[(v['my_choice'],v['opponent_choice'])for v in c['round_history']]
    packet=run(c)
    base=packet['base'][1] if packet['base_explicit'] else None
    # The original program's declared bit is implied by its best-response action.
    # This also preserves an explicit forecast exactly at probability 0.5.
    direct=(packet['base'][0] if c['role']=='seeker' else 1-packet['base'][0]) if base is not None else None
    event=monitor.check(state,turn=c['round'],version='base',observed=history[-1][1] if history else None,
                        prediction=direct,mode='two8')
    return dict(candidate=packet['base'][0],p=base,directed=direct,
                trigger=state['trial_watch']['cause'],evidence=signal(history) if event is not None else None)
