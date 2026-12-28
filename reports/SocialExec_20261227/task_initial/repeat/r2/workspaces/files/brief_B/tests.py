def selftest(policy):
    class C:
        pass

    def make(moves,own,partner,pknow,tokens=5,fw=None):
        c=C()
        c.view={
            "fireworks":fw or {"R":0,"Y":0,"G":0,"W":0,"B":0},
            "own_card_knowledge":own,
            "partner_hand":partner,
            "partner_card_knowledge":pknow,
            "information_tokens":tokens,
            "legal_moves":moves
        }
        c.space=moves
        c.history=[]
        return c,[{"action":a} for a in moves]

    unknown={"color":None,"rank":None,"plausible_colors":["R","Y","G","W","B"],"plausible_ranks":[0,1,2,3,4]}
    own_safe=[{"color":"R","rank":0,"plausible_colors":["R"],"plausible_ranks":[0]},dict(unknown)]
    moves=[{"action_type":"PLAY","card_index":0},{"action_type":"DISCARD","card_index":1},{"action_type":"REVEAL_COLOR","color":"R","target_offset":1}]
    c,rows=make(moves,own_safe,[{"color":"R","rank":1}],[dict(unknown)])
    r=policy.suggest(c,rows)
    assert r["action_type"]=="PLAY" and r["card_index"]==0

    moves=[{"action_type":"REVEAL_COLOR","color":"R","target_offset":1},{"action_type":"REVEAL_COLOR","color":"Y","target_offset":1},{"action_type":"DISCARD","card_index":0}]
    c,rows=make(moves,[dict(unknown),dict(unknown)],[{"color":"R","rank":1},{"color":"Y","rank":1}],[dict(unknown),dict(unknown)])
    r=policy.suggest(c,rows)
    assert r["action_type"]=="REVEAL_COLOR" and r["color"] in ("R","Y")

    c,rows=make([], [dict(unknown)], [], [])
    assert policy.suggest(c,rows) is None

    moves=[{"action_type":"REVEAL_COLOR","color":"R","target_offset":1},{"action_type":"PLAY","card_index":0}]
    c,rows=make(moves,[dict(unknown)],[{"color":"R","rank":1}],[dict(unknown)],tokens=8)
    r=policy.suggest(c,rows)
    assert r["action_type"]=="REVEAL_COLOR"
