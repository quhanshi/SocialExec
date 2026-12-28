"""Local S4 maintenance proof. Predetermined test double writes an edit. No model call."""
from support import *
from socialrsi.agents.social_tom import build_social_tom_agent


def smoke_edit():
    patch=(
        "def advise(c, moves, memory):\n"
        "    return {'action':0}, {'pred':0, 'mode':'synthetic'}\n"
    )
    replies=[]
    def stub(model,system,messages,**kwargs):
        assert state.round_no==2
        replies.append(2)
        tool={"id":"test_edit","name":"bash","input":{
              "command":"cat > strategy.py <<'TEST_ONLY'\n"+patch+"TEST_ONLY\n"}}
        return dict(text=''if len(replies)==1 else '{"action":1}',
                    tool_calls=[tool] if len(replies)==1 else [],usage=dict(input_tokens=1,output_tokens=1),
                    finish_reason='tool_calls' if len(replies)==1 else 'stop')
    agent=build_social_tom_agent(method_id='S4',benchmark='rhs',episode_key='toy-edit',
        seat_name='seeker',model='test-only',call_model=stub)
    handoff.preload(agent,template(),'miss',directory=COMPONENT)
    initial=sha(agent.workspace.files['strategy.py'])
    history=[]; proof=[]
    for i in range(1,5):
        state=SimpleNamespace(history=history,round_no=i,evaluated_role='seeker',
                opponent_name='hidden_opponent',events=[],cumulative_payoff=sum(r['eval_payoff']for r in history))
        x=agent.decide_turn(adapter=ADAPTER,state=state,seat_name='seeker',turn_idx=i,tag_prefix='toy')
        packet=json.loads(agent.workspace.files['handoff.json'])['last']
        action=x.action.payload['action']
        observed=[0,1,0,0][i-1]
        if i>=2:assert agent.workspace.files['strategy.py'].decode()==patch
        assert action==[1,1,0,0][i-1]
        assert x.budget['model_calls']==[0,2,0,0][i-1]
        if i>=3:assert packet['forecast']==0 and packet['receipt']is None
        proof.append(dict(round=i,edited=sha(agent.workspace.files['strategy.py'])!=initial,
                     review=packet['receipt']is not None,stub_calls=x.budget['model_calls'],
                     action=action,observed=observed))
        history.append(dict(round=i,eval_choice=action,opp_choice=observed,
                            eval_payoff=1 if action==observed else -1))
    assert replies==[2,2] and sha(template().checkout('rhs')['strategy.py'])==initial
    return proof

if __name__=='__main__':
    p=smoke_edit()
    save(HERE/sys.argv[1]/'s4_edit_smoke.json',p)
    print(dump(p))
