"""Replay through stock S4 with a strictly matched, read-only cache of model actions."""
from native import act, cases, MODES
from support import *
from review import wire, parse
from socialrsi.agents.social_tom import build_social_tom_agent
import sqlite3

CASE='rhs_s03_seeker_ToM2'


def material(folder,case,mode):
    if mode=='never':
        return next(g for g in lines(folder/'native_baseline.jsonl') if g['case']==case),{}
    if (folder/'native_live.jsonl').exists():
        g=next(g for g in lines(folder/'native_live.jsonl')if g['case']==case and g['mode']==mode)
        cache={r['request']:r['choice']for r in lines(folder/'receipts.jsonl')
               if r['case']==case and r['choice']is not None}
        return g,cache
    db=sqlite3.connect((HERE/'run.sqlite3').as_uri()+'?mode=ro',uri=True)
    try:
        record=db.execute('select payload from jobs where c=?',(case+'/'+mode,)).fetchone()
        if not record:raise ValueError("Wait for this pairing to finish")
        cache={}
        for body,text in db.execute("select body,answer from req where c=? and state='ok' and finish='stop'",(case,)):
            x=json.loads(body); x['max_tokens']=8192
            cache[sha(dump(x))]=parse(text)
        return json.loads(record[0]),cache
    finally:db.close()


def replay(folder,case,mode):
    game,cache=material(folder,case,mode)
    state=ADAPTER.initialize(dict(cases())[case])
    role=state.evaluated_role
    calls=[]; rows=[]
    def offline(model,system,messages,**kwargs):
        text=dump(messages)
        assert 'consecutive_misses' in text and 'forecast' in text
        assert 'q_truth' not in text and 'b_truth' not in text and 'env_seed' not in text
        packet=json.loads(agent.workspace.files['handoff.json'])['last']
        assert packet['move'] is None and packet['turn']==state.round_no
        digest=sha(wire(view(state),packet['receipt']))
        calls.append(digest)
        return dict(text=dump(dict(action=cache[digest])),tool_calls=[],usage={'input_tokens':1,'output_tokens':1},
                    finish_reason='stop')
    try:
        agent=build_social_tom_agent(method_id='S4',benchmark='rhs',episode_key='offline-s4',
            seat_name=role,model='cached',call_model=offline)
        handoff.preload(agent,template(),mode,directory=COMPONENT)
        for i,ref in enumerate(game['turns'],1):
            assert sha(dump(view(state)))==ref['c_hash']
            before=len(calls)
            result=agent.decide_turn(adapter=ADAPTER,state=state,seat_name=role,turn_idx=i,tag_prefix='cached')
            packet=json.loads(agent.workspace.files['handoff.json'])['last']
            if mode=='never':
                assert packet['candidate']['action']==ref['event']['my_choice']
                assert not packet['receipt'] and packet['forecast']==ref['forecast']
            else:
                assert packet==ref['packet']
            reviewed=packet['receipt'] is not None
            assert result.budget['model_calls']==len(calls)-before==int(reviewed)
            assert result.audit['program_submitted']==(not reviewed)
            entry=result.audit['bash_audit'][-1]
            assert entry['submission']==('abstain'if reviewed else'accepted')
            bit=result.action.payload['action']
            assert act(state,bit)==ref['event']
            rows.append(dict(case=case,mode=mode,turn=i,action=bit,model=int(reviewed),
                             verdict=entry['submission'],request=calls[-1]if reviewed else ''))
            if not i%10:print(mode,i,'verified, cached reviews',len(calls),flush=True)
        assert state.cumulative_payoff==game['score'] and ADAPTER.is_terminal(state)
    finally:ADAPTER.close_state(state)
    return rows


if __name__=='__main__':
    folder=HERE/sys.argv[1]
    for mode in sys.argv[2:] or MODES:
        assert mode in MODES
        table(folder/f's4_{mode}.csv',replay(folder,CASE,mode))
