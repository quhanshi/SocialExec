"""Screen-only CRAFT offline tests. No model, network, Docker or mutation of benchmark assets."""
from collections import Counter, defaultdict
from copy import deepcopy
import csv
from dataclasses import replace
import hashlib
import json
from pathlib import Path
import itertools
import sys

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
sys.path.insert(0,str(ROOT/"src"))
from socialrsi.adapters.benchmarks.craft import CraftAdapter
from socialrsi.adapters.benchmarks.craft.splits import CraftStructureSpec
from socialrsi.adapters.benchmarks.craft.upstream import load_upstream_modules
MOD=load_upstream_modules()
import structure_generator_v2 as sg

IDS=("structure_008","structure_013","structure_020")
FACES={"D1":("(0,0)","(1,0)","(2,0)"),"D2":("(0,0)","(0,1)","(0,2)"),
       "D3":("(0,2)","(1,2)","(2,2)")}
DIRECTORS=tuple(FACES)
ALL=tuple(sg.ALL_COORDS)
HIDDEN=("(1,1)","(2,1)")
VISIBLE=tuple(p for p in ALL if p not in HIDDEN)
assert set.union(*(set(v) for v in FACES.values()))==set(VISIBLE)
ADAPTER=CraftAdapter()



def screen_rows(file,field):
    # Only buffer 3 whitelisted JSON objects after their ID. Do not load the combined corpus.
    with file.open("r",encoding="utf-8-sig") as src:
        for line in src:
            token=line.strip().rstrip(",")
            if token not in {f'"{field}": "{id0}"' for id0 in IDS}:
                continue
            depth=len(line)-len(line.lstrip())-2
            lines=["{",line]
            for row in src:
                lines.append(row)
                if row.startswith(" "*depth+"}"):
                    break
            yield json.loads("".join(lines).strip().rstrip(","))


def screen():
    splits=ROOT/"resources/benchmarks/craft/splits_v1.json"
    info={row["structure_id"]:row for row in screen_rows(splits,"structure_id")}
    assert set(info)==set(IDS) and all(x["split"]=="screen" for x in info.values())
    raw=screen_rows(ROOT/"external/CRAFT/data/structures_dataset_20.json","id")
    specs=[]
    for x in raw:
        sid=x["id"]
        assert x["complexity"]==info[sid]["complexity"]
        spans={int(l):[tuple(ab) for ab in v] for l,v in x["spans"].items()}
        specs.append(CraftStructureSpec(sid,info[sid]["structure_index"],x["complexity"],
                     "screen",x["structure"],spans,x["director_views"],x.get("metadata",{})))
    assert tuple(s.structure_id for s in specs)==IDS
    return specs


def digest(x):
    return hashlib.sha256(json.dumps(x,sort_keys=True).encode()).hexdigest()


def topology(spans):
    return {(l,*sorted(pair)) for l,pairs in spans.items() for pair in pairs}


def codes(s):
    return {(p,l):b for p,stack in s.items() for l,b in enumerate(stack)}


def valid(s,spans):
    ok,errors=sg.validate_structure(s,spans,strict=True)
    assert ok,errors
    paired=Counter((p,z) for z in spans for ab in spans[z] for p in ab)
    assert paired==Counter(k for k,b in codes(s).items() if b.endswith("l"))
    assert all(a in sg.orthogonal_neighbors(b) and s[a][z]==s[b][z]
               for z,pairs in spans.items() for a,b in pairs)


def view(spec):
    valid(spec.structure,spec.spans)
    return sg.get_director_views(spec.structure,spec.spans)


def alter(spec,s,spans):
    valid(s,spans)
    return replace(spec,structure=s,spans=spans,director_views=sg.get_director_views(s,spans),metadata={})


def fixed_face(spec):
    # In a three-cell row there can only be one wholly visible domino.
    s={p:[] for p in ALL}
    spans={l:[] for l in range(3)}
    colors={v:k for k,v in sg.COLOR_NAMES.items()}
    v=view(spec)
    for z in range(3):
        known={}
        for d,positions in FACES.items():
            row=v[d][f"row_{z}"]
            for p,x in zip(positions,row,strict=True):
                assert x["color"]!="none" and known.setdefault(p,colors[x["color"]])==colors[x["color"]]
            big=[p for p,x in zip(positions,row,strict=True) if x["size"]==2]
            if big:
                a,b=big
                assert a in sg.orthogonal_neighbors(b) and known[a]==known[b]
                spans[z].append((a,b))
        for p in VISIBLE:
            s[p].append(known[p]+("l" if any(p in pair for pair in spans[z]) else "s"))
    proxy=alter(spec,s,spans)
    assert view(proxy)==v
    return proxy


def compatible_layers(proxy,z,occupied):
    # All visible-visible grid edges share a Director, so the remaining unmatched
    # visible cells are small or paired to a hidden endpoint. Enumerate hidden ones first.
    static={p:proxy.structure[p][z] for p in VISIBLE}
    def visit(remaining,layer,pairs):
        if not remaining:
            yield dict(layer),tuple(pairs)
            return
        a=remaining[0]
        for color in sg.COLORS:
            yield from visit(remaining[1:],{**layer,a:color+"s"},pairs)
        for b in sg.orthogonal_neighbors(a):
            if b in remaining[1:]:
                options=sg.COLORS
            elif b in VISIBLE and layer[b].endswith("s"):
                options=[layer[b][0]]
            else:
                continue
            for color in options:
                yield from visit(tuple(p for p in remaining[1:] if p!=b),
                    {**layer,a:color+"l",b:color+"l"},pairs+[(a,b)])
    target=view(proxy)
    results=[]
    for layer,spans in visit(occupied,static,list(proxy.spans[z])):
        # Verify the entire row by projecting it onto one plane in the original renderer.
        rows=sg.get_director_views({p:[b] for p,b in layer.items()},{0:spans})
        assert all(rows[d]["row_0"]==target[d][f"row_{z}"] for d in DIRECTORS)
        results.append((layer,spans))
    return results


def enumerate_joint(spec):
    proxy=fixed_face(spec)
    assert all(any(a in f and b in f for f in FACES.values()) for a in VISIBLE
               for b in sg.orthogonal_neighbors(a) if b in VISIBLE)
    cache={}
    original=codes(spec.structure)
    original_pairs=topology(spec.spans)
    counts=Counter()
    matched=None
    distance_fixed=100
    fields=defaultdict(set)
    nearest=100
    unique=set()
    for heights in itertools.product(range(3),repeat=2):
        options=[]
        for z in range(3):
            mask=tuple(p for p,h in zip(HIDDEN,heights) if h>z)
            if (z,mask) not in cache:
                cache[z,mask]=compatible_layers(proxy,z,mask)
            options.append(cache[z,mask])
        for combo in itertools.product(*options):
            board={(p,z):b for z,(layer,_) in enumerate(combo) for p,b in layer.items()}
            spans={z:v for z,(_,v) in enumerate(combo)}
            edges=topology(spans)
            key=(tuple(sorted(board.items())),tuple(sorted(edges)))
            # Hashable signature ignores pair orientation or redundant listing order.
            assert key not in unique
            unique.add(key)
            dist=sum(original.get(k)!=board.get(k) for k in original.keys() | board.keys())
            endpoints={(p,l):q for l,a,b in edges for p,q in ((a,b),(b,a))}
            for p in ALL:
                for z in range(3):
                    key=p,z
                    fields[key].add((board.get(key,"-"),endpoints.get(key,"-")))
            counts["joint"]+=1
            if dist or edges!=original_pairs:
                nearest=min(nearest,dist)
            else:
                counts["original"]+=1
            if heights==tuple(len(spec.structure[p]) for p in HIDDEN):
                counts["fixed_heights"]+=1
                if all(len(spans[l])==len(spec.spans[l]) for l in range(3)):
                    counts["fixed_counts"]+=1
                    if (dist or edges!=original_pairs) and dist<distance_fixed:
                        distance_fixed=dist
                        matched=alter(spec,{p:[board[p,z] for z in range(3) if (p,z) in board] for p in ALL},
                                      {z:list(ab) for z,ab in spans.items()})
            if not any(a in HIDDEN or b in HIDDEN for _,a,b in edges):
                counts["allowed_spans"]+=1
                counts["allowed_under20"]+=len(board)-len(edges)<=20
    assert counts["original"]==1
    assert matched and view(matched)==view(spec)
    statuses=[]
    for (p,z),opts in fields.items():
        status="unique" if len(opts)==1 else "hidden" if p in HIDDEN else "size_or_span"
        statuses.append(dict(item=spec.structure_id,cell=p,layer=z,status=status,
             target=original.get((p,z),"-"),encodings=" ".join(sorted({b for b,q in opts})),
             partners=" ".join(sorted({q for b,q in opts})),possibilities=len(opts)))
    counts.update({"ambiguous_"+k:sum(r["status"]==k for r in statuses) for k in ("hidden","size_or_span")})
    return {**counts,"nearest":nearest,"nearest_fixed":distance_fixed},matched,statuses


def witness(spec):
    s,sp=deepcopy(spec.structure),deepcopy(spec.spans)
    for p in HIDDEN:
        for z,b in enumerate(s[p]):
            if b.endswith("s"):
                s[p][z]=("rs" if b!="rs" else "bs")
                return alter(spec,s,sp)
    for z,pairs in sp.items():
        for a,b in pairs:
            if a in HIDDEN or b in HIDDEN:
                pairs.remove((a,b))
                s[a][z]=s[b][z]=s[a][z][0]+"s"
                return alter(spec,s,sp)
    raise AssertionError("No witness for this input")


def limit(spec):
    s=spec.structure
    hidden=[p for p in HIDDEN if any(b.endswith("l") for b in s[p])]
    invalid=sum(b.endswith("l") for p in hidden for b in s[p])
    total=sum(map(len,s.values()))
    distinct=sum(len(set(v)) for v in s.values())
    missing=sum(len({b for b in s[p] if b.endswith("l")}) for p in hidden)
    comp=1-invalid/total
    pos=1-len(hidden)/9
    iou=1-missing/distinct
    return dict(hidden_large=invalid,affected=len(hidden),entries=total,unique_codes=distinct,
                missing=missing,bound_iou_one=(1+comp+pos)/3,bound=(iou+comp+pos)/3)


def submit(state,seat,text):
    action,err,_=ADAPTER.parse_action(state,seat,text)
    assert action is not None,err
    ADAPTER.execute_action(state,action)


def direct(state,messages=None):
    while ADAPTER.current_actor(state)!="Builder":
        d=ADAPTER.current_actor(state)
        assert d in DIRECTORS,"unexpected early stop"
        msg=(messages or {}).get(d,"No additional information.")
        submit(state,d,"<message>"+msg+"</message>")


def step(state,move):
    assert ADAPTER.current_actor(state)=="Builder"
    submit(state,"Builder",json.dumps(move) if move else "CLARIFY:No candidate available.")
    if move:
        assert state.turn_records[-1]["ok"],move


def start(spec):
    state=ADAPTER.initialize(spec,seed=spec.structure_index*100)
    assert state.target_director_views==view(spec)
    assert set(state.game_state.invisible_cells)==set(HIDDEN)
    assert state.protocol_version=="craft_all3_fixed_perm_v3"
    return state


def menu(state):
    ex=ADAPTER.seat_view(state,"Builder").extra_visible
    assert state.mute_directors and not ex["current_round_discussion"]
    return ex["oracle_moves"]


def first(spec):
    a=start(spec)
    a.mute_directors=True
    actions=[]
    while not ADAPTER.is_terminal(a):
        direct(a)
        moves=menu(a)
        m=moves[0] if moves else None
        actions.append(m)
        step(a,m)
    return dict(score=ADAPTER.score(a)["primary_score"],rounds=len(actions),
                empty=actions.count(None),exact=a.game_state.current_structure==spec.structure)


def change(x,y):
    a,b=codes(x.structure),codes(y.structure)
    changed=[dict(cell=p,layer=l,old=a.get((p,l)),new=b.get((p,l))) for p,l in sorted(a.keys()|b.keys())
             if a.get((p,l))!=b.get((p,l))]
    old_pairs,new_pairs=topology(x.spans),topology(y.spans)
    return dict(edits=changed,removed=sorted(old_pairs-new_pairs),added=sorted(new_pairs-old_pairs))


def compare_menus(x,y):
    """Hold every prior action and message fixed. Stop before the first differing menu."""
    assert view(x)==view(y)
    a,b=start(x),start(y)
    for state in (a,b):
        state.mute_directors=True
    result=dict(**change(x,y),first_difference=None)
    while not ADAPTER.is_terminal(a) and not ADAPTER.is_terminal(b):
        assert a.game_state.current_structure==b.game_state.current_structure
        for d in DIRECTORS:
            assert ADAPTER.render_turn_prompt(a,d)==ADAPTER.render_turn_prompt(b,d)
        direct(a)
        direct(b)
        left,right=menu(a),menu(b)
        if left!=right:
            result.update(first_difference=a.round_no,left=left,right=right)
            return result
        m=left[0] if left else None
        step(a,m)
        step(b,m)
    result["shared_rounds"]=len(a.turn_records)
    return result


def index_for(move):
    return (move["layer"],tuple(sorted(x for x in (move["position"],move.get("span_to")) if x)))


def plan(spec):
    """Physical placements in support order. Validate each with the real parser and simulator later."""
    pairs=topology(spec.spans)
    moves=[]
    for (p,l),b in sorted(codes(spec.structure).items(),key=lambda r:(r[0][1],r[0][0])):
        end=None
        if b.endswith("l"):
            edge,=[(a,q) for z,a,q in pairs if z==l and p in (a,q)]
            if edge[0]!=p:
                continue
            end=edge[1]
        moves.append(dict(action="place",block=b,position=p,layer=l,span_to=end))
    assert len(moves)==len(codes(spec.structure))-len(pairs)
    return moves


def complete(spec,state):
    return (state.game_state.current_structure==spec.structure and
            topology(state.game_state.current_spans)==topology(spec.spans))


def place_all(spec,moves):
    a=start(spec)
    a.mute_directors=True
    for m in moves:
        direct(a)
        step(a,m)
    assert ADAPTER.is_terminal(a) and ADAPTER.score(a)["primary_score"]==1 and complete(spec,a)


def candidate_menu(spec):
    """Use the last private block of each wall. The top middle on D2 can be a common cap."""
    moves=plan(spec)
    choices=[]
    for d,p in (("D3","(2,2)"),("D1","(1,0)"),("D2","(0,1)")):
        exclusive=set(FACES[d])-set.union(*(set(v) for k,v in FACES.items() if k!=d))
        options=[m for m in moves if p in index_for(m)[1] and set(index_for(m)[1])<=exclusive]
        m=options[-1]
        layer,sites=index_for(m)
        assert m["layer"]==layer
        alt=next(b for b in sorted(sg.BLOCK_TYPES)
                 if b[-1]==m["block"][-1] and all(b not in spec.structure[s] for s in sites))
        offered=sorted([m,dict(m,block=alt)],key=lambda q:q["block"])
        choices.append(dict(seat=d,layer=layer,column=FACES[d].index(p),options=offered))
    steps={index_for(row["options"][0]) for row in choices}
    above=[m for m in moves if any(m["layer"]>l and set(index_for(m)[1]) & set(sites) for l,sites in steps)]
    prefix=[m for m in moves if index_for(m) not in steps and m not in above]
    assert len(prefix)+len(choices)+len(above)==len(moves)<=20 and len(above)<=1
    return dict(prefix=prefix,choices=choices,cap=above)


def set_choices(spec,setup,bits):
    s=deepcopy(spec.structure)
    for row,b in zip(setup["choices"],bits,strict=True):
        m=row["options"][b]
        for p in index_for(m)[1]:
            s[p][m["layer"]]=m["block"]
    return alter(spec,s,spec.spans)


def world_id(bits):
    return "".join(map(str,bits))


def pick(offers,discussion):
    """Offline listener. Its arguments contain no world ID, target, turn tracker or score."""
    if discussion:
        color=discussion.strip().split()[-1].strip(".")
        return next(m for m in offers if sg.COLOR_NAMES[m["block"][0]]==color)
    return offers[0]


def say(private,row):
    color=private["row_"+str(row["layer"])][row["column"]]["color"]
    return f"Use the block colored {color}."


def setup_board(target,setup):
    a=start(target)
    for move in setup["prefix"]:
        direct(a)
        step(a,move)
    assert not ADAPTER.is_terminal(a)
    return a


def play_suffix(a,target,setup,*,mask=(),native=False,force=None):
    state=deepcopy(a)
    state.mute_directors=native or not mask
    chosen=[]
    for i,row in enumerate(setup["choices"]):
        seat=row["seat"]
        message={}
        if seat in mask:
            own=ADAPTER.seat_view(state,seat).extra_visible["own_target_view"]
            message[seat]=say(own,row)
        direct(state,message)
        if native:
            # Same public site schedule. Only the target-generated shortlist changes.
            legal=menu(state)
            ms=[m for m in legal if index_for(m)==index_for(row["options"][0])]
            assert len(ms)==1
            move=ms[0]
        elif force is not None:
            move=row["options"][force[i]]
        else:
            # Neutral menu: intentionally do not call the normal Builder view or oracle.
            color=state.round_director_msgs[seat] if seat in mask else ""
            move=pick(deepcopy(row["options"]),color)
        chosen.append(row["options"].index(move))
        step(state,move)
    for cap in setup["cap"]:
        direct(state)
        step(state,cap)
    final=ADAPTER.score(state)
    exact=complete(target,state)
    assert final["passed"]==exact and (not exact or abs(final["primary_score"]-1)<1e-9)
    # The fixed-play diagnostic ends here, even if the native failure has spare turns.
    return dict(answer=world_id(chosen),exact=int(exact),score=final["primary_score"],
                rounds=len(state.turn_records))


def writecsv(name,rows):
    with (HERE/name).open("w",encoding="utf-8",newline="") as f:
        out=csv.DictWriter(f,list(dict.fromkeys(k for r in rows for k in r)),lineterminator="\n")
        out.writeheader()
        out.writerows(rows)


def writejson(name,data):
    (HERE/name).write_text(json.dumps(data,indent=2,ensure_ascii=False,allow_nan=False)+"\n",encoding="utf-8")


def demo(spec):
    base=fixed_face(spec)
    setup=candidate_menu(base)
    labels=[row["seat"] for row in setup["choices"]]
    assert sorted(labels)==list(DIRECTORS)
    worlds=list(itertools.product((0,1),repeat=3))
    states={}
    runs=[]
    matrix=[]
    for bits in worlds:
        item=set_choices(base,setup,bits)
        full=view(item)
        a=setup_board(item,setup)
        common=digest([a.game_state.current_structure,a.game_state.current_spans])
        states[bits]=(full,common)
        for answer in worlds:
            r=play_suffix(a,item,setup,force=answer)
            assert bool(r["exact"])==(bits==answer)
            matrix.append(dict(item=spec.structure_id,world=world_id(bits),**r))
        for n in range(4):
            for mask in itertools.combinations(DIRECTORS,n):
                r=play_suffix(a,item,setup,mask=mask)
                known=tuple(b if d in mask else 0 for d,b in zip(labels,bits))
                assert r["answer"]==world_id(known)
                runs.append(dict(item=spec.structure_id,world=world_id(bits),mode="neutral",
                           visible="+".join(mask) or "none",**r))
        r=play_suffix(a,item,setup,native=True)
        assert r["exact"]
        runs.append(dict(item=spec.structure_id,world=world_id(bits),mode="native",visible="none",**r))
    assert len({h for _,h in states.values()})==1
    for x,y in itertools.combinations(worlds,2):
        changed={d for d in DIRECTORS if states[x][0][d]!=states[y][0][d]}
        assert changed=={labels[j] for j in range(3) if x[j]!=y[j]}
    summary=[]
    for mode,received in sorted({(r["mode"],r["visible"]) for r in runs}):
        rows=[r for r in runs if r["mode"]==mode and r["visible"]==received]
        n=0 if received=="none" else len(received.split("+"))
        expected=8 if mode=="native" else 2**n
        assert len(rows)==8 and sum(r["exact"] for r in rows)==expected
        summary.append(dict(item=spec.structure_id,mode=mode,visible=received,n=8,exact=expected,
                       mean_progress=sum(r["score"] for r in rows)/8))
    return setup,runs,matrix,summary


def alternate_hidden(spec):
    # Split only a blocked upper domino. Following the first menu never reaches its support.
    p,q="(2,0)","(2,1)"
    s,sp=deepcopy(spec.structure),deepcopy(spec.spans)
    assert s[p][1]==s[q][1]=="ol"
    s[p][1]=s[q][1]="os"
    sp[1].remove((p,q))
    alt=alter(spec,s,sp)
    data=compare_menus(spec,alt)
    assert data["first_difference"] is None and data["shared_rounds"]==20
    return data


def main():
    if not __debug__:
        raise SystemExit("Run without -O to keep the offline assertions enabled")
    specs=screen()
    assert len({digest(view(s)) for s in specs})==3
    assert all(len({digest(view(s)[d]) for s in specs})==3 for d in DIRECTORS)
    totals,details,tests,matrices,controls=[],[],[],[],[]
    evidence,configs={},{}
    for s in specs:
        stats,fixed,fields=enumerate_joint(s)
        details.extend(fields)
        near=witness(s)
        proof=compare_menus(s,near)
        assert len(proof["edits"])==stats["nearest"]
        counts_proof=compare_menus(s,fixed)
        assert len(counts_proof["edits"])==stats["nearest_fixed"]
        proxy=fixed_face(s)
        proxy_proof=compare_menus(s,proxy)
        live=view(s)
        stored_delta=sum(x!=y for d in DIRECTORS for z in range(3)
             for x,y in zip(live[d][f"row_{z}"],s.director_views[d][f"row_{z}"],strict=True))
        evidence[s.structure_id]=dict(minimal=proof,matched_counts=counts_proof,visible_only=proxy_proof,
                                      same_renderer_sha256=digest(live))
        if s.structure_id=="structure_020":
            evidence[s.structure_id]["upper_blocked"]=alternate_hidden(s)
        # Save a unique visible top block for last. All same-view worlds respecting the
        # invisible-cell ban share this top block and both lower colors at this position.
        p="(0,1)"
        assert proxy.structure[p][2] not in proxy.structure[p][:2]
        ordered=sorted(plan(proxy),key=lambda m:int(m["layer"]==2 and p in index_for(m)[1]))
        place_all(proxy,ordered)
        if s.structure_id=="structure_008":
            place_all(s,sorted(plan(s),key=lambda m:int(m["layer"]==2 and p in index_for(m)[1])))
        else:
            assert limit(s)["bound"]<.95
        native=first(s)
        config,runs,matrix,summary=demo(s)
        configs[s.structure_id]=config
        tests.extend(runs)
        matrices.extend(matrix)
        controls.extend(summary)
        totals.append(dict(item=s.structure_id,**stats,**limit(s),**native,stored_delta=stored_delta,
               first_menu_difference=proof["first_difference"],projected_steps=len(ordered),
               highest_wrong=max(r["score"] for r in matrix if not r["exact"])))
        print(s.structure_id,stats,native,"nearest shortlist difference",proof["first_difference"],flush=True)
    writecsv("screen.csv",totals)
    writecsv("cells.csv",details)
    writecsv("controls.csv",controls)
    writecsv("trials.csv",tests)
    writecsv("matrix.csv",matrices)
    writejson("witnesses.json",evidence)
    writejson("neutral.json",dict(note="Offline verification only. Fixed common prefix, then choices, then cap.",
               world_order=["D3","D1","D2"],upstream=MOD["commit"],items=configs))
    print("Verified",len(tests),"communication branches and",len(matrices),"legality branches.")


if __name__=="__main__":
    main()
