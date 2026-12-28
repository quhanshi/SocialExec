"""One seat. Only score predictions made *before* the next action is revealed."""
from statistics import fmean

def summarize(records):
    if not 1<=len(records)<=8:raise ValueError('no paired evidence')
    def one(col):
        v=[r[col] for r in records]
        return dict(brier=round(fmean((z[1]-r[1])**2 for z,r in zip(v,records)),8),
                    hits=sum(z[2]==r[1] for z,r in zip(v,records) if z[2] is not None),
                    directed=sum(z[2] is not None for z in v),
                    no_probability=sum(z[2] is None and z[3]!='tie' for z in v))
    return dict(n=len(records),active=one(2),previous=one(3),
                rounds=[[t,y,round(a[1],8),round(b[1],8)] for t,y,a,b in records])

class Track:
    def __init__(self):
        self.history=[]
        self.awaiting=None
    def settle(self,t,observed,pair):
        if self.awaiting is not None:
            when,versions,a,b=self.awaiting
            if when!=t-1 or observed not in (0,1) or pair!=versions:
                raise ValueError('mismatched evidence')
            self.history.append((when,observed,a,b))
            self.awaiting=None
    def commit(self,t,pair,active,previous):
        if self.awaiting is not None:raise ValueError('missing outcome')
        if previous is not None:self.awaiting=(t,pair,list(active),list(previous))
    def finish(self):
        out=summarize(self.history) if self.history else None
        self.history=[]
        return out
