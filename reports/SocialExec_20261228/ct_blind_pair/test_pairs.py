"""Offline tests of masking, event assignment, scoring, and order reversal."""
from copy import deepcopy
import json

import pytest

from reports.SocialExec_20261228.ct_blind_pair import pairs, score, study


def pair(flip=False):
    a=dict(move=dict(action="propose",offer=[0,1,1,2,1]),forecast_required=True)
    b=dict(move=dict(action="accept"),forecast_required=False)
    return dict(uid="private",key="private",group="fresh",flip=flip,
                data=dict(view={},history=[],candidates=[a,b]))


def response(left,right):
    return json.dumps(dict(A=left,B=right))


@pytest.mark.parametrize("flip",[False,True])
def test_pair_is_blind_and_swaps_exactly(flip):
    p=pair(flip)
    snapshot=deepcopy(p)
    first,swap=(pairs.messages(p,x) for x in pairs.ORDERS)
    assert p==snapshot and first[0]==swap[0]
    a,b=[json.loads(x[1]["content"]) for x in (first,swap)]
    assert set(a)==set(b)=={"view","history","A","B"}
    assert a["A"]==b["B"] and a["B"]==b["A"]
    assert all(s not in first[1]["content"] for s in ("fresh","private","program","draft"))
    for order,v in zip(pairs.ORDERS,(a,b)):
        ps=[.8 if v[k]["forecast_required"] else None for k in ("A","B")]
        assert study.parse(response(*ps),p,order)==[.8,None]


@pytest.mark.parametrize("extra",["score","p","author","success_net"])
def test_no_source_fields(extra):
    p=pair()
    p["data"]["candidates"][0][extra]="leaked"
    with pytest.raises(RuntimeError):
        pairs.messages(p,"first")


def test_no_hidden_observations():
    p=pair()
    p["data"]["view"]["opponent_goal"]=[2,2]
    with pytest.raises(RuntimeError):
        pairs.messages(p,"first")


@pytest.mark.parametrize("raw",[response(.3,.5),response(None,None),response(-1,None),
                                response(True,None),response("0.5",None),response(1.01,None),
                                response(float("nan"),None),'{"A":0.7,"A":0.4,"B":null}',
                                '{"A":0.4,"B":null,"choice":"A"}'])
def test_invalid_answers_do_not_become_predictions(raw):
    with pytest.raises(ValueError):
        study.parse(raw,pair(),"first")


def test_different_events_do_not_require_sum_one():
    p=pair()
    p["data"]["candidates"][1]["forecast_required"]=True
    assert study.parse(response(.8,.6),p,"swap")==[.6,.8]
    assert score.mean_pair([.6,.2],[.2,.9])==pytest.approx([.4,.55])
    assert score.mean_pair([.5,None],[.7,None])==[.6,None]


def test_format_only_retry():
    ans=iter([response(.5,.4),response(.7,None)])
    obj=study.one(lambda *_:next(ans),pair(),"first")
    assert obj["forecasts"]==[.7,None] and len(obj["attempts"])==2


def test_expected_return_rather_than_probability_and_program_tie_break():
    a=dict(p=.8,success_net=3,failure_net=-1)
    b=dict(p=.1,success_net=9,failure_net=-1)
    req=dict(program=a,draft=b)
    assert score.choose(req,[.8,.4])[1]=="draft"
    assert score.choose(req,[.5,.2])[1]=="program"
    assert score.choose(req,[.5,.15])[1]=="program"
    req["draft"]=dict(p=1,success_net=2,failure_net=None)
    assert score.choose(req,[.6,None])[1]=="draft"
    with pytest.raises(RuntimeError):
        score.choose(req,[.6,.8])


def test_brier_scores_only_applicable_events_and_ranks_unambiguous_pairs():
    n,v,o=score.metrics([.6,.2],[1,0])
    assert n==2 and v==pytest.approx(.1) and o=="right"
    assert score.metrics([.6,.2],[0,1])[-1]=="wrong"
    assert score.metrics([.6,.6],[1,0])[-1]=="tie"
    assert score.metrics([.6,.6],[1,1])[-1] is None
    assert score.metrics([None,.5],[None,1])==(1,.25,None)
    with pytest.raises(RuntimeError):
        score.metrics([None,.5],[1,1])


def test_stability_matches_actual_candidates_not_column_names():
    r=dict(uid="x",draft_first=True,first_program_p=None,swap_program_p=None,
           first_draft_p=.9,swap_draft_p=.7,first_choice="draft",swap_choice="program",
           switch=True,score_changed=True)
    s=score.stability("test",[r])
    assert s["mean_absolute_shift"]==pytest.approx(.2)
    assert s["mean_first_minus_second"]==pytest.approx(.2) and s["chose_first"]==2
    assert s["switch"]==s["score_changed"]==1
    r.update(draft_first=False)
    s=score.stability("test",[r])
    assert s["mean_first_minus_second"]==pytest.approx(-.2) and s["chose_first"]==0


@pytest.mark.parametrize("code,billed,expected",[("ConnectTimeout",False,True),
                                               ("ConnectTimeout",True,False),
                                               ("ReadTimeout",False,False)])
def test_no_unverified_connection_holds_released(monkeypatch,tmp_path,code,billed,expected):
    from contextlib import closing
    ledger,runner=study.ledger,study.runner
    monkeypatch.setattr(study.Meter,"site",tmp_path)
    monkeypatch.setattr(study.Meter,"ceiling_usd",1.)
    monkeypatch.setattr(study.Meter,"bind_account",staticmethod(lambda db:None))
    monkeypatch.setattr(runner,"totals",lambda acct:dict(requests=int(billed),ni=0,no=0,usd="0"))
    with closing(ledger.open_db(tmp_path)) as db:
        ledger.pin(db,"before",dict(requests=0,ni=0,no=0,usd="0"))
        db.execute("INSERT INTO req(state,reserved,code,http,ni,no) VALUES ('unknown',100000000,?,0,0,0)",(code,))
    if expected:
        study.settle()
    else:
        with pytest.raises(RuntimeError):
            study.settle()
    with closing(ledger.open_db(tmp_path,True)) as db:
        current=tuple(db.execute("SELECT state,reserved FROM req").fetchone())
        assert current==(("denied",0) if expected else ("unknown",100000000))
        assert bool(runner.pinned(db,"not_delivered/1"))==expected


def test_connect_retry_does_not_repeat_ambiguous_requests(monkeypatch):
    import httpx
    from unittest.mock import Mock
    monkeypatch.setattr(study.time, "sleep", lambda _:None)
    client=Mock()
    client.post.side_effect=[httpx.ConnectError("before"),httpx.ConnectTimeout("before"),"ok"]
    assert study.ConnectingClient(client).post("same")=="ok"
    assert client.post.call_count==3
    client.post.reset_mock()
    client.post.side_effect=httpx.ReadTimeout("after")
    with pytest.raises(httpx.ReadTimeout):
        study.ConnectingClient(client).post("same")
    assert client.post.call_count==1


@pytest.mark.parametrize("age,read_age,billed,expected",[(700,250,False,False),(750,50,False,False),
                                                       (800,300,True,False),(800,300,False,True)])
def test_disconnect_needs_quiet_counters_and_no_missing_debit(monkeypatch,tmp_path,age,read_age,billed,expected):
    from contextlib import closing
    ledger,runner=study.ledger,study.runner
    monkeypatch.setattr(study.Meter,"site",tmp_path)
    monkeypatch.setattr(study.Meter,"ceiling_usd",1.)
    monkeypatch.setattr(study.Meter,"bind_account",staticmethod(lambda db:None))
    amount=dict(requests=int(billed),ni=0,no=0,usd="0")
    monkeypatch.setattr(runner,"totals",lambda acct:amount)
    now=study.time.time()
    with closing(ledger.open_db(tmp_path)) as db:
        ledger.pin(db,"before",dict(requests=0,ni=0,no=0,usd="0"))
        ledger.pin(db,"quiet/1/previous",dict(at=now-read_age,provider={k:str(v) for k,v in amount.items()}))
        db.execute("INSERT INTO req(state,reserved,code,http,ni,no,started) VALUES ('unknown',100000000,"+
                   "'RemoteProtocolError',0,0,0,?)",(now-age,))
    if expected:
        study.settle()
    else:
        with pytest.raises(RuntimeError):
            study.settle()
    with closing(ledger.open_db(tmp_path,True)) as db:
        assert db.execute("SELECT reserved FROM req").fetchone()[0]==(0 if expected else 100000000)
        assert bool(runner.pinned(db,"no_debit_observed/1"))==expected


def test_amd_matches_blinded_messages():
    from reports.SocialExec_20261228.ct_blind_pair import amd
    msg=pairs.messages(pair(),"first")
    body=amd.payload(msg)
    assert body["model"]=="Qwen4-35B-A3B" and body["messages"]==msg
    assert body["max_tokens"]==32768 and body["reasoning_effort"]=="high"
    assert "temperature" not in body and body["response_format"]=={"type":"json_object"}


def test_amd_shards_cover_each_prompt_once():
    from reports.SocialExec_20261228.ct_blind_pair.amd import lane_tasks
    for start in range(38):
        a,b=[lane_tasks(list(range(38)),i,start,38) for i in (1,2)]
        assert sorted(a+b)==list(range(start,38)) and abs(len(a)-len(b))<=2
        assert not ({i//2 for i in a}&{i//2 for i in b})


def test_amd_completion_tokens_include_reasoning():
    from reports.SocialExec_20261228.ct_blind_pair.amd import qwen_usage
    for total in (14225,7484):
        res=qwen_usage(dict(prompt_tokens=724,completion_tokens=6760,total_tokens=total,
                         completion_tokens_details=dict(reasoning_tokens=6741)))
        assert res["input_tokens"]==724 and res["output_tokens"]==6760 and res["reasoning_tokens"]==6741


def test_amd_usage_requires_a_unique_unused_counter():
    from reports.SocialExec_20261228.ct_blind_pair.amd_usage import counts, match, MODEL
    item=dict(requested_model=MODEL,prompt_tokens=724,completion_tokens=6760,
              reasoning_tokens=6741,total_tokens=7484)
    r=dict(usage=dict(input_tokens=724,output_tokens=13501,reasoning_tokens=6741))
    pool=counts([item,dict(item,has_error=True),dict(item,requested_model="unused")])
    assert match(r,pool)["extra_counted"]==6741
    with pytest.raises(RuntimeError,match="ambiguous"):
        match(r,pool)
    duplicate=dict(item,completion_tokens=13501,total_tokens=14225)
    with pytest.raises(RuntimeError,match="ambiguous"):
        match(r,counts([item,duplicate]))


def test_probability_error_components_average_within_action_pair():
    from reports.SocialExec_20261228.ct_blind_pair.consistency import components
    def row(a,b):
        item=dict(events="2",program_actual="1",draft_actual="0")
        for name in (*score.BASE,*score.BLIND):
            item.update({name+"_program_p":a,name+"_draft_p":b,
                         name+"_brier":((a-1)**2+b**2)/2,name+"_rank":"right" if a>b else "wrong"})
        return item
    values=list(components("tiny",[[row(.5,.5),row(.5,.5)],[row(1.,0.)]]))
    assert all(v["pairs"]==2 and v["level"]==0 and v["difference"]==.125 and
               v["rank_accuracy"]==.5 for v in values)


def test_amd_stream_transport_keeps_only_finished_answer(monkeypatch):
    import httpx
    from reports.SocialExec_20261228.ct_blind_pair import amd
    msg=pairs.messages(pair(),"first")
    body=amd.payload(msg)
    sent=[]
    answer=response(.55,None)
    def mock(request):
        sent.append(json.loads(request.content))
        if len(sent)==1:
            return httpx.Response(429,headers={"Retry-After":"30"})
        chunks=[{"id":"test","model":amd.MODEL,"choices":[{"delta":{"reasoning_content":"ignored"}}]},
                {"choices":[{"delta":{"content":answer[:5]}}]},
                {"choices":[{"delta":{"content":answer[5:]},"finish_reason":"stop"}]},
                {"choices":[],"usage":{"prompt_tokens":688,"completion_tokens":1234}}]
        return httpx.Response(200,text="".join("data: "+json.dumps(c)+"\n\n" for c in chunks)+"data: [DONE]\n\n")
    delays=[]
    monkeypatch.setattr(amd.time,"sleep",delays.append)
    monkeypatch.setattr(amd,"guard_paid_request",lambda:None)
    with httpx.Client(transport=httpx.MockTransport(mock)) as c:
        result=amd.transmit(c,body,lambda:None)
    assert delays==[30] and sent==[dict(body,stream=True,stream_options={"include_usage":True})]*2
    assert result["model"]==amd.MODEL and result["answer"]==answer and "ignored" not in str(result)
    assert result["usage"]["output_tokens"]==1234 and result["finish"]=="stop"


def test_short_request_hold_respects_full_output_and_dollar_cap(monkeypatch,tmp_path):
    from contextlib import closing
    from types import SimpleNamespace
    from decimal import Decimal
    from unittest.mock import Mock
    import httpx
    from socialrsi.experiments.socialexec_loop import ledger, gateway
    from socialrsi.experiments.socialexec_main import budget
    short=study.ShortPacketMeter
    assert ledger.Meter.request_hold==study.Meter.request_hold==gateway.RESERVE==100_000_000
    assert short.request_hold>gateway.guarded(gateway.nano(Decimal(2)*(8192+4*32768)/6700000))
    monkeypatch.setattr(short,"ceiling_usd",1.0)
    monkeypatch.setattr(short,"site",tmp_path)
    monkeypatch.setattr(budget,"credentials",lambda route:SimpleNamespace(api_key="mock"))
    monkeypatch.setattr(gateway,"balance",lambda _:Decimal(1))
    raw=httpx.Response(200,json={"model":"deepseek-v4-1-flash-261214",
        "usage":{"cost":0.01,"prompt_tokens":600,"completion_tokens":16600},
        "choices":[{"message":{"content":"{}"},"finish_reason":"stop"}]})
    transport=Mock()
    transport.post.return_value=raw
    monkeypatch.setattr(ledger.httpx,"Client",lambda **params:transport)
    with closing(ledger.open_db(tmp_path)) as db:
        with pytest.raises(RuntimeError,match="settle first"):
            short(db,"second")
        # 80 requests, each costing 0.0118 at this rate.
        for _ in range(80):
            db.execute("INSERT INTO req(state,model,ni,no,hit,usd,reserved,started,ended) "+
                       "VALUES('ok','deepseek-v4-1-flash-261214',660,19600,0,'0.0118',11800000,1,2)")
        ledger.pin(db,"ct_reconciled/80",dict(provider=dict(usd="0.944")))
        m=short(db,"second")
        message=[dict(role="system",content="test"),dict(role="user",content="{}")]
        with pytest.raises(RuntimeError,match="bound"):
            m.ask("first/large",1,3,[message[0],dict(message[1],content="x"*4096)])
        assert m.ask("first/one",1,3,message)=="{}"
        assert m.held==956500000 and m.active==0 and m.cap==1_000_000_000
        assert db.execute("SELECT max(protected) FROM usage_log").fetchone()[0]==996000000
        with pytest.raises(ledger.Halt,match="budget_guard"):
            m.ask("swap/two",1,3,message)
        assert transport.post.call_count==1
        db.execute("UPDATE req SET usd='0.0236' WHERE id=1")
        with pytest.raises(RuntimeError,match="rate"):
            m.encode(message,3)
        db.execute("UPDATE req SET usd='0.0118' WHERE id=1")
        ledger.pin(db,"ct_reconciled/81",dict(provider=dict(usd="0.954")))
        ledger.pin(db,"approved_completion",dict(total_cap=study.APPROVED_TOTAL,
                                                  workers=16,request_hold=short.request_hold))
        monkeypatch.setattr(short,"ceiling_usd",study.APPROVED_TOTAL)
        extended=short(db,"second")
        assert extended.cap==extended.capacity==1_500_000_000
        assert extended.held==956500000 and extended.max_active==16
        assert study.runner.pinned(db,"limits")==[1_000_000_000,100_000_000,"1.25"]


def test_recovery_protects_lost_reply_and_retries_unchanged(monkeypatch,tmp_path):
    from contextlib import closing, nullcontext
    from socialrsi.experiments.socialexec_loop import ledger, gateway
    item=pair()
    request=gateway.wire(pairs.messages(item,"first"),3)
    monkeypatch.setattr(study.Meter,"ceiling_usd",1.)
    monkeypatch.setattr(study.Meter,"site",tmp_path)
    monkeypatch.setattr(study.Meter,"bind_account",staticmethod(lambda db:None))
    monkeypatch.setattr(study,"route",lambda *a:tmp_path/"saved.json")
    monkeypatch.setattr(study,"jobs",lambda group:[(item,"first")])
    current=dict(requests="2",ni="1500",no="12000",usd="0.02")
    monkeypatch.setattr(study.runner,"totals",lambda _:dict(current))
    dispatch=[]
    def reply(label,turn,msg):
        dispatch.append(gateway.wire(msg,3))
        return response(.8,None)
    monkeypatch.setattr(study.runner,"client",lambda *a:nullcontext(reply))
    with closing(ledger.open_db(tmp_path)) as db:
        ledger.pin(db,"before",dict.fromkeys(current,0))
        ledger.pin(db,"quiet/2/1",dict(provider=current,at=1))
        db.execute("INSERT INTO req(state,model,usd,ni,no,reserved,started,ended) "+
                   "VALUES('ok','deepseek-v4-1-flash-261214','0.01',700,6000,12500000,1,2)")
        db.execute("INSERT INTO req(state,reserved,scenario,trial,body,code,started,ended) VALUES "+
                   "('unresolved_held',100000000,'first/fresh/private/r0',3,?,'RemoteProtocolError',1,2)",(request,))
    current["requests"]="3"
    with pytest.raises(RuntimeError,match="unstable debit"):
        study.redeliver()
    assert dispatch==[]
    current["requests"]="2"
    study.redeliver()
    assert dispatch==[request]
    with closing(ledger.open_db(tmp_path,True)) as db:
        assert [r[0] for r in db.execute("SELECT reserved FROM req ORDER BY id")]==[10_000_000,100_000_000]
