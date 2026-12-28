class Rules(Program):
    def _act(self,row):
        return row.get('action',row) if isinstance(row,dict) else row
    def _opts(self,k):
        col=k.get('color'); r=k.get('rank')
        return ([col] if col is not None else list(k.get('plausible_colors') or []),
                [r] if r is not None else list(k.get('plausible_ranks') or []))
    def _safe(self,k,fire):
        cs,rs=self._opts(k)
        return len(rs)==1 and bool(cs) and all(fire.get(c,0)==rs[0] for c in cs)
    def _dead(self,k,fire):
        cs,rs=self._opts(k)
        return bool(cs and rs) and all(r<fire.get(c,0) or fire.get(c,0)>=5 for c in cs for r in rs)
    def _prob(self,k,fire):
        cs,rs=self._opts(k)
        if not cs or not rs: return 0.0
        return sum(r==fire.get(c,0) for c in cs for r in rs)/float(len(cs)*len(rs))
    def _hint_good(self,a,v):
        hand=v.get('partner_hand') or []; fire=v.get('fireworks') or {}; cnt=0
        for card in hand:
            if not isinstance(card,dict): continue
            c=card.get('color'); r=card.get('rank')
            if r==fire.get(c,0):
                if a.get('action_type')=='REVEAL_COLOR' and a.get('color')==c: cnt+=1
                elif a.get('action_type')=='REVEAL_RANK' and a.get('rank')==r: cnt+=1
        return cnt
    def suggest(self,c,rows):
        if not rows: return None
        v=c.view; fire=v.get('fireworks') or {}; own=v.get('own_card_knowledge') or []
        legal=[self._act(r) for r in rows]
        for a in legal:
            if a.get('action_type')=='PLAY':
                i=a.get('card_index',0)
                if 0<=i<len(own) and self._safe(own[i],fire): return a
        for a in legal:
            if a.get('action_type')=='DISCARD':
                i=a.get('card_index',0)
                if 0<=i<len(own) and self._dead(own[i],fire): return a
        if v.get('information_tokens',0)>0:
            best=None; bg=0
            for a in legal:
                if a.get('action_type') in ('REVEAL_COLOR','REVEAL_RANK'):
                    g=self._hint_good(a,v)
                    if g>bg: bg=g; best=a
            if best is not None: return best
        return choose_fallback(self.fallback,c,rows)
    def fallback(self,c,rows):
        if not rows: return None
        v=c.view; fire=v.get('fireworks') or {}; own=v.get('own_card_knowledge') or []
        tokens=v.get('information_tokens',0); life=v.get('life_tokens',3)
        best=None; bs=-10**9
        for row in rows:
            a=self._act(row); t=a.get('action_type'); s=-100
            if t=='PLAY':
                i=a.get('card_index',0); k=own[i] if 0<=i<len(own) else {}
                p=self._prob(k,fire); s=p*12-(1-p)*(30 if life<=1 else 10)
            elif t=='DISCARD':
                i=a.get('card_index',0); k=own[i] if 0<=i<len(own) else {}
                s=16 if self._dead(k,fire) else 1
                if tokens>=8: s=-100
            elif t in ('REVEAL_COLOR','REVEAL_RANK'):
                s=4+3*self._hint_good(a,v) if tokens>0 else -100
            if s>bs: bs=s; best=a
        return best
    def selftest(self):
        class C: pass
        def mk(legal,own,partner=None,fire=None,tokens=8):
            c=C(); fire=fire or {k:0 for k in 'RYGWB'}
            v={'legal_moves':legal,'own_card_knowledge':own,'partner_hand':partner or [],'fireworks':fire,'information_tokens':tokens,'life_tokens':3,'deck_size':10,'discard_pile':[],'partner_card_knowledge':[],'rank_copies':[3,2,2,2,1],'people':['P0','P1'],'seat':'P0','round':1}
            c.view=v; c.space={'legal_moves':legal}; c.history=[]
            return c,[{'action':a} for a in legal]
        safe={'color':'R','rank':0,'plausible_colors':['R'],'plausible_ranks':[0]}
        unknown={'color':None,'rank':None,'plausible_colors':['R','Y','G','W','B'],'plausible_ranks':[0,1,2,3,4]}
        l=[{'action_type':'REVEAL_COLOR','color':'R','target_offset':1},{'action_type':'PLAY','card_index':0}]
        c,r=mk(l,[safe],tokens=1); assert self.suggest(c,r)==l[1]
        l2=[{'action_type':'PLAY','card_index':0}]; c2,r2=mk(l2,[unknown],tokens=8)
        assert self.suggest(c2,r2)==l2[0] and self.suggest(c2,[]) is None
        l3=[{'action_type':'DISCARD','card_index':0}]
        c3,r3=mk(l3,[unknown],tokens=0,fire={k:5 for k in 'RYGWB'})
        assert self.suggest(c3,r3)==l3[0]