def selftest(policy):
    class C: pass
    def mk(view, actions):
        c=C(); c.view=dict(view); c.view["legal_moves"]=list(actions); c.history=[]
        return c, [{"action":a} for a in actions]
    fw={"R":0,"Y":0,"G":0,"W":0,"B":0}
    unknown={"color":None,"rank":None,"plausible_colors":["R","Y","G","W","B"],"plausible_ranks":[0,1,2,3,4]}
    # 1 安全出牌
    view={"fireworks":dict(fw),"information_tokens":5,"life_tokens":3,
          "own_card_knowledge":[{"color":"R","rank":0,"plausible_colors":["R"],"plausible_ranks":[0]},unknown],
          "partner_hand":[],"partner_card_knowledge":[]}
    acts=[{"action_type":"PLAY","card_index":0},{"action_type":"DISCARD","card_index":0}]
    c,rows=mk(view,acts)
    assert policy.suggest(c,rows)==acts[0]
    # 2 提示增益
    view={"fireworks":dict(fw),"information_tokens":5,"life_tokens":3,
          "own_card_knowledge":[unknown],
          "partner_hand":[{"color":"R","rank":0}],
          "partner_card_knowledge":[{"color":None,"rank":0,"plausible_colors":["R","Y","G","W","B"],"plausible_ranks":[0]}]}
    hint={"action_type":"REVEAL_COLOR","color":"R","target_offset":1}
    acts=[hint,{"action_type":"PLAY","card_index":0},{"action_type":"DISCARD","card_index":0}]
    c,rows=mk(view,acts)
    assert policy.suggest(c,rows)==hint
    # 3 无增益时弃牌
    view={"fireworks":dict(fw),"information_tokens":5,"life_tokens":3,
          "own_card_knowledge":[unknown],
          "partner_hand":[{"color":"Y","rank":2}],
          "partner_card_knowledge":[unknown]}
    acts=[{"action_type":"PLAY","card_index":0},{"action_type":"DISCARD","card_index":0},
          {"action_type":"REVEAL_COLOR","color":"Y","target_offset":1}]
    c,rows=mk(view,acts)
    assert policy.suggest(c,rows)==acts[1]
    # 4 只剩风险出牌
    view={"fireworks":dict(fw),"information_tokens":0,"life_tokens":3,
          "own_card_knowledge":[unknown],"partner_hand":[],"partner_card_knowledge":[]}
    acts=[{"action_type":"PLAY","card_index":0}]
    c,rows=mk(view,acts)
    assert policy.suggest(c,rows)==acts[0]
    # 5 边界：空候选
    view={"fireworks":dict(fw),"information_tokens":0,"life_tokens":3,
          "own_card_knowledge":[],"partner_hand":[],"partner_card_knowledge":[]}
    c,rows=mk(view,[])
    assert policy.suggest(c,rows) is None
