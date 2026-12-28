"""Small regression checks, with no provider or historical run dependency."""
import json
import sqlite3
from unittest.mock import patch

import pytest

from socialrsi.experiments.socialexec_main import action_comparison as ac, controller
from socialrsi.workspace.policy_file import FileError
from reports.SocialExec_20261228.ct_compare import decide, reconcile, results

A, B = {"action":0}, {"action":1}
OBS = dict(history=[],state=dict(round=1,seat="hider"))
FILES = {"rules.py": """class Rules(Program):
    def suggest(self,c): pass
    def forecast(self,c,move): pass
    def fallback(self,c,rows): pass
    def check_candidate(self,v,m): pass
""","tests.py":"def selftest(p):\n    assert True\n"}
METHOD = "def evaluate_action(self, c, move):\n    return {}"


class FakeProgram:
    game, after_move, version = "rhs",False,"fixed"

    def __init__(self,*args,**kwargs):
        self.visits = []

    def propose(self,initial,obs):
        return dict(move=A,p=.4,review=False,fallback=False)

    def check(self,view,move):
        return None

    def evaluate_action(self,initial,obs,move):
        self.visits.append(move)
        return dict(facts={"move":move},outcomes=[dict(condition="unknown",cost=0,gain=None)],
                    assumptions=["uncertain"])

    def forecast(self,initial,obs,move):
        return .4

    def close(self):
        pass


def test_only_one_method_can_be_appended():
    new = ac.extend(FILES,json.dumps(dict(method=METHOD)))
    assert new["rules.py"].startswith(FILES["rules.py"])
    assert new["tests.py"]==FILES["tests.py"] and "evaluate_action" not in FILES["rules.py"]
    for method in (None,METHOD+"\ndef other(self): pass",METHOD+"\nx=1",
                   METHOD.replace("move","move=None"),"@classmethod\n"+METHOD):
        with pytest.raises((ValueError,RuntimeError)):
            ac.extend(FILES,json.dumps(dict(method=method)))
    with pytest.raises(FileError):
        ac.extend(FILES,json.dumps(dict(method=METHOD,extra=1)))


@pytest.mark.parametrize("bad",[None, [], [A,A], [A,B,A,B], [A,{"action":2}], [True], [A,{"action":True}]])
def test_bad_input_rejected_before_computing(bad):
    p = FakeProgram()
    with pytest.raises(FileError):
        ac.compare(p,OBS["state"],OBS,bad)
    assert not p.visits


@pytest.mark.parametrize("bad",[{},dict(condition="",gain=0,cost=0),
                          dict(condition="a",gain=True,cost=0),dict(condition="a",gain=None,cost="zero"),
                          dict(condition="b"*1601,gain=None,cost=0)])
def test_malformed_result(bad):
    p = FakeProgram()
    with patch.object(p,"evaluate_action",return_value=dict(facts={},outcomes=[bad],assumptions=[])):
        with pytest.raises(FileError):
            ac.compare(p,OBS["state"],OBS,[A])


@pytest.mark.parametrize("mode",["full","compare_actions"])
def test_controller_tool_and_next_turn(mode):
    program = FakeProgram()
    calls = []
    def answer(t,i,messages):
        calls.append(messages)
        if not i:
            return json.dumps(dict(tool="CompareActions",actions=[A,B]))
        return json.dumps(dict(move=B,auto=True))
    options = controller.Options(comparison=mode if mode == "compare_actions" else None)
    files = ac.extend(FILES, json.dumps(dict(method=METHOD))) if options.comparison else FILES
    with patch.object(controller,"Policy",FakeProgram):
        agent = controller.SocialExec("rhs",files,{"rules.md":"public"},answer,options=options)
    pending = agent.decide(OBS,OBS["state"],program,[])
    move, step = pending.move, pending.info
    assert move==B and step["auto"] and step["version_before"]==step["version"]
    assert step["requests"]==2 and step["reasons"]==["start"]
    receipt = json.loads(calls[-1][1]["content"])["operations"][0]
    if mode=="compare_actions":
        assert "CompareActions" in calls[0][0]["content"]
        assert not receipt["conditional_on_move"] and program.visits==[A,B]
        assert [r["move"] for r in receipt["actions"]]==[A,B]
    else:
        assert "CompareActions" not in calls[0][0]["content"] and not program.visits
        assert receipt.get("unchanged") and receipt.get("error")
    receipt = dict(move=move,turn=1,actual=1,feedback=[],visible_sha=pending.visible_sha)
    first = agent.settle(pending,receipt)
    pending = agent.decide(dict(OBS,state=dict(OBS["state"],round=2)),OBS["state"],program,[first])
    move, step = pending.move, pending.info
    assert move==A and step["requests"]==0 and len(calls)==2
    agent.close()


def test_panel_input_difference():
    data = dict(view={},draft={},program={},history=[])
    packet = dict(data=data,evidence={"actions":[]})
    with patch.object(decide.author,"docs",return_value={"rules.md":"public"}):
        a,b,c = [decide.messages(packet,k) for k in ("hint","computed","ordinary")]
    assert a[0]==b[0] and a[0]["content"]==c[0]["content"]+"\n"+ac.PROMPT
    assert a[1]==c[1]
    assert json.loads(b[1]["content"])==dict(data,comparison=packet["evidence"])
    assert "comparison" not in packet["data"]


def test_loss_decomposition_prevents_double_counting():
    rows = [dict(program=5,draft=i,new=j) for i,j in [(1,4),(9,10),(5,0),(8,2)]]
    a = results.losses("all",rows,"new")
    assert (a["old_losses"],a["recovered"],a["added_losses"])==(4,3,8)
    assert (a["old_gains"],a["retained"],a["added_gains"])==(7,4,1)
    assert a["gross"]==-4


def test_reconciliation_is_aggregate_and_requires_the_same_retry():
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    db.execute("CREATE TABLE pin(k PRIMARY KEY,v)")
    db.execute("CREATE TABLE req(id,state,reserved,usd,model,ni,no,scenario,turn,trial,sig,body)")
    db.executemany("INSERT INTO req VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
      [(1,"unresolved_held",100000000,None,None,0,0,"a",1,3,"sig","body"),
       (2,"unresolved_held",100000000,None,None,0,0,"b",1,3,"sig","body"),
       (3,"ok",12500000,".01","test",478,71,"a",1,3,"sig","body"),
       (4,"ok",12500000,".01","test",511,60,"b",1,3,"sig","body")])
    totals = dict(requests=4,ni=1978,no=222,usd=".035")
    last,receipt,plan = reconcile.validate_totals(db,totals)
    assert last==4 and receipt["missing"]["usd"]=="0.015"
    assert sum(x for x,_ in plan)==38_750_000
    for i in range(5):
        db.execute("INSERT INTO pin VALUES (?,?)",(f"ct_reconciled/{100+i}",json.dumps(receipt)))
    _,_,final = reconcile.validate_totals(db,totals)
    assert sum(x for x,_ in final)==36_000_000
    with pytest.raises(RuntimeError,match="charge changed"):
        reconcile.validate_totals(db,dict(totals,usd=".036"))
    for bad in [dict(ni=1977),dict(requests=5),dict(no=999999),dict(usd=".31")]:
        with pytest.raises(RuntimeError):
            reconcile.validate_totals(db,dict(totals,**bad))
    db.execute("UPDATE req SET body='changed' WHERE id=4")
    with pytest.raises(RuntimeError,match="identical retry"):
        reconcile.validate_totals(db,totals)
    db.close()


def test_connect_error_keeps_hold_until_provider_matches(tmp_path):
    from contextlib import closing
    from socialrsi.experiments.socialexec_loop import ledger
    from reports.SocialExec_20261228.ct_compare.study import Meter, runner
    with closing(ledger.open_db(tmp_path)) as db:
        ledger.pin(db,"before",dict(ni=0,no=0,requests=0,usd=0))
        db.execute("""INSERT INTO req(id,state,reserved,usd,model,ni,no,code,http)
                   VALUES(1,'ok',12500000,'.01','test',478,71,NULL,200),
                         (2,'unknown',100000000,NULL,NULL,0,0,'ConnectError',0)""")
        with patch.object(Meter,"site",tmp_path),patch.object(Meter,"bind_account",return_value=None), \
                patch.object(runner,"totals",side_effect=[dict(ni=478,no=71,requests=k,usd=".01") for k in (2,1)]):
            with pytest.raises(RuntimeError,match="provider request"):
                reconcile.main()
            assert tuple(db.execute("SELECT state,reserved FROM req WHERE id=2").fetchone())==("unknown",100000000)
            assert not runner.pinned(db,"not_delivered/2")
            reconcile.main()
            assert tuple(db.execute("SELECT state,reserved FROM req WHERE id=2").fetchone())==("denied",0)
            assert runner.pinned(db,"not_delivered/2")["reason"]=="ConnectError"


def test_temporary_balance_error_never_dispatches_or_proceeds_unchecked():
    from reports.SocialExec_20261228.ct_compare import study
    from socialrsi.experiments.socialexec_main import budget
    meter = object.__new__(study.Meter)
    with patch.object(budget.CampaignMeter,"refresh",side_effect=study._TemporaryBalanceFailure) as read, \
            patch.object(study.time,"sleep"),patch.object(study.Meter,"ask") as dispatch:
        with pytest.raises(study._TemporaryBalanceFailure):
            meter.refresh()
        assert read.call_count==3
        dispatch.assert_not_called()
