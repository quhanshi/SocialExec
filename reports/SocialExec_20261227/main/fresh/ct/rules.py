class Rules(Program):
    def _dist(self,a,b):
        return abs(a[0]-b[0])+abs(a[1]-b[1])

    def _start(self,view):
        rules=view.get("rules") or {}
        s=rules.get("start")
        if s is None:
            s=[2,2]
        return (int(s[0]),int(s[1]))

    def _can_accept(self,view):
        return bool(view.get("can_accept"))

    def _own_initial_utility(self,view):
        val=view.get("own_initial_utility")
        if val is not None:
            return val
        chips=tuple(view.get("own_initial_chips") or [])
        return self._utility(view,chips,view.get("own_goal"))

    def _valid_offer(self,offer,total):
        if not isinstance(offer,(list,tuple)):
            return False
        if len(offer)!=len(total):
            return False
        for i,v in enumerate(offer):
            if not isinstance(v,int) or isinstance(v,bool):
                return False
            if v<0 or v>total[i]:
                return False
        return True

    def _reachable_states(self,view,chips):
        board=view.get("board") or []
        H=len(board)
        W=len(board[0]) if H else 0
        start=self._start(view)
        n=len(chips)
        init=tuple(chips)
        stack=[(start[0],start[1],init)]
        seen={ (start[0],start[1],init) }
        states=[]
        cap=5000
        while stack and len(states)<cap:
            r,c,rem=stack.pop()
            states.append((r,c,rem))
            for dr,dc in ((1,0),(-1,0),(0,1),(0,-1)):
                nr=r+dr
                nc=c+dc
                if 0<=nr<H and 0<=nc<W:
                    col=board[nr][nc]
                    if 0<=col<n and rem[col]>0:
                        lst=list(rem)
                        lst[col]-=1
                        nrem=tuple(lst)
                        key=(nr,nc,nrem)
                        if key not in seen:
                            seen.add(key)
                            stack.append(key)
        return states

    def _utility(self,view,chips,goal):
        states=self._reachable_states(view,chips)
        start=self._start(view)
        gr=goal[0]
        gc=goal[1]
        base=abs(start[0]-gr)+abs(start[1]-gc)
        best=50*sum(chips)
        for r,c,rem in states:
            steps=base-(abs(r-gr)+abs(c-gc))
            val=100*steps+50*sum(rem)
            if r==gr and c==gc:
                val+=500
            if val>best:
                best=val
        return best

    def _all_goal_utilities(self,view,chips):
        board=view.get("board") or []
        H=len(board)
        W=len(board[0]) if H else 0
        start=self._start(view)
        states=self._reachable_states(view,chips)
        res=[]
        base_unused=50*sum(chips)
        for gr in range(H):
            for gc in range(W):
                base=abs(start[0]-gr)+abs(start[1]-gc)
                best=base_unused
                for r,c,rem in states:
                    steps=base-(abs(r-gr)+abs(c-gc))
                    val=100*steps+50*sum(rem)
                    if r==gr and c==gc:
                        val+=500
                    if val>best:
                        best=val
                res.append(best)
        return res

    def _enumerate_allocations(self,total):
        prod=1
        for t in total:
            prod*=t+1
        if prod<=800:
            res=[()]
            for t in total:
                new=[]
                for pre in res:
                    for v in range(t+1):
                        new.append(pre+(v,))
                res=new
            return res
        n=len(total)
        cand=[]
        cand.append(tuple(total))
        cand.append(tuple([0]*n))
        cand.append(tuple(t//2 for t in total))
        for i in range(n):
            v=list(total)
            v[i]=total[i]//2
            cand.append(tuple(v))
            v=list(total)
            v[i]=0
            cand.append(tuple(v))
            v=[0]*n
            v[i]=total[i]
            cand.append(tuple(v))
        for i in range(n):
            for j in range(i+1,n):
                v=list(total)
                v[i]=total[i]//2
                v[j]=total[j]//2
                cand.append(tuple(v))
        seen=set()
        out=[]
        for c in cand:
            if c not in seen:
                seen.add(c)
                out.append(c)
        return out

    def _history_adjust(self,view,history,y):
        if not history:
            return 0.0
        adj=0.0
        seat=view.get("seat")
        for item in history:
            if isinstance(item,(list,tuple)) and len(item)>=3 and isinstance(item[2],dict):
                ev=item[2]
                if ev.get("player")!=seat and ev.get("action")=="propose":
                    prev=ev.get("offer_for_actor")
                    if prev is None:
                        prev=ev.get("offer")
                    if isinstance(prev,(list,tuple)) and len(prev)==len(y):
                        ge=True
                        anyl=False
                        for i in range(len(y)):
                            if y[i]>prev[i]:
                                anyl=True
                            if y[i]<prev[i]:
                                ge=False
                        if ge:
                            adj+=0.1
                        elif not anyl:
                            adj-=0.05
        return adj

    def forecast(self,c,move):
        if not isinstance(move,dict):
            return None
        if move.get("action")!="propose":
            return None
        view=c.view
        total=list(view.get("total_chip_pool") or c.space.get("total_chip_pool"))
        offer=move.get("offer")
        if not self._valid_offer(offer,total):
            return 0.0
        x=tuple(offer)
        own_init=tuple(view.get("own_initial_chips") or [])
        if own_init and x==own_init:
            return 0.0
        can_accept=self._can_accept(view)
        inc=view.get("incoming_offer_for_me")
        if can_accept and inc is not None and self._valid_offer(inc,total):
            if x==tuple(inc):
                return 0.0
        opp_init=list(view.get("opponent_initial_chips") or [0]*len(total))
        if len(opp_init)!=len(total):
            opp_init=[0]*len(total)
        y=tuple(total[i]-x[i] for i in range(len(total)))
        board=view.get("board") or []
        start=self._start(view)
        key=(tuple(total),x,tuple(opp_init),tuple(tuple(row) for row in board),start)
        cache=getattr(self,"_fcache",None)
        if cache is None:
            cache={}
            self._fcache=cache
        if key in cache:
            return cache[key]
        u_y=self._all_goal_utilities(view,y)
        u_i=self._all_goal_utilities(view,tuple(opp_init))
        n=len(u_y)
        if n==0:
            p=0.5
        else:
            cnt=0
            for k in range(n):
                if u_y[k]>u_i[k]:
                    cnt+=1
            p=float(cnt)/float(n)
        p+=self._history_adjust(view,getattr(c,"history",()),y)
        if p<0.0:
            p=0.0
        if p>1.0:
            p=1.0
        if len(cache)>500:
            cache.clear()
        cache[key]=p
        return p

    def propose(self,c,limit=32):
        if limit is None:
            limit=32
        try:
            limit=int(limit)
        except Exception:
            limit=32
        if limit<=0:
            return []
        view=c.view
        total=list(view.get("total_chip_pool") or c.space.get("total_chip_pool"))
        own_init=tuple(view.get("own_initial_chips") or [])
        inc=view.get("incoming_offer_for_me")
        can_accept=self._can_accept(view)
        valid_inc=can_accept and inc is not None and self._valid_offer(inc,total)
        allocs=self._enumerate_allocations(total)
        extra=[tuple(total),tuple([0]*len(total))]
        if own_init and self._valid_offer(own_init,total):
            extra.append(own_init)
        if valid_inc:
            extra.append(tuple(inc))
        aset=set()
        for a in allocs+extra:
            if self._valid_offer(a,total):
                aset.add(tuple(a))
        filtered=[]
        for x in aset:
            if own_init and x==own_init:
                continue
            if valid_inc and x==tuple(inc):
                continue
            filtered.append(x)
        own_goal=view.get("own_goal")
        base_u=self._own_initial_utility(view)
        opp_init=list(view.get("opponent_initial_chips") or [0]*len(total))
        scored=[]
        for x in filtered:
            u=self._utility(view,x,own_goal)
            delta=u-base_u
            ysum=sum(total[i]-x[i] for i in range(len(total)))
            gen=ysum-sum(opp_init)
            scored.append((delta,gen,x))
        scored.sort(key=lambda t:(t[0],t[1],t[2]),reverse=True)
        by_gen=sorted(scored,key=lambda t:(t[1],t[0],t[2]),reverse=True)
        merged=[]
        seenx=set()
        for item in scored[:80]+by_gen[:20]:
            x=item[2]
            if x not in seenx:
                seenx.add(x)
                merged.append(item)
        prop_scores=[]
        for delta,gen,x in merged:
            act={"action":"propose","offer":[int(v) for v in x]}
            p=self.forecast(c,act)
            if p is None:
                p=0.0
            sc=p*delta-2.0
            prop_scores.append((sc,delta,p,x))
        prop_scores.sort(key=lambda t:(t[0],t[1],t[3]),reverse=True)
        if limit==1:
            if valid_inc:
                u=self._utility(view,tuple(inc),own_goal)
                if u-base_u>0:
                    return [{"action":"accept"}]
            if prop_scores and prop_scores[0][0]>-1.0:
                x=prop_scores[0][3]
                return [{"action":"propose","offer":[int(v) for v in x]}]
            return [{"action":"withdraw"}]
        actions=[{"action":"withdraw"}]
        if valid_inc:
            actions.append({"action":"accept"})
        for sc,delta,p,x in prop_scores:
            if len(actions)>=limit:
                break
            actions.append({"action":"propose","offer":[int(v) for v in x]})
        return actions[:limit]

    def _score_action(self,c,act):
        if not isinstance(act,dict):
            return -1.0e30
        view=c.view
        action=act.get("action")
        base_u=self._own_initial_utility(view)
        if action=="withdraw":
            return -1.0
        total=list(view.get("total_chip_pool") or c.space.get("total_chip_pool"))
        if action=="accept":
            if not self._can_accept(view):
                return -1.0e30
            inc=view.get("incoming_offer_for_me")
            if not self._valid_offer(inc,total):
                return -1.0e30
            u=self._utility(view,tuple(inc),view.get("own_goal"))
            return float(u-base_u)-1.0
        if action=="propose":
            offer=act.get("offer")
            if not self._valid_offer(offer,total):
                return -1.0e30
            x=tuple(offer)
            own_init=tuple(view.get("own_initial_chips") or [])
            if own_init and x==own_init:
                return -1.0
            can_accept=self._can_accept(view)
            inc=view.get("incoming_offer_for_me")
            if can_accept and inc is not None and self._valid_offer(inc,total) and x==tuple(inc):
                u=self._utility(view,x,view.get("own_goal"))
                return float(u-base_u)-1.0
            u=self._utility(view,x,view.get("own_goal"))
            delta=float(u-base_u)
            p=self.forecast(c,act)
            if p is None:
                p=0.0
            return p*delta-2.0
        return -1.0e30

    def _choose_from_rows(self,c,rows):
        if not rows:
            return {"action":"withdraw"}
        best=rows[0].get("action")
        best_sc=-1.0e30
        for row in rows:
            act=row.get("action")
            sc=self._score_action(c,act)
            if sc>best_sc:
                best_sc=sc
                best=act
        return best

    def suggest(self,c,rows):
        return self._choose_from_rows(c,rows)

    def fallback(self,c,rows):
        return self._choose_from_rows(c,rows)

    def check_candidate(self,view,move):
        if not isinstance(move,dict):
            return "action object missing"
        action=move.get("action")
        if action=="withdraw":
            return None
        if action=="accept":
            if not self._can_accept(view):
                return "accept is not allowed when can_accept is false"
            return None
        if action=="propose":
            total=view.get("total_chip_pool")
            if total is None:
                return "total_chip_pool missing"
            offer=move.get("offer")
            if not isinstance(offer,(list,tuple)):
                return "offer is missing or not a sequence"
            if len(offer)!=len(total):
                return "offer length does not match total_chip_pool"
            for i,v in enumerate(offer):
                if not isinstance(v,int) or isinstance(v,bool):
                    return "offer contains a non-integer at color "+str(i)
                if v<0 or v>total[i]:
                    return "offer outside total_chip_pool at color "+str(i)
            return None
        return "unknown action"
