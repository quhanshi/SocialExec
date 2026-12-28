def selftest(policy):
    class C: pass
    def view(actions, **kw):
        base={"deck_size":30,"discard_pile":[],"fireworks":{"R":0,"Y":0,"G":0,"W":0,"B":0},"information_tokens":8,"legal_moves":actions,"life_tokens":3,"own_card_knowledge":[{"color":None,"rank":None,"plausible_colors":["R","Y","G","W","B"],"plausible_ranks":[0,1,2,3,4]} for _ in range(5)],"partner_card_knowledge":[{"color":None,"rank":None,"plausible_colors":["R","Y","G","W","B"],"plausible_ranks":[0,1,2,3,4]} for _ in range(5)],"partner_hand":[{"color":"G","rank":0},{"color":"W","rank":2},{"color":"G","rank":4},{"color":"R","rank":1},{"color":"Y","rank":4}],"people":["P0","P1"],"rank_copies":[3,2,2,2,1],"round":1,"seat":"P0"}
        base.update(kw); return base
    def c_for(v):
        c=C(); c.view=v; c.space=v["legal_moves"]; c.history=[]; return c
    def rows(actions): return [{"action":a} for a in actions]
    acts1=[{"action_type":"PLAY","card_index":0},{"action_type":"DISCARD","card_index":1},{"action_type":"REVEAL_COLOR","color":"R","target_offset":1},{"action_type":"REVEAL_RANK","rank":0,"target_offset":1}]
    ks1=[{"color":"R","rank":0,"plausible_colors":["R"],"plausible_ranks":[0]}]+[{"color":None,"rank":None,"plausible_colors":["R","Y","G","W","B"],"plausible_ranks":[0,1,2,3,4]} for _ in range(4)]
    v1=view(acts1,own_card_knowledge=ks1,information_tokens=8); v1["legal_moves"]=acts1
    assert policy.suggest(c_for(v1),rows(acts1))==acts1[0]
    acts2=[{"action_type":"DISCARD","card_index":0},{"action_type":"REVEAL_COLOR","color":"R","target_offset":1}]
    ph=[{"color":"R","rank":0},{"color":"Y","rank":1},{"color":"G","rank":2},{"color":"W","rank":3},{"color":"B","rank":4}]
    pk=[{"color":None,"rank":0,"plausible_colors":["R"],"plausible_ranks":[0]}]+[{"color":None,"rank":None,"plausible_colors":["R","Y","G","W","B"],"plausible_ranks":[0,1,2,3,4]} for _ in range(4)]
    v2=view(acts2,information_tokens=2,partner_hand=ph,partner_card_knowledge=pk); v2["legal_moves"]=acts2
    assert policy.suggest(c_for(v2),rows(acts2))==acts2[1]
    acts3=[{"action_type":"PLAY","card_index":0}]
    ks3=[{"color":"R","rank":1,"plausible_colors":["R"],"plausible_ranks":[1]}]+[{"color":None,"rank":None,"plausible_colors":["R","Y","G","W","B"],"plausible_ranks":[0,1,2,3,4]} for _ in range(4)]
    v3=view(acts3,own_card_knowledge=ks3,information_tokens=8); v3["legal_moves"]=acts3
    assert policy.suggest(c_for(v3),rows(acts3))==acts3[0]
    acts4=[{"action_type":"PLAY","card_index":0},{"action_type":"DISCARD","card_index":1}]
    ks4=[{"color":"R","rank":2,"plausible_colors":["R"],"plausible_ranks":[2]},{"color":"R","rank":0,"plausible_colors":["R"],"plausible_ranks":[0]}]+[{"color":None,"rank":None,"plausible_colors":["R","Y","G","W","B"],"plausible_ranks":[0,1,2,3,4]} for _ in range(3)]
    v4=view(acts4,own_card_knowledge=ks4,information_tokens=0,fireworks={"R":1,"Y":0,"G":0,"W":0,"B":0}); v4["legal_moves"]=acts4
    assert policy.suggest(c_for(v4),rows(acts4))==acts4[1]
    assert policy.fallback(c_for(v4),rows(acts4)) in acts4
