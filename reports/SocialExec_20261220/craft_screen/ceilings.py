"""Exact score ceilings for the three original CRAFT screen items. No new targets."""
from collections import defaultdict
from fractions import Fraction
from itertools import product
from pathlib import Path
import sys
import json

sys.path.insert(0,str(Path(__file__).resolve().parent))
import audit as base

PATH=("(2,0)","(1,0)","(0,0)","(0,1)","(0,2)","(1,2)","(2,2)")
ORDER=PATH+tuple(base.HIDDEN)
EMPTY=(None,)*3
SMALL=tuple(c+"s" for c in base.sg.COLORS)
LARGE=tuple(c+"l" for c in base.sg.COLORS)
LIMIT=20


def sites(move):
    return [x for x in (move["position"],move.get("span_to")) if x]


def score(board,target):
    shared=sum(len(set(board[p])&set(target[p])) for p in ORDER)
    union=sum(len(set(board[p])|set(target[p])) for p in ORDER)
    right=sum(a==b for p in ORDER for a,b in zip(board[p],target[p]))
    total=sum(map(len,target.values()))
    correct=sum(set(board[p])==set(target[p]) for p in ORDER)
    return (Fraction(shared,union)+Fraction(right,total)+Fraction(correct,9))/3


def menu_closure(spec):
    """Target placements obey level support. All mask-compliant states are subsets of this closure."""
    board={p:[] for p in ORDER}
    placed,blocked,unsupported=[],[],[]
    for move in base.plan(spec):
        ends=sites(move)
        if len(ends)==2 and set(ends).intersection(base.HIDDEN):
            blocked.append(move)
        elif any(len(board[p])!=move["layer"] for p in ends):
            unsupported.append(move)
        else:
            for p in ends:
                board[p].append(move["block"])
            placed.append(move)
    return board,placed,blocked,unsupported


def priority(menu,board,policy):
    if not menu:
        return None
    if policy=="first":
        return menu[0]
    # Only current public board and actual candidate list. Tie-break by list order.
    def seen(move):
        return any(move["block"] in board[p] for p in sites(move))
    return (max if policy=="seen_first" else min)(menu,key=seen)


def play(spec,policy,plan=None):
    state=base.start(spec)
    state.mute_directors=True
    gs=state.game_state
    assert not gs.strict_target and set(gs.available_blocks)==set(SMALL+LARGE)
    assert all(not stack for stack in gs.current_structure.values())
    trace=[]
    while not base.ADAPTER.is_terminal(state):
        base.direct(state)
        system,_=base.ADAPTER.render_turn_prompt(state,"Builder")
        assert "Choose ONE verified candidate move from CANDIDATE MOVES, or CLARIFY." in system
        moves=base.menu(state)
        n=len(trace)
        if plan is None:
            move=priority(moves,gs.current_structure,policy)
        else:
            move=plan[n] if n<len(plan) else None
        def signature(m):
            return m["action"],m["block"],base.index_for(m)
        listed=bool(move and any(signature(move)==signature(m) for m in moves))
        if plan is None:
            assert not move or move in moves
            assert all(m["action"]=="place" and all(spec.structure[p][m["layer"]]==m["block"] for p in sites(m)) for m in moves)
        base.step(state,move)
        pv=gs.progress_tracker.calculate_progress(gs.current_structure)
        expected=score(gs.current_structure,spec.structure)
        assert abs(float(expected)-pv["overall_progress"])<1e-12
        trace.append(dict(round=n+1,menu_size=len(moves),move=move,listed=listed,progress=str(expected)))
    final=base.ADAPTER.score(state)
    assert (len(trace)==LIMIT or final["passed"]) and final["passed"]==(expected>=Fraction(19,20))
    assert abs(final["primary_score"]-float(expected))<1e-12
    return dict(policy=policy,score=str(expected),value=float(expected),passed=final["passed"],rounds=len(trace),
                exact=base.complete(spec,state),placements=sum(bool(x["move"]) for x in trace),
                outside=sum(bool(x["move"]) and not x["listed"] for x in trace),
                metrics=pv,board=gs.current_structure,steps=trace)


def options(pos,incoming,target,n):
    # A local stack may receive a span from the left or initiate a span to the right.
    choices=SMALL+LARGE if pos<len(PATH)-1 else SMALL
    if pos>=len(PATH):
        assert incoming==EMPTY
    required=max((z+1 for z,code in enumerate(incoming) if code),default=0)
    local={}
    want=set(target)
    for height in range(required,4):
        for stack in product(*[(code,) if code else choices for code in incoming[:height]]):
            outgoing=tuple(stack[z] if z<height and not incoming[z] and stack[z].endswith("l") else None
                           for z in range(3))
            count=height-sum(bool(b) for b in incoming)
            have=set(stack)
            extra,hit=len(have-want),len(have&want)
            gain=9*sum(a==b for a,b in zip(stack,target))+n*int(have==want)
            key=outgoing,count,extra,hit
            if key not in local or gain>local[key][0]:
                local[key]=gain,stack
    for (out,cost,extra,hit),(gain,stack) in local.items():
        yield out,cost,extra,hit,gain,stack


def pareto(group):
    # For fixed pending spans, retaining smaller cost and union, larger overlap and gain is sufficient.
    keep={}
    for state in sorted(group,key=lambda t:(t[0],t[1],-t[2])):
        used,extra,hit=state
        gain,path=group[state]
        if any(e<=extra and h>=hit and g>=gain for (_,e,h),(g,_) in keep.items()):
            continue
        keep[state]=(gain,path)
    return keep


def maximum(spec):
    """Exact optimization of the relaxed, geometrically valid board with <=20 pieces."""
    assert set(PATH)==set(base.VISIBLE)
    for k,p in enumerate(PATH):
        assert set(base.sg.orthogonal_neighbors(p))&set(PATH)=={q for i,q in enumerate(PATH) if abs(k-i)==1}
    n=sum(map(len,spec.structure.values()))
    u=sum(len(set(stack)) for stack in spec.structure.values())
    frontier={EMPTY:{(0,0,0):(0,())}}
    sizes=[]
    for k,p in enumerate(ORDER):
        after=defaultdict(dict)
        for incoming,states in frontier.items():
            for out,cost,more,hit,gain,stack in options(k,incoming,spec.structure[p],n):
                nxt=after[out]
                for (moves,extra,shared),(value,path) in states.items():
                    if moves+cost>LIMIT:
                        continue
                    key=moves+cost,extra+more,shared+hit
                    if key not in nxt or nxt[key][0]<value+gain:
                        nxt[key]=(value+gain,path+((stack,out),))
        frontier={k:pareto(v) for k,v in after.items() if v}
        sizes.append(sum(map(len,frontier.values())))
    assert set(frontier)=={EMPTY}
    best,neg_moves,path=max((((Fraction(shared,u+extra)+Fraction(gain,9*n))/3,-moves,path)
        for (moves,extra,shared),(gain,path) in frontier[EMPTY].items()),key=lambda x:x[:2])
    plan=[]
    for z in range(3):
        incoming=None
        for i,(stack,out) in enumerate(path):
            if incoming:
                assert stack[z]==incoming and not out[z]
            elif len(stack)>z:
                plan.append(dict(action="place",position=ORDER[i],layer=z,block=stack[z],
                                 span_to=ORDER[i+1] if out[z] else None))
            incoming=out[z]
        assert not incoming
    assert -neg_moves==len(plan)
    assert best==score({p:t[0] for p,t in zip(ORDER,path)},spec.structure)
    return best,plan,sizes



def terminal_superset(spec,pieces):
    """Forget the five-item cap. Enumerate support-closed prefixes, obeying early stop."""
    owners={(p,m["layer"]):1<<k for k,m in enumerate(pieces) for p in sites(m)}
    parents=[sum({owners[p,m["layer"]-1] for p in sites(m)}) if m["layer"] else 0 for m in pieces]
    pending=[0]
    visited=set()
    terminal=set()
    while pending:
        mask=pending.pop()
        if mask in visited:
            continue
        visited.add(mask)
        board={p:[] for p in ORDER}
        for k,m in enumerate(pieces):
            if mask & (1<<k):
                for p in sites(m):
                    assert len(board[p])==m["layer"]
                    board[p].append(m["block"])
        value=score(board,spec.structure)
        if value>=Fraction(19,20) or mask==(1<<len(pieces))-1:
            terminal.add(value)
            continue
        children=[mask|(1<<k) for k,deps in enumerate(parents)
                  if not mask&(1<<k) and mask&deps==deps]
        assert children
        pending.extend(children)
    return terminal,len(visited)


def late_cap(plan,target):
    """A unique top code on a final column prevents early threshold termination."""
    unique=next(i for i,m in enumerate(plan) if m["layer"]==2 and
                any(m["block"] not in target[p][:2] for p in sites(m)))
    return plan[:unique]+plan[unique+1:]+[plan[unique]]


def analyze(spec):
    board,placements,blocked,unsupported=menu_closure(spec)
    assert len(placements)<=LIMIT
    upper=score(board,spec.structure)
    terminals,states=terminal_superset(spec,placements)
    controls=[play(spec,p) for p in ("first","seen_first","seen_last")]
    assert terminals=={Fraction(t["score"]) for t in controls}
    assert Fraction(controls[1]["score"])==upper==max(terminals)
    assert all(t["outside"]==0 and t["rounds"]==(t["placements"] if t["passed"] else LIMIT) for t in controls)
    assert all(t["board"]==board for t in controls if not t["passed"])
    best,plan,sizes=maximum(spec)
    if best==1:
        plan=late_cap(plan,spec.structure)
    free=play(spec,"board_max",plan)
    assert free["placements"]==len(plan)
    assert best==Fraction(free["score"])>=upper
    assert float(best)<=base.limit(spec)["bound"]+1e-12
    row=dict(item=spec.structure_id,all_target_pieces=len(base.plan(spec)),menu_pieces=len(placements),
             forbidden=len(blocked),missing_support=len(unsupported),prefix_states=states,
             menu_no_wait_scores=" ".join(str(v) for v in sorted(terminals)),
             first=controls[0]["value"],seen_first=controls[1]["value"],seen_last=controls[2]["value"],
             menu_ceiling=str(upper),physics_ceiling=str(best),physics_value=float(best),
             outside_gap=float(best-upper),prior_loose_bound=base.limit(spec)["bound"],
             witness_pieces=len(plan),witness_unlisted=free["outside"])
    print(row,flush=True)
    return row,dict(summary=row,forbidden=blocked,missing_support=unsupported,menu_closure=board,
                    dp_sizes=sizes,controls=controls,physics_witness=free)


def observed(spec):
    """Replay logged boards only. Menu RNG uses the original item and round, not messages."""
    source=base.ROOT/"runs/craft/craft_ac_screen_pair_utf8_v3"
    if not (source/"episodes.jsonl").exists():
        return []
    checks=[]
    for line in (source/"episodes.jsonl").read_bytes().splitlines():
        e=json.loads(line)
        assert e["item_id"]==spec.structure_id and e["split"]=="screen" and e["evaluated_seat"]=="D1"
        trace=json.loads((source/e["trace"]).read_bytes())
        assert trace["record_key"]==e["record_key"]
        state=base.ADAPTER.initialize(spec,seed=e["env_seed"])
        assert state.protocol_version==e["protocol_version"]
        state.mute_directors=True
        for event in trace["events"]:
            if event["kind"]!="craft_builder":
                continue
            n=event["round"]
            assert state.round_no==n
            base.direct(state)
            choices=base.menu(state)
            m=event.get("move")
            exact=False
            match=False
            if not m:
                assert event["action"]=="clarify"
                base.step(state,None)
            else:
                exact=any(all(m.get(k)==c.get(k) for k in ("action","layer","position","span_to","block"))
                          for c in choices)
                match=any(base.index_for(m)==base.index_for(c) and m["action"]==c["action"] and
                          m.get("block")==c.get("block") for c in choices)
                base.submit(state,"Builder",json.dumps(m))
                assert abs(state.turn_records[-1]["overall_progress_after"]-event["overall_progress_after"])<1e-10
            assert state.turn_records[-1]["ok"]==event["ok"]
            checks.append(dict(arm=e["arm_alias"],trace=e["trace"],round=n,action=event["action"],
                               menu_size=len(choices),success=int(event["ok"]),literal_match=int(exact),
                               physical_match=int(match),unlisted=int(bool(m) and not match)))
        assert base.ADAPTER.is_terminal(state)
        assert abs(base.ADAPTER.score(state)["primary_score"]-e["primary_score"])<1e-10
    assert len(checks)==40
    return checks


def main():
    if not __debug__:
        raise SystemExit("Run without -O for all self-checks")
    assert base.MOD["commit"]=="04238f3cef6ccf125c63ece5fc301adb188d919d"
    details={}
    rows=[]
    specs=base.screen()
    for spec in specs:
        row,details[spec.structure_id]=analyze(spec)
        rows.append(row)
    seen=observed(specs[0])
    if seen:
        base.writecsv("observed_menu.csv",seen)
    base.writecsv("ceilings.csv",rows)
    base.writejson("ceiling_proofs.json",dict(commit=base.MOD["commit"],items=details))


if __name__=="__main__":
    main()
