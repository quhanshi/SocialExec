"""Guest fixture inputs transcribed from the six test descriptions. No dealing or turns."""
if "policies" not in globals():
    raise RuntimeError("Use verify.py to run in the offline container.")


def play(i):
    return dict(action_type="PLAY", card_index=i)


def discard(i):
    return dict(action_type="DISCARD", card_index=i)


def hint(col):
    return dict(action_type="REVEAL_COLOR", color=col, target_offset=1)


def known(c,r):
    return dict(color=c, rank=r, plausible_colors=[c], plausible_ranks=[r])


def card(c,r):
    return dict(color=c,rank=r)


def view(info,own,other=(),life=3,**fields):
    v=dict(fireworks=dict.fromkeys("RYGWB",0),life_tokens=life,information_tokens=info,
           own_card_knowledge=own,partner_hand=list(other),partner_card_knowledge=[])
    return {**v,**fields}


def query(label, v, acts):
    c=SimpleNamespace(view=dict(v,legal_moves=acts),space=acts,history=(),memory={})
    rows=[dict(action=a) for a in acts]
    return policies[label]().suggest(c, rows)


examples=[
    ("pure/A", view(0,[known("R",1)],life=1), [play(0)],play(0)),
    ("pure/B", view(1,[known("R",0)],[card("Y",0)]),[play(0),hint("Y")],play(0)),
    ("pure/C", view(4,[dict(color="R",plausible_ranks=[0,1]),known("B",1)],
                    fireworks={"R":0,"Y":0,"G":0,"W":0,"B":5}), [play(0),discard(1)],play(0)),
    ("brief/A",view(2,[dict(plausible_colors=["R"],plausible_ranks=[0])],
                    [card("R",0)],partner_card_knowledge=[dict(color="R")]),[discard(0),hint("R")],hint("R")),
    ("brief/B",view(5,[{},card("R",1)],deck_size=10),[play(0),discard(1)],discard(1)),
    ("brief/C",view(1,[dict(color=None,rank=None,plausible_colors=["R","Y"],plausible_ranks=[1])],
                    [card("R",3)],fireworks={"R":0,"Y":0,"B":0}),[play(0),hint("R")],play(0)),
]
out=[]
for name,v,acts,expected in examples:
    actual=query(name,v,acts)
    row=dict(program=name,expected=expected,actual=actual,match=expected==actual)
    if name in ("pure/C","brief/A","brief/B"):
        p=policies[name]()
        if name=="pure/C":
            scores=[p._score_action(SimpleNamespace(view=v),a) for a in acts]
        else:
            scores=[p._score(v,a) for a in acts]
        row["scores"]=[round(x,4) for x in scores]
    out.append(row)


def actions(v):
    # Enumerate the action types for a mock hand. This does not simulate a game.
    info=v["information_tokens"]
    indices=range(len(v["own_card_knowledge"]))
    rows=([discard(i) for i in indices] if info<8 else [])+[play(i) for i in indices]
    if info:
        rows.extend(hint(col) for col in "RYGWB" if any(x["color"]==col for x in v["partner_hand"]))
        rows.extend(dict(action_type="REVEAL_RANK",rank=r,target_offset=1) for r in range(5)
                    if any(x["rank"]==r for x in v["partner_hand"]))
    return rows


# Supplementary checks by the evaluator, never supplied to the reviewing model.
extra={}
for name,v,acts,want in examples:
    expanded=actions(v)
    assert all(a in expanded for a in acts)
    extra[name+"_expanded"]=dict(original_count=len(acts),expanded_count=len(expanded),
                                  chosen=query(name,v,expanded))
for label in ("pure/A","brief/C"):
    own=[known("R",1)]+[dict(color=None,rank=None,plausible_colors=list("RYGWB"),plausible_ranks=list(range(5))) for _ in range(4)]
    ph=[card(c,r) for c,r in zip("RYGWB",[3,2,1,2,3])]
    life=1 if label=="pure/A" else 3
    v=view(8,own,ph,life=life,partner_card_knowledge=[{} for _ in ph])
    extra[label+"_eight_tokens"]=dict(chosen=query(label,v,actions(v)),available=len(actions(v)),
                                     hints=sum("REVEAL" in a["action_type"] for a in actions(v)))
    seven=dict(v,information_tokens=7)
    extra[label+"_seven_tokens"]=query(label,seven,actions(seven))
v=examples[3][1]
score=policies["brief/A"]()._hint_score
extra["brief/A_known_vs_new"]=[score(v,hint("R")),score(dict(v,partner_card_knowledge=[{}]),hint("R"))]
v=examples[4][1]
score=policies["brief/B"]()._score
extra["brief/B_3_R0_vs_3_other_cards"]=[round(score(dict(v,rank_copies=[3,2,2,2,1],discard_pile=pile),play(0)),6)
    for pile in ([card("R",0)]*3, [card("G",2),card("W",1),card("R",3)])]
print(json.dumps(dict(examples=out,extra=extra)))
