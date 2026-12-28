class Rules(Program):
    def _legal(self,c):
        v=c.view
        lm=v.get("legal_moves") if isinstance(v,dict) else None
        if not lm and hasattr(c,"space"):
            sp=c.space
            if isinstance(sp,list): lm=sp
            elif isinstance(sp,dict): lm=sp.get("legal_moves") or sp.get("actions")
        return lm or []

    def _cols(self,k):
        if k.get("color"): return [k["color"]]
        return k.get("plausible_colors") or ["R","Y","G","W","B"]

    def _rks(self,k):
        r=k.get("rank")
        if r is not None: return [r]
        return k.get("plausible_ranks") or [0,1,2,3,4]

    def _safe_combo(self,cols,ranks,fw):
        if not cols or not ranks: return False
        for col in cols:
            f=fw.get(col,0)
            for r in ranks:
                if r!=f: return False
        return True

    def _safe_k(self,k,fw):
        return self._safe_combo(self._cols(k),self._rks(k),fw)

    def _safe_idx(self,c,idx):
        own=c.view.get("own_card_knowledge") or []
        if idx is None or idx<0 or idx>=len(own): return False
        return self._safe_k(own[idx],c.view.get("fireworks",{}))

    def _safe_discard_idx(self,c,idx):
        own=c.view.get("own_card_knowledge") or []
        if idx is None or idx<0 or idx>=len(own): return False
        k=own[idx]; fw=c.view.get("fireworks",{})
        cols=self._cols(k); ranks=self._rks(k)
        if not cols or not ranks: return False
        for col in cols:
            f=fw.get(col,0)
            for r in ranks:
                if not (r < f): return False
        return True

    def _hint_useful(self,c,act):
        v=c.view; hand=v.get("partner_hand") or []; kn=v.get("partner_card_knowledge") or []
        fw=v.get("fireworks",{}); typ=act.get("action_type")
        for i,card in enumerate(hand):
            if typ=="REVEAL_COLOR": match=card.get("color")==act.get("color")
            elif typ=="REVEAL_RANK": match=card.get("rank")==act.get("rank")
            else: continue
            if not match: continue
            k=kn[i] if i<len(kn) else {}
            if self._safe_k(k,fw): continue
            cols=self._cols(k); ranks=self._rks(k)
            if typ=="REVEAL_COLOR": cols=[act.get("color")]
            else: ranks=[act.get("rank")]
            if self._safe_combo(cols,ranks,fw): return True
        return False

    def suggest(self,c,rows):
        legal=self._legal(c)
        rowlist=[]
        if rows:
            for r in rows:
                if isinstance(r,dict) and "action" in r: rowlist.append(r)
                elif isinstance(r,dict) and "action_type" in r: rowlist.append({"action":r})
        if not rowlist: rowlist=[{"action":a} for a in legal]
        acts=[r["action"] for r in rowlist]
        v=c.view; tokens=v.get("information_tokens",0); lives=v.get("life_tokens",3)
        for a in acts:
            if a.get("action_type")=="PLAY" and self._safe_idx(c,a.get("card_index")):
                return a
        if tokens>0:
            for a in acts:
                if a.get("action_type") in ("REVEAL_COLOR","REVEAL_RANK") and self._hint_useful(c,a):
                    return a
        if tokens<8:
            for a in acts:
                if a.get("action_type")=="DISCARD" and self._safe_discard_idx(c,a.get("card_index")):
                    return a
        nonplay=[r for r in rowlist if r["action"].get("action_type")!="PLAY"]
        if lives<=1 and nonplay:
            remaining=nonplay
        else:
            discs=[r for r in rowlist if r["action"].get("action_type")=="DISCARD" and tokens<8]
            hints=[r for r in rowlist if r["action"].get("action_type") in ("REVEAL_COLOR","REVEAL_RANK")]
            if discs: remaining=discs
            elif hints and tokens>0: remaining=hints
            else: remaining=rowlist
        return choose_fallback(self.fallback,c,remaining)

    def fallback(self,c,rows):
        if not rows: return None
        r=rows[0]
        return r.get("action") if isinstance(r,dict) and "action" in r else r

    def selftest(self):
        def mk(own,partner,fw,tokens,lives,laws):
            c=type("C",(),{})()
            kn=[]
            for _ in partner:
                kn.append({"color":None,"rank":None,"plausible_colors":["R","Y","G","W","B"],"plausible_ranks":[0,1,2,3,4]})
            c.view={"fireworks":fw,"information_tokens":tokens,"life_tokens":lives,"legal_moves":laws,"own_card_knowledge":own,"partner_hand":partner,"partner_card_knowledge":kn,"deck_size":10,"discard_pile":[],"people":["P0","P1"],"rank_copies":[3,2,2,2,1],"round":1,"seat":"P0"}
            c.history=[]; c.space={"legal_moves":laws}
            return c
        def rows(laws): return [{"action":a} for a in laws]
        U={"color":None,"rank":None,"plausible_colors":["R","Y","G","W","B"],"plausible_ranks":[0,1,2,3,4]}
        fw={"R":0,"Y":0,"G":0,"W":0,"B":0}
        play0={"action_type":"PLAY","card_index":0}
        disc0={"action_type":"DISCARD","card_index":0}
        hr0={"action_type":"REVEAL_RANK","rank":0,"target_offset":1}
        hcR={"action_type":"REVEAL_COLOR","color":"R","target_offset":1}
        own=[{"color":"R","rank":0,"plausible_colors":["R"],"plausible_ranks":[0]}]+[dict(U) for _ in range(4)]
        laws=[play0,disc0,hr0]
        c=mk(own,[{"color":"R","rank":0}],fw,5,3,laws)
        assert self.suggest(c,rows(laws))==play0
        own=[dict(U) for _ in range(5)]
        c=mk(own,[{"color":"R","rank":0}],fw,5,3,laws)
        assert self.suggest(c,rows(laws))==hr0
        laws2=[play0,disc0]
        c=mk(own,[{"color":"R","rank":0}],fw,5,1,laws2)
        assert self.suggest(c,rows(laws2))==disc0
        laws3=[play0,hcR]
        c=mk(own,[{"color":"R","rank":1}],fw,8,3,laws3)
        assert self.suggest(c,rows(laws3))==hcR
        laws4=[play0]
        c=mk(own,[{"color":"R","rank":0}],fw,5,1,laws4)
        assert self.suggest(c,rows(laws4))==play0
        return True
