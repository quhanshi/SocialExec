"""Task-independent arithmetic for mutually exclusive, exhaustive action outcomes.

All values share one objective and reference time. Continuation is the *additional*
conditional return after the immediate gain and cost. No environment access.
This file also runs unmodified in the isolated workspace.
"""
from math import fsum, isfinite
from itertools import combinations

_TOL = 1e-10


def _number(x):
    if type(x) not in (int, float):
        raise ValueError("Expected a finite number.")
    try:
        if isfinite(x):
            return float(x)
    except OverflowError:
        pass
    raise ValueError("Expected a finite number.")


def _interval(x):
    if isinstance(x, (list, tuple)) and len(x)==2:
        low, high = map(_number, x)
        if low>high:
            raise ValueError("Reversed bounds.")
        return low, high
    return (_number(x),)*2


def _read(branches):
    if not isinstance(branches,(list,tuple)) or not branches:
        raise ValueError("Provide a nonempty list of outcomes.")
    names, probabilities, payoffs = set(), [], []
    for b in branches:
        if not isinstance(b,dict) or set(b)!={"condition","p","gain","cost","continuation","terminal"}:
            raise ValueError("Each branch needs condition, p, gain, cost, continuation, terminal.")
        name = b["condition"]
        if not isinstance(name,str) or not name.strip() or name.strip() in names:
            raise ValueError("Use distinct, nonempty outcome labels.")
        names.add(name.strip())
        p = _interval(b["p"]) if b["p"] is not None else (0.,1.)
        if not 0<=p[0]<=p[1]<=1:
            raise ValueError("Probabilities must be in [0,1].")
        probabilities.append(p)
        g,c,v = (_interval(b[k]) if b[k] is not None else None for k in ("gain","cost","continuation"))
        if type(b["terminal"]) is not bool or (b["terminal"] and v!=(0.,0.)):
            raise ValueError("A terminal branch must have zero continuation.")
        if None in (g,c,v):
            payoffs.append(None)
        else:
            payoffs.append((_number(g[0]-c[1]+v[0]),_number(g[1]-c[0]+v[1])))
    low_sum = fsum(lo for lo,hi in probabilities)
    high_sum = fsum(hi for lo,hi in probabilities)
    if low_sum>1+_TOL or high_sum<1-_TOL:
        raise ValueError("Probability bounds must admit total mass one.")
    return probabilities,payoffs


def _summarize(probs, nets):
    # An unresolved payoff only matters if that branch can carry nonzero mass.
    missing = [i for i,(p,net) in enumerate(zip(probs,nets)) if net is None and p[1]>0
               and fsum(lo for j,(lo,_) in enumerate(probs) if j!=i)<1]
    if missing:
        return dict(expected=None,bounds=None,missing_values=missing)

    def extreme(maximize):
        # Start at the lower bounds, assign residual mass in payoff order.
        values = [v[int(maximize)] if v is not None else 0. for v in nets]
        weights = [lo for lo,hi in probs]
        left = max(0.,1-fsum(weights))
        for i in sorted(range(len(values)),key=values.__getitem__,reverse=maximize):
            add = min(left,probs[i][1]-weights[i])
            weights[i] += add
            left -= add
        return _number(fsum(w*v for w,v in zip(weights,values)))
    low, high = extreme(False),extreme(True)
    return dict(expected=low if low==high else None,bounds=[low,high],missing_values=[])


def expected_value(branches):
    """Return a point estimate if identified and feasible expected-return bounds."""
    return _summarize(*_read(branches))


def _crossings(probs,nets,target):
    # Vary just two probabilities. Keep their total and all other probabilities
    # fixed. A larger probability on the lower-payoff branch reduces this EV.
    if target is None or any(v is None or v[0]!=v[1] for v in nets):
        return []
    values = [v[0] for v in nets]
    result = []
    for i,j in combinations(range(len(values)),2):
        if values[i]==values[j]:
            continue
        if values[i]>values[j]:
            i,j = j,i
        rest = [k for k in range(len(values)) if k not in (i,j)]
        if any(probs[k][0]!=probs[k][1] for k in rest):
            continue
        mass = 1-fsum(probs[k][0] for k in rest)
        if mass<=_TOL:
            continue
        # Exact point probabilities are the baseline for a hypothetical change.
        # When bounds are supplied, only report a feasible crossing within them.
        lo,hi = 0.,mass
        if probs[i][0]!=probs[i][1] or probs[j][0]!=probs[j][1]:
            lo = max(lo,probs[i][0],mass-probs[j][1])
            hi = min(hi,probs[i][1],mass-probs[j][0])
        start = fsum(probs[k][0]*values[k] for k in rest)+mass*values[j]
        threshold = _number((start-target)/_number(values[j]-values[i]))
        if hi-lo>_TOL and lo-_TOL<=threshold<=hi+_TOL:
            result.append(dict(branch=i,balancing_branch=j,p_at_tie=min(hi,max(lo,threshold))))
    return result


def compare_values(options):
    """Compare each option with the first, without choosing an action."""
    if not isinstance(options,(list,tuple)) or not options:
        raise ValueError("Provide at least one action's branches.")
    parsed = [_read(branches) for branches in options]
    values = [_summarize(*x) for x in parsed]
    comparisons, thresholds, missing_returns = [],[],[]
    for i in range(1,len(values)):
        a,b = values[i]["bounds"],values[0]["bounds"]
        delta = [_number(a[0]-b[1]),_number(a[1]-b[0])] if a and b else None
        comparisons.append(dict(action=i,reference=0,delta_bounds=delta))
        for k,r in ((i,0),(0,i)):
            for change in _crossings(*parsed[k],values[r]["expected"]):
                thresholds.append(dict(action=k,reference=r,**change))
            # One unresolved net return can itself have a useful break-even
            # value even when a point estimate of the action is impossible.
            missing = values[k]["missing_values"]
            probs,nets = parsed[k]
            target = values[r]["expected"]
            if (len(missing)==1 and target is not None and all(lo==hi for lo,hi in probs)
                    and all(v is None or v[0]==v[1] for v in nets)):
                j = missing[0]
                known = fsum(p[0]*v[0] for p,v in zip(probs,nets) if v is not None)
                missing_returns.append(dict(action=k,reference=r,branch=j,
                                       net_at_tie=_number((target-known)/probs[j][0])))
    return dict(values=values,comparisons=comparisons,thresholds=thresholds,missing_returns=missing_returns)
