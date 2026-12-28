"""End-to-end test in the local guest with a fake model and no billing or network."""
from live import *
def test():
    preflight()
    baseline=lines('reports/SocialExec_20261224/rhs_workspace_handoff/dev/native_baseline.jsonl')
    assert len(baseline)==12
    asked=set()
    def mock(body,attempt):
        msg=json.loads(body)
        item=json.loads(msg['messages'][1]['content'])
        assert all(x not in body for x in ('WSLS','ToM2','rhs_s','seed','q_truth','def advise','simulated','strategy.py'))
        assert len(item['history'])==item['round']-1
        asked.add(sha(body))
        if 'active_source' in item:
            return dump(dict(action=1,p1=.9,patch='def predict(h,p):\n    return 0.8 if h[-1][0] else 0.2')),'stop'
        e=baseline[0]['turns'][item['round']-1]['event']
        return dump(dict(action=e['my_choice'],p1=.5)),'stop'
    with Guest('B') as b:
        row=next(schedule())[1][0][0]
        g=play(b,True,row,'play',mock)
        old=baseline[0]
        assert g['case']==old['case'] and g['score']==old['score']
        for a,t in zip(g['turns'],old['turns']):
            assert a['c_hash']==t['c_hash'] and a['event']==t['event']
            assert a['packet']['forecast']==t['forecast'] and a['packet']['p1']==t['probability']
            assert a['packet']['candidate']==t['event']['my_choice']
    r=design.pairs()[0]
    pair=[]
    for branch in design.BRANCHES:
        with Guest('C') as b:pair.append(play(b,False,r,branch,mock))
    a,b=[g['turns']for g in pair]
    assert a[:r['s']-1]==b[:r['s']-1]
    assert any(t['packet']['shadow'] for t in b)
    assert a[r['s']-1]['packet']==b[r['s']-1]['packet']
    print("passed: original, active, branch isolation, shadow, wire",len(asked),flush=True)
if __name__=='__main__':test()
