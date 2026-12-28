class Rules(Program):
    def _sets(self,k):
        cs=k.get("plausible_colors")
        if not cs: cs=[k["color"]] if k.get("color") else []
        rs=k.get("plausible_ranks")
        if not rs: rs=[k["rank"]] if k.get("rank") is not None else []
        return list(cs),list(rs)

    def _safe(self,k,fw):
        cs,rs=self._sets(k)
        if not cs or not rs: return False
        for col in cs:
            for r in rs:
                if fw.get(col,-99)!=r: return False
        return True

    def _prob(self,k,fw):
        cs,rs=self._sets(k)
        if not cs or not rs: return 0.0
        ok=0
        for col in cs:
            for r in rs:
                if fw.get(col,-99)==r: ok+=1
        return ok/(len(cs)*len(rs))

    def _apply(self,k,card,is_color,attr):
        cs,rs=self._sets(k)
        c=k.get("color"); r=k.get("rank")
        if is_color:
            if card.get("color")==attr:
                c=attr; cs=[attr]
            else:
                cs=[x for x in cs if x!=attr]
                if c==attr: c=None
        else:
            if card.get("rank")==attr:
                r=attr; rs=[attr]
            else:
                rs=[x for x in rs if x!=attr]
                if r==attr: r=None
        return {"color":c,"rank":r,"plausible_colors":cs,"plausible_ranks":rs}

    def _hint_gain(self,v,a):
        hand=v.get("partner_hand") or []
        pk=v.get("partner_card_knowledge") or []
        fw=v.get("fireworks") or {}
        is_color=a.get("action_type")=="REVEAL_COLOR"
        attr=a.get("color") if is_color else a.get("rank")
        gain=0
        for i,card in enumerate(hand):
            if i>=len(pk): continue
            if card.get("rank")!=fw.get(card.get("color"),-99): continue
            k=pk[i]
            if self._safe(k,fw): continue
            nk=self._apply(k,card,is_color,attr)
            if self._safe(nk,fw): gain+=1
        return gain

    def _discard_cost(self,ownk,i,fw):
        if i<0 or i>=len(ownk): return 1e9
        k=ownk[i]
        p=self._prob(k,fw)
        if p==0: return i*0.001
        col=k.get("color")
        return p*100+(fw.get(col,0) if col else 0)+i*0.001

    def _actions(self,rows):
        out=[]
        for r in rows or []:
            if isinstance(r,dict):
                if "action" in r: out.append(r["action"])
                elif "action_type" in r: out.append(r)
        return out

    def fallback(self,c,rows):
        acts=self._actions(rows)
        return acts[0] if acts else None

    def suggest(self,c,rows):
        acts=self._actions(rows)
        if not acts: return None
        v=c.view
        fw=v.get("fireworks") or {}
        ownk=v.get("own_card_knowledge") or []
        life=v.get("life_tokens",3)
        safe=[]
        for a in acts:
            if a.get("action_type")=="PLAY":
                i=a.get("card_index")
                if isinstance(i,int) and 0<=i<len(ownk) and self._safe(ownk[i],fw):
                    col=ownk[i].get("color")
                    pr=10 if col and fw.get(col)==4 else 0
                    safe.append((pr,i,a))
        if safe:
            safe.sort(key=lambda x:(-x[0],x[1]))
            return safe[0][2]
        hints=[a for a in acts if a.get("action_type") in ("REVEAL_COLOR","REVEAL_RANK")]
        disc=[a for a in acts if a.get("action_type")=="DISCARD"]
        best_hint=None; best_gain=-1
        if hints and v.get("information_tokens",0)>0:
            for a in hints:
                g=self._hint_gain(v,a)
                if g>best_gain:
                    best_gain=g; best_hint=a
            if best_gain>0: return best_hint
            if best_hint is not None and (life<=1 or not disc): return best_hint
        if disc:
            best=None; bestc=1e18
            for a in disc:
                i=a.get("card_index")
                cost=self._discard_cost(ownk,i,fw)
                if cost<bestc:
                    bestc=cost; best=a
            if best is not None: return best
        plays=[a for a in acts if a.get("action_type")=="PLAY"]
        if plays:
            best=None; bestp=-1.0
            for a in plays:
                i=a.get("card_index")
                p=self._prob(ownk[i],fw) if isinstance(i,int) and 0<=i<len(ownk) else 0.0
                if p>bestp:
                    bestp=p; best=a
            return best
        return choose_fallback(self.fallback,c,rows)
