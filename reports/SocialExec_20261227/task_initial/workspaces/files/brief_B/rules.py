class Rules(Program):
    def _actions(self,c,rows):
        out=[]
        for r in rows or []:
            a=r.get("action") if isinstance(r,dict) else None
            if a: out.append(a)
        if not out:
            sp=c.space if hasattr(c,"space") else None
            if isinstance(sp,list): out=[a for a in sp if isinstance(a,dict)]
            elif hasattr(c,"view"): out=list(c.view.get("legal_moves") or [])
        return out
    def _safe_play(self,v,a):
        if a.get("action_type")!="PLAY": return False
        i=a.get("card_index"); ks=v.get("own_card_knowledge") or []
        if i is None or i<0 or i>=len(ks): return False
        k=ks[i] or {}; fw=v.get("fireworks") or {}
        col=k.get("color"); rk=k.get("rank")
        pc=k.get("plausible_colors") or []; pr=k.get("plausible_ranks") or []
        if col is not None and rk is not None: return fw.get(col,0)==rk
        if rk is not None and pc: return all(fw.get(x,0)==rk for x in pc)
        if col is not None and len(pr)==1: return pr[0]==fw.get(col,0)
        if len(pr)==1 and pc: return all(fw.get(x,0)==pr[0] for x in pc)
        return False
    def _bad_play(self,v,a):
        if a.get("action_type")!="PLAY": return False
        i=a.get("card_index"); ks=v.get("own_card_knowledge") or []
        if i is None or i<0 or i>=len(ks): return False
        k=ks[i] or {}; fw=v.get("fireworks") or {}
        col=k.get("color"); rk=k.get("rank")
        pc=k.get("plausible_colors") or []; pr=k.get("plausible_ranks") or []
        if col is not None and rk is not None: return fw.get(col,0)!=rk
        if rk is not None and pc: return all(fw.get(x,0)!=rk for x in pc)
        if col is not None and pr: return all(x!=fw.get(col,0) for x in pr)
        return False
    def _safe_discard(self,v,a):
        if a.get("action_type")!="DISCARD": return False
        i=a.get("card_index"); ks=v.get("own_card_knowledge") or []
        if i is None or i<0 or i>=len(ks): return False
        k=ks[i] or {}; fw=v.get("fireworks") or {}
        col=k.get("color"); rk=k.get("rank")
        pr=k.get("plausible_ranks") or []; pc=k.get("plausible_colors") or []
        if col is not None:
            f=fw.get(col,0)
            if f>=5: return True
            if rk is not None and rk<f: return True
            if pr and all(x<f for x in pr): return True
            return False
        if rk is not None and pc: return all(fw.get(x,0)>rk for x in pc)
        return False
    def _hint_value(self,v,a):
        t=a.get("action_type")
        if t not in ("REVEAL_COLOR","REVEAL_RANK"): return 0
        hand=v.get("partner_hand") or []; pks=v.get("partner_card_knowledge") or []
        fw=v.get("fireworks") or {}; val=0
        if t=="REVEAL_COLOR":
            col=a.get("color")
            for i,card in enumerate(hand):
                if card.get("color")==col:
                    r=card.get("rank")
                    if r is not None and fw.get(col,0)==r:
                        known=i<len(pks) and pks[i].get("rank") is not None
                        val+=2 if known else 1
        else:
            rk=a.get("rank")
            for i,card in enumerate(hand):
                if card.get("rank")==rk:
                    col=card.get("color")
                    if col is not None and fw.get(col,0)==rk:
                        known=i<len(pks) and pks[i].get("color") is not None
                        val+=2 if known else 1
        return val
    def fallback(self,c,rows):
        acts=[r.get("action") for r in rows or [] if isinstance(r,dict) and r.get("action") is not None]
        if not acts: return None
        for a in acts:
            if a.get("action_type")!="PLAY": return a
        return acts[0]
    def suggest(self,c,rows):
        v=c.view; acts=self._actions(c,rows)
        if not acts: return None
        safe=[a for a in acts if self._safe_play(v,a)]
        if safe: return safe[0]
        if (v.get("information_tokens") or 0)>0:
            hints=[a for a in acts if self._hint_value(v,a)>0]
            if hints: return max(hints,key=lambda a:self._hint_value(v,a))
        disc=[a for a in acts if self._safe_discard(v,a)]
        if disc: return disc[0]
        if (v.get("information_tokens") or 0)>0:
            anyh=[a for a in acts if a.get("action_type") in ("REVEAL_COLOR","REVEAL_RANK")]
            if anyh: return anyh[0]
        anyd=[a for a in acts if a.get("action_type")=="DISCARD"]
        if anyd: return anyd[0]
        rem=[a for a in acts if not self._bad_play(v,a)] or acts
        rem_rows=[]
        for r in rows or []:
            a=r.get("action") if isinstance(r,dict) else None
            if a in rem: rem_rows.append(r)
        if not rem_rows: rem_rows=[{"action":a} for a in rem]
        return choose_fallback(self.fallback,c,rem_rows)
