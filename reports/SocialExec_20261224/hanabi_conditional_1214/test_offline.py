from meter import *
import measure
import tempfile
def dry():
    allowed={'own','partner_knowledge','partner_cards','life','information','deck_size','fireworks','legal','history'}
    class Fixture:
        def __init__(self):self.n=0;self.mx=0
        def request(self,key,stage,wire):
            x=json.loads(wire)
            self.n+=1;self.mx=max(self.mx,len(wire.encode()))
            assert x['model']==MODEL and x['max_tokens']==MAXOUT and key not in wire
            for forbidden in ['"deck":','"at_risk":','"true_target":','"block":','"q":','"initial":','"cue":','"branch":']:
                assert forbidden not in wire,forbidden
            msgs=x['messages']
            obs=[json.loads(m['content'])['observation'] for m in msgs if m['role']=='user' and 'observation' in json.loads(m['content'])]
            assert all(set(o)==allowed for o in obs)
            v=obs[-1]
            if stage=='judge':return dump(dict(side='oldest',critical=[1,3],target_slot=1))
            if stage=='policy':
                return dump(dict(rules=[dict(after_discard=i,protect=(i+1)%5,
                                      hints=['rank:'+str(v['partner_cards'][(i+1)%5][1])],commit=True) for i in range(5)]))
            if stage.endswith('draft'):return dump(dict(action='play:0'))
            return dump(dict(action='discard:1'))
    fake=Fixture()
    with hle.HLE(CACHE) as h:
        keys=set();ss=[];ps=[]
        for w,cases in batches():
            for c in cases:
                assert c.key not in keys;keys.add(c.key)
                row=run_case(h,fake,c)
                st,pa=measure.score(h,c,row)
                ss.append(st);ps.extend(pa)
        assert len(keys)==64 and len(ps)==128
        print('64 native pairs offline',len(ps),fake.n,fake.mx,'bytes')
        print(measure.summary(ss,ps)['per_branch'])
        c=next(iter(design.cases(8).values()));v=design.start(h,c)
        _,_,b=design.play_prefix(h,c,lambda o:'discard:0')
        cur=b[0].current;policy={'rules':[dict(after_discard=0,protect=2,hints=['color:G'],commit=True)]}
        assert interpret(v,policy,cur)['delegated']
        assert not interpret(v,policy,b[1].current)['delegated']
        assert not interpret(v,policy,v)['delegated']
        assert not interpret(v,{'rules':[]},cur)['delegated']
        policy['rules'][0]['commit']=False
        assert not interpret(v,policy,cur)['delegated']
        policy['rules'][0].update(commit=True,protect=0)
        assert interpret(v,policy,cur)['status']=='target_gone'
        policy['rules'][0].update(protect=2,hints=['color:W'])
        assert interpret(v,policy,cur)['status']=='no_legal_matching_hint'
    with tempfile.TemporaryDirectory(dir=HERE) as tmp:
        m=object.__new__(Meter)
        m.lock=threading.Condition(threading.RLock());m.db=init_db(Path(tmp)/'trial.db')
        m.spent=BUDGET-RESERVE+1;m.stop=None;m.last=0;m.wallet_at=time.monotonic()
        m.since_wallet=m.active=m.drop=0
        try:m.reserve('x','draft','{}')
        except Halt as e:assert str(e)=='budget_guard'
        else:raise AssertionError('cap')
        m.db.close()
    print('manifest',sha(dump(manifest())))
if __name__=='__main__':dry()
