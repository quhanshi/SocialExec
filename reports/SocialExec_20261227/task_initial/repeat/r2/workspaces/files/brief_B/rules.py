class Rules(Program):
    def _act(self,row):
        if isinstance(row,dict) and "action" in row:
            return row["action"]
        return row

    def _poss(self,k):
        if not isinstance(k,dict):
            return ["R","Y","G","W","B"],[0,1,2,3,4]
        col=k.get("color")
        colors=[col] if col else (k.get("plausible_colors") or ["R","Y","G","W","B"])
        rank=k.get("rank")
        ranks=[rank] if rank is not None else (k.get("plausible_ranks") or [0,1,2,3,4])
        return colors,ranks

    def _safe_play(self,k,fw):
        colors,ranks=self._poss(k)
        if not colors or not ranks: return False
        for col in colors:
            for rank in ranks:
                if rank != fw.get(col,0): return False
        return True

    def _play_ratio(self,k,fw):
        colors,ranks=self._poss(k)
        total=len(colors)*len(ranks)
        if total==0: return 0.0
        good=sum(1 for col in colors for rank in ranks if rank==fw.get(col,0))
        return good/total

    def _discard_risk(self,k,fw):
        colors,ranks=self._poss(k)
        total=len(colors)*len(ranks)
        if total==0: return 1.0
        bad=sum(1 for col in colors for rank in ranks if fw.get(col,0)<5 and rank>=fw.get(col,0))
        return bad/total

    def _hint_value(self,a,partner,pknow,fw):
        t=a.get("action_type")
        if t=="REVEAL_COLOR":
            attr="color"; val=a.get("color")
        elif t=="REVEAL_RANK":
            attr="rank"; val=a.get("rank")
        else:
            return 0.0
        value=0.0; total=0
        pknow=pknow or []
        for i,card in enumerate(partner or []):
            if not isinstance(card,dict): continue
            if card.get(attr)!=val: continue
            total+=1
            if card.get("rank")==fw.get(card.get("color"),0):
                k=pknow[i] if i<len(pknow) and isinstance(pknow[i],dict) else {}
                if k.get(attr) is None:
                    value+=2
                    other="rank" if attr=="color" else "color"
                    if k.get(other) is not None: value+=3
        return value+total*0.1

    def _score(self,a,fw,own,partner,pknow,tokens):
        t=a.get("action_type")
        if t=="PLAY":
            idx=a.get("card_index",0)
            k=own[idx] if 0<=idx<len(own) else {}
            if self._safe_play(k,fw): return (1000,-idx)
            return (50*self._play_ratio(k,fw),-idx)
        if t=="DISCARD":
            idx=a.get("card_index",0)
            k=own[idx] if 0<=idx<len(own) else {}
            risk=self._discard_risk(k,fw)
            if risk==0: return (500,-idx)
            return (100*(1-risk),-idx)
        if t in ("REVEAL_COLOR","REVEAL_RANK"):
            if tokens<=0: return (-1,0)
            return (300+self._hint_value(a,partner,pknow,fw),0)
        return (0,0)

    def suggest(self,c,rows):
        if not rows: return None
        view=c.view
        fw=view.get("fireworks",{})
        own=view.get("own_card_knowledge",[])
        partner=view.get("partner_hand",[])
        pknow=view.get("partner_card_knowledge",[])
        tokens=view.get("information_tokens",0)
        scored=[]
        for row in rows:
            a=self._act(row)
            if not isinstance(a,dict): continue
            scored.append((self._score(a,fw,own,partner,pknow,tokens),row,a))
        if not scored: return None
        best=max(s[0] for s in scored)
        cand=[(row,a) for score,row,a in scored if score==best]
        if len(cand)==1: return cand[0][1]
        return choose_fallback(self.fallback,c,[row for row,a in cand])

    def fallback(self,c,rows):
        if not rows: return None
        return self._act(rows[0])
