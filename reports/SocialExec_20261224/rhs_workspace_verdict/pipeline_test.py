"""Local fixtures only, to test every path before a paid study. Nothing written into the paid ledger."""
from replay import *
from requests_local import play,review_turn,review
from component.track import Track
H='def predict(h,p):\n    return 0.95'
L='def predict(h,p):\n    return 0.05'

def simulation():
    store={}
    def ask(k):
        def fake(body,attempt):
            sig=sha(body)
            req=json.loads(body)
            m=json.loads(req['messages'][1]['content'])
            if m['previous_source'] is None:patch=H
            elif 'paired_results' in m:patch='back'
            else:patch='keep'
            answer=dump(dict(action=0,p1=.8,patch=patch))
            store[(k,sig)]=dict(body=body,state='ok',c=k,sig=sig,model=MODEL,stage=attempt,
                answer=answer,finish='stop',result_sha=sha(answer))
            return answer,'stop'
        return fake
    games=[]
    for a in ARMS:
        with Guest(a) as box:
            k='rhs_s03_hider_ToM2'
            games.append(play(box,True,dict(case=k,**NATIVE[k]),'play',ask('native/'+k)))
            for branch in BRANCHES:
                reset_box(box,a)
                games.append(play(box,False,FIXED['p01'],branch,ask('fixed/p01')))
    probes=[]
    todo=copies(games)
    for ident,(k,c) in todo.items():
        ans,tries=review_turn('R',*c,ask(k))
        probes.append(dict(context=ident,attempts=tries,**ans))
    games.sort(key=path)
    result=validate(games,list(store.values()),probes,False)
    assert result['orphaned']==0 and result['targets']==len(probes)>1
    out,qs,checks=replay(games,probes,2)
    assert checks['verified_native']==2 and len(qs)==2
    assert all(r['pick_hidden']=='active' and r['pick_shown']=='previous' for r in out)
    print(dump(dict(fixture_check=checks,partial_audit={k:v for k,v in result.items()if k!='missing'})))
if __name__=='__main__':simulation()
