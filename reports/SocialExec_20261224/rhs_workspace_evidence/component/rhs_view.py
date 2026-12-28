"""RHS observation adapter. One row per already completed round, (my action, opponent action)."""
try:
    from .evidence import compare,robust_record
except ImportError:
    from evidence import compare,robust_record

def signal(history,condition=True):
    if any(a not in (0,1) or b not in (0,1) for a,b in history):
        raise ValueError('choice')
    # Both models start on round 2, the first round for which a lag exists.
    data=[(history[i-1][0] if condition else 0,history[i][1]) for i in range(1,len(history))]
    return compare(data,history[-1][0] if history and condition else 0)

def audit_card(history,paired_rows):
    block=[]
    for t,y,a,b in paired_rows:
        if t<1 or t>len(history) or y!=history[t-1][1]:raise ValueError('unrevealed or inconsistent')
        key=history[t-2][0] if t>=2 else None
        block.append((key,y,a,b))
    if [r[0] for r in paired_rows]!=list(range(len(history)-len(block)+1,len(history)+1)):
        raise ValueError('not a contiguous prior block')
    return robust_record(block)
