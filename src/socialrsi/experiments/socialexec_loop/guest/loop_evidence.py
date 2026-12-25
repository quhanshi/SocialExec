"""Prebuilt workspace helpers for binary observations. No scorer or application imports."""
from math import comb, fsum, isfinite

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
