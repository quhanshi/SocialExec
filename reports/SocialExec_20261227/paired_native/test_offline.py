"""Local integration checks. Fixture outputs are never eligible for results or generation inputs."""
import json, sys
from concurrent.futures import ThreadPoolExecutor
from .native import panel, play, replay, HAN, RUN, bundle, decision, dump, require, prompt, plan
from .prepare import dev
from .controller import Controller
from socialrsi.experiments.socialexec_loop import gateway

FIXTURE = """class Rules(Program):
    def propose(self,c,limit):
        return [dict(action="withdraw")]
    def suggest(self,c,rows):
        return rows[0]["action"]
    def fallback(self,c,rows):
        return rows[0]["action"]
"""
TEST="def selftest(policy):\n    assert isinstance(policy,Program)\n"


def dry(name):
    k,r=next((k,r) for k,r in panel().items() if r['benchmark']==name)
    files=bundle(HAN) if name=="hanabi" else {"rules.py":FIXTURE,"tests.py":TEST}
    def reply(key,turn,i,msg):
        s=dump(msg)
        assert r['item_id'] not in s and r['opening_sha256'] not in s
        view=json.loads(msg[1]['content'])
        prompt.public_only(view)
        if turn==1 and i==0:return dump(dict(tool="Read",file="rules.py",end_line=5))
        if turn==1 and i==1:
            assert view["operations"][-1].get("content")
            return dump(dict(tool="Edit",edits=[dict(old_string="class Rules(Program):",new_string="class Rules(Program):\n    # isolated edit")]))
        if turn==1 and i==2:
            assert view['operations'][-1].get("selftest")=="passed", view['operations'][-1]
            return dump(dict(tool='Revert'))
        if turn==1:assert view['operations'][-1].get("selftest")=="passed",view['operations'][-1]
        if turn==2:
            assert view['checks']['prediction_errors']['last_four']['count']==1
            assert view['checks']['plan_progress']
        result=dict(move=view['advice'],basis='test',prediction=dict(probability=0.5,basis="test"))
        if turn==1:result["plan"]=dict(goal="test",basis="test",deadline=1,acceptable=[view['advice']],trigger="test")
        return dump(result)
    data=play(r,files,Controller(name,k,files,reply))
    replay(r,data)
    if name=="hanabi":
        frozen=json.loads((RUN/"pure"/(k+".json")).read_bytes())
        assert [r['move'] for r in data["turns"]]==[r['move'] for r in frozen['turns']]
    print(name,"smoke and native replay ok",len(data['turns']),flush=True)


if __name__=="__main__":
    plan.check_images()
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(dry,("hanabi","rhs","ct")))
