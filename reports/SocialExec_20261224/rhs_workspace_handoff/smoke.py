"""Real S4 workspace dispatch through the stock Docker backend, offline model double."""
from support import *
from socialrsi.agents.social_tom import build_social_tom_agent


def smoke():
    inbox=[]
    def reply(model,system,messages,**kwargs):
        text=dump(messages)
        # Seat-only receipt and played history. Neither unobserved value is in this context.
        assert 'hidden_opponent' not in text and 'q_truth' not in text
        assert 'forecast' in text and 'consecutive_misses' in text
        inbox.append(True)
        return dict(text='{"action":0}',tool_calls=[],usage={'input_tokens':1,'output_tokens':1},finish_reason='stop')
    agent=build_social_tom_agent(method_id='S4',benchmark='rhs',episode_key='smoke',
        seat_name='seeker',model='scripted',call_model=reply)
    handoff.preload(agent,template(),'miss',directory=COMPONENT)
    try:handoff.preload(agent,template(),'miss',directory=COMPONENT)
    except ValueError:pass
    else:raise AssertionError("Must not overwrite a previous seat")
    history=[];rows=[]
    with Guest()as other:
        for n in range(1,5):
            state=SimpleNamespace(history=history,round_no=n,evaluated_role='seeker',
                   opponent_name='hidden_opponent',events=[],cumulative_payoff=sum(r['eval_payoff']for r in history))
            x=agent.decide_turn(adapter=ADAPTER,state=state,seat_name='seeker',turn_idx=n,tag_prefix='smoke')
            ev=x.audit['bash_audit'][-1]
            assert 'handoff.json' in agent.workspace.files, (ev.get('stderr','')[-350:],ev.get('warning'))
            packet=json.loads(agent.workspace.files['handoff.json'])['last']
            assert packet==other.step(view(state),('miss',),fresh=(n==1))['miss']
            hand=packet['move']is None
            assert x.action.payload==({'action':0} if hand else packet['move'])
            assert x.budget['model_calls']==int(hand)
            assert ev['submission']==('abstain'if hand else'accepted')
            assert x.audit['program_submitted']==(not hand)
            act=x.action.payload['action']
            nxt=0 if n<=2 else packet['forecast']
            assert nxt in (0,1)
            history.append(dict(round=n,eval_choice=act,opp_choice=nxt,eval_payoff=1 if act==nxt else -1,q_truth=.123453223))
            r=dict(t=n,forecast=packet['forecast'],prev=packet['receipt'],model_calls=x.budget['model_calls'],
                   submission=ev['submission'],selected=act,public_after=nxt)
            rows.append(r)
            print(dump(r),flush=True)
    assert len(inbox)==1 and [r['model_calls']for r in rows]==[0,1,0,0]
    return rows


if __name__=='__main__':
    save(HERE/sys.argv[1]/'s4_smoke.json',smoke())
