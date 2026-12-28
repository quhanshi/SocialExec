"""Prebuilt workspace helpers for binary observations. No scorer or application imports."""
from math import comb, fsum, isfinite

def winner(gap):
    return 'previous' if gap>1e-9 else 'active' if gap< -1e-9 else 'tie'

def robust_record(block):
    """Rows are [public group, revealed outcome, active P(1), previous P(1)]."""
    if not block: raise ValueError('empty period')
    errors=[]
    bins={}
    for context,y,a,b in block:
        if y not in (0,1) or not (0<=a<=1 and 0<=b<=1):
            raise ValueError('invalid forecast or revealed response')
        d=(a-y)**2-(b-y)**2
        errors.append(d)
        bins.setdefault(context,[]).append(d)
    n=len(errors)
    total=fsum(errors)
    top=winner(total/n)
    loo=[(total-x)/(n-1) for x in errors] if n>1 else []
    by={str(k):dict(n=len(v),gap=fsum(v)/len(v)) for k,v in bins.items()}
    stable=bool(loo) and top!='tie' and all(winner(v)==top for v in loo)
    common=set(bins)=={0,1} and top!='tie' and all(winner(r['gap'])==top for r in by.values())
    return dict(n=n,gap=total/n,leader=top,delete_one=stable,across_groups=common,
                bounds=[min(loo),max(loo)] if loo else None,by_group=by)

def ordered_mass(n,k):
    """Integrated probability of one ordered Bernoulli sequence under Beta(1,1)."""
    return 1/((n+1)*comb(n,k))

def compare(observed,query):
    """Compare common rates with a single unknown split, independently within each context.
    Only revealed (feature, event) pairs and the current observable feature are accepted.
    The same split is used across groups. Nothing here chooses or commits an action.
    """
    if query not in (0,1): raise ValueError('query')
    n=len(observed)
    full=[[0,0],[0,0]]
    for k,y in observed:
        if k not in (0,1) or y not in (0,1): raise ValueError('nonbinary')
        full[k][0]+=1
        full[k][1]+=y
    def mass(counts):return ordered_mass(*counts[0])*ordered_mass(*counts[1])
    def prediction(counts):
        a,b=counts[query]
        return (b+1)/(a+2)
    base=mass(full)
    static=prediction(full)
    left=[[0,0],[0,0]]
    right=[v.copy() for v in full]
    weights=[]; terms=[]
    for k,y in observed[:-1]:
        left[k][0]+=1
        left[k][1]+=y
        right[k][0]-=1
        right[k][1]-=y
        w=mass(left)*mass(right)
        weights.append(w)
        terms.append(w*prediction(right))
    if n<2: return dict(n=n,counts=full,static=static,p=static,factor=None,weight=None)
    mass1=fsum(weights)/(n-1)
    factor=mass1/base
    weight=mass1/(base+mass1)
    p=(static*base+fsum(terms)/(n-1))/(base+mass1)
    assert 0<p<1 and isfinite(factor)
    return dict(n=n,counts=full,static=static,p=p,factor=factor,weight=weight)
