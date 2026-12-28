class Rules(Program):
    def _kid(self,c,i):
        a=c.view.get('own_card_knowledge') or []
        return a[i] if isinstance(i,int) and 0<=i<len(a) else {}

    def _exact(self,k):
        col=k.get('color')
        rank=k.get('rank')
        pc=k.get('plausible_colors') or []
        pr=k.get('plausible_ranks') or []
        if col is None and len(pc)==1: col=pc[0]
        if rank is None and len(pr)==1: rank=pr[0]
        return col,rank

    def _play_safe(self,c,i):
        k=self._kid(c,i)
        col,rank=self._exact(k)
        fw=c.view.get('fireworks') or {}
        return col is not None and rank is not None and fw.get(col)==rank

    def _dead(self,c,i):
        k=self._kid(c,i)
        col,rank=self._exact(k)
        fw=c.view.get('fireworks') or {}
        if col is not None and rank is not None:
            return rank < fw.get(col,0)
        if rank is not None:
            cs=k.get('plausible_colors') or list(fw.keys())
            return bool(cs) and all(rank < fw.get(co,0) for co in cs)
        return False

    def _risk(self,c,i):
        k=self._kid(c,i)
        col,rank=self._exact(k)
        fw=c.view.get('fireworks') or {}
        colors=[col] if col is not None else (k.get('plausible_colors') or list(fw.keys()))
        ranks=[rank] if rank is not None else (k.get('plausible_ranks') or [0,1,2,3,4])
        total=len(colors)*len(ranks)
        if total==0: return 0.0
        good=0
        for co in colors:
            need=fw.get(co,0)
            for ra in ranks:
                if ra==need: good+=1
        return good/total

    def _hint_value(self,c,a):
        partner=c.view.get('partner_hand') or []
        fw=c.view.get('fireworks') or {}
        typ=a.get('action_type')
        if typ=='REVEAL_COLOR': val=a.get('color')
        else: val=a.get('rank')
        score=0
        for card in partner:
            if (typ=='REVEAL_COLOR' and card.get('color')==val) or (typ=='REVEAL_RANK' and card.get('rank')==val):
                col=card.get('color'); rank=card.get('rank')
                score += 50 if rank==fw.get(col,0) else 1
        return score

    def _score(self,c,row):
        a=row.get('action',row)
        typ=a.get('action_type')
        fw=c.view.get('fireworks') or {}
        life=c.view.get('life_tokens',0)
        if typ=='PLAY':
            i=a.get('card_index')
            if self._play_safe(c,i): return 10000
            if self._dead(c,i): return -500
            risk=self._risk(c,i)
            if life<=1: return -10000
            return int(1400*risk - 500)
        if typ=='DISCARD':
            i=a.get('card_index')
            if self._dead(c,i): return 800
            k=self._kid(c,i)
            col,rank=self._exact(k)
            if col is not None and rank is not None:
                if rank==fw.get(col,0): return -10000
                if rank>fw.get(col,0): return -500
            return 100
        if typ in ('REVEAL_COLOR','REVEAL_RANK'):
            if c.view.get('information_tokens',0)<=0: return -10000
            hv=self._hint_value(c,a)
            return 300+hv if hv>0 else -100
        return -100

    def suggest(self,c,rows):
        if not rows: return None
        best=None; bs=None
        for r in rows:
            s=self._score(c,r)
            if best is None or s>bs:
                best,bs=r,s
        if bs is not None and bs>=500:
            return best.get('action',best)
        remaining=[r for r in rows if self._score(c,r)>=max(0,bs-100)]
        if not remaining: remaining=[best]
        return choose_fallback(self.fallback,c,remaining)

    def fallback(self,c,rows):
        if not rows: return None
        r=rows[0]
        return r.get('action',r)

    def selftest(self):
        class C: pass
        c=C(); c.history=[]
        play0={'action_type':'PLAY','card_index':0}
        disc1={'action_type':'DISCARD','card_index':1}
        hint={'action_type':'REVEAL_COLOR','color':'R','target_offset':1}
        moves=[play0,disc1,hint]
        c.space=moves
        c.view={'fireworks':{'R':0,'Y':0,'G':0,'W':0,'B':0},'life_tokens':3,'information_tokens':8,'legal_moves':moves,'partner_hand':[{'color':'R','rank':0}],'own_card_knowledge':[{'color':'R','rank':0,'plausible_colors':['R'],'plausible_ranks':[0]},{'color':None,'rank':None,'plausible_colors':['R','Y','G','W','B'],'plausible_ranks':[0,1,2,3,4]}]}
        rows=[{'action':a} for a in moves]
        assert self.suggest(c,rows)==play0
        c.view['own_card_knowledge']=[{'color':None,'rank':None,'plausible_colors':['R','Y','G','W','B'],'plausible_ranks':[0,1,2,3,4]} for _ in range(2)]
        assert self.suggest(c,rows) in moves
        c.view['life_tokens']=1
        c.view['fireworks']['R']=1
        c.view['own_card_knowledge'][0]={'color':'R','rank':0,'plausible_colors':['R'],'plausible_ranks':[0]}
        c.view['own_card_knowledge'][1]={'color':'R','rank':0,'plausible_colors':['R'],'plausible_ranks':[0]}
        c.view['information_tokens']=0
        rows2=[{'action':play0},{'action':disc1}]
        c.space=[play0,disc1]
        c.view['legal_moves']=c.space
        assert self.suggest(c,rows2)==disc1
        assert self.suggest(c,[]) is None
        return True