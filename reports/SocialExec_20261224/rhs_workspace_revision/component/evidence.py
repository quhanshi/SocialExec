"""Optional offline diagnostic only. The live B/C trial did not load this component."""

class Evidence:
    """Compare one installed version against the original on previously revealed actions."""
    def __init__(self):
        self.version=None
        self.pending=None
    def recommend(self,version,p_base,p_revision):
        if self.pending is not None:
            raise ValueError('settle pending predictions first')
        if self.version!=version:
            self.version=version
            self.n=0
            self.gain=0.
        self.pending=(p_base,p_revision)
        return version!='base' and self.n>=2 and self.gain>1e-10
    def observe(self,revealed):
        if self.pending is None or revealed not in (0,1):raise ValueError('missing prediction or observation')
        base,revision=self.pending
        self.pending=None
        self.gain+=(base-revealed)**2-(revision-revealed)**2
        self.n+=1
