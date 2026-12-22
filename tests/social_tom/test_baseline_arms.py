"""Focal baselines and frozen-source invariants. No remote inference."""
from __future__ import annotations

from contextlib import closing
from copy import deepcopy
from dataclasses import replace
from hashlib import sha256
import json
from types import SimpleNamespace

import pytest

from socialrsi.adapters.benchmarks.ct import ColoredTrailsAdapter
from socialrsi.adapters.benchmarks.hanabi.smartbot import encode_before, encode_after
from socialrsi.adapters.benchmarks.rhs.adapter import RHSEpisodeState, RepeatedHideSeekAdapter
from socialrsi.agents.social_tom import build_social_tom_agent
from socialrsi.agents.social_tom.baseline_specs import BASELINES, FrozenProgram
from socialrsi.agents.social_tom.inference_baselines import _mycroft_turn
from socialrsi.agents.social_tom.local_baselines import (
    CTNegotiator, FrozenRunner, LocalAgent, player_seed, rhs_history_action,
)
from socialrsi.agents.social_tom.methods import (
    FOUR_METHODS, HANABI_FIVE_METHODS, SOCIAL_TOM_BUDGET_POLICY,
    allowed_methods_for_benchmark, method_alias, resolve_method_id,
)
from socialrsi.analysis.social_tom_summary import _validate_manifest_and_tasks, BatchValidationError
from socialrsi.experiments import ct, rhs, hanabi, social_tom_suite as suite


def policy_file(tmp_path, game="rhs"):
    text = 'def decide(obs, memory):\n    return {"action":0}\n'
    path = tmp_path/"policy.json"
    path.write_text(json.dumps(dict(format="socialrsi.frozen.v1", benchmark=game,
                                    sha256=sha256(text.encode()).hexdigest(), source=text)))
    return path


def play(agent, adapter, state, turn=1):
    return agent.decide_turn(adapter=adapter, state=state, seat_name=adapter.evaluated_seat(state),
                             turn_idx=turn, tag_prefix="test")


def get(method, game, chat=None, **kw):
    return build_social_tom_agent(method_id=method, benchmark=game, episode_key="x", seat_name="P0",
                                  call_model=chat or (lambda *_a, **_kw: pytest.fail("called model")),
                                  model="scripted", **kw)


def rhs_state(role="seeker"):
    return RHSEpisodeState(None, 123, role, "private_opponent_id", None)


@pytest.mark.parametrize("module,name,original", [(rhs,"rhs",FOUR_METHODS), (ct,"ct",FOUR_METHODS),
                                                  (hanabi,"hanabi",HANABI_FIVE_METHODS)])
def test_only_selected_arms_are_enabled(module, name, original):
    default = module.plan(SimpleNamespace(split="smoke"))
    assert {e.arm for e in default} == set(original)
    allowed = allowed_methods_for_benchmark(name)
    for method, spec in BASELINES.items():
        assert method_alias(method) == spec.alias
        if name in spec.tasks:
            assert method in allowed
            assert resolve_method_id(spec.alias.lower(), benchmark=name) == method
        else:
            assert method not in allowed
            with pytest.raises(ValueError):
                resolve_method_id(method, benchmark=name)
    assert not set(BASELINES).intersection(allowed_methods_for_benchmark("enact"))


def test_preview_mixed_and_zero_inference(monkeypatch):
    def preview(arms):
        ep = rhs.plan(SimpleNamespace(split="smoke", arms=arms, roles=["seeker"], opponents=["WSLS"]))
        return suite.preview_plan(manifest=rhs.build_manifest(ep), episodes=ep,
                                  est_calls_per_turn={"text_base": 1.1}, est_turns_per_episode=50)
    monkeypatch.setattr(suite, "load_prices", lambda *_: {})
    mixed = preview(["Random", "Structured", "A"])
    assert mixed["estimated_upper_bound"]["requests"] == 2*50*9
    assert mixed["estimated_requests_heuristic"] == 110
    monkeypatch.setattr(suite, "load_prices", lambda *_: pytest.fail("unexpected prices"))
    z = preview(["BestLag", "ToM2", "R18Script"])
    assert z["estimated_upper_bound"]["requests"] == z["estimated_requests_heuristic"] == 0


def test_local_batch_never_resolves_credentials(tmp_path, monkeypatch):
    tasks = rhs.plan(SimpleNamespace(split="smoke", arms=["Random"], roles=["seeker"], opponents=["WSLS"]))
    monkeypatch.setattr(suite, "load_gateway_credentials_checked", lambda *_: pytest.fail("credentials"))
    def exercise(**args):
        with pytest.raises(RuntimeError, match="model-free"):
            args["worker"](tasks[0], SimpleNamespace(docker_semaphore=None))
        return {"state":"completed", "error_count":0}
    monkeypatch.setattr(suite, "execute_batch", exercise)
    monkeypatch.setattr(suite, "summarize_social_tom_run", lambda *a, **kw: {})
    monkeypatch.setattr(suite, "play_social_tom_episode", lambda **kw: kw["call_model"]())
    suite.run_live_or_offline_batch(episodes=tasks, manifest=rhs.build_manifest(tasks), run_dir=tmp_path,
        adapter_factory=None, partner_controller_factory=None, max_balance_drop=None)
    paid = rhs.plan(SimpleNamespace(split="smoke", arms=["Structured"]))
    with pytest.raises(ValueError, match="max-balance-drop"):
        suite.run_live_or_offline_batch(episodes=paid, manifest=rhs.build_manifest(paid), run_dir=tmp_path,
            adapter_factory=None, partner_controller_factory=None, max_balance_drop=None)


def test_program_content_is_frozen_and_bound_to_manifest(tmp_path, monkeypatch):
    path = policy_file(tmp_path)
    with pytest.raises(ValueError, match="game mismatch"):
        FrozenProgram.read(path, "ct")
    with pytest.raises(ValueError, match="program"):
        rhs.plan(SimpleNamespace(arms=["Frozen"]))
    with pytest.raises(ValueError, match="program"):
        rhs.plan(SimpleNamespace(arms=["Random"], program=path))
    tasks = rhs.plan(SimpleNamespace(split="smoke", arms=["Frozen", "BestLag"], program=path))
    program = next(t.program for t in tasks if t.program)
    path.write_text(path.read_text().replace("action", "different"))
    with pytest.raises(ValueError, match="digest"):
        FrozenProgram.read(path, "rhs")
    monkeypatch.setattr(suite, "_docker_image_id", lambda _: "sha256:abc")
    m = rhs.build_manifest(tasks)
    assert m["docker_image_id"] == "sha256:abc" and m["frozen_program_sha256"] == program.sha256
    assert "different" not in program.source
    rows = {e.record_key: dict(**e.manifest_entry(), model_calls=0) for e in tasks}
    _validate_manifest_and_tasks(m, rows)
    row = next(r for r in rows.values() if r["arm"]=="frozen_policy")
    row["model_calls"] = 1
    with pytest.raises(BatchValidationError, match="model-free"):
        _validate_manifest_and_tasks(m, rows)
    row["model_calls"], row["program_sha256"] = 0, "changed"
    with pytest.raises(BatchValidationError, match="policy"):
        _validate_manifest_and_tasks(m, rows)


def test_frozen_execution_retains_memory_only_in_guest(tmp_path, monkeypatch):
    from socialrsi.agents.social_tom import local_baselines as local
    p = FrozenProgram.read(policy_file(tmp_path), "rhs")
    code = []
    def guest(*args, files):
        assert files == {"policy.py":p.source.encode()}
        def run(text, timeout_s):
            code.append(text)
            return {"ok": True, "stdout": '{"action":1}'}
        return SimpleNamespace(run_code=run, close=lambda: code.append("closed"))
    monkeypatch.setattr(local, "python_session", guest)
    actor = get("Frozen", "rhs", program=p)
    for n in (1, 2):
        t=play(actor, RepeatedHideSeekAdapter(), rhs_state(), n)
        assert t.action.payload == {"action":1} and not t.call_records
    actor.close()
    assert "_memory = {}" in code[0] and "_memory = {}" not in code[1]
    assert code[2] == "closed" and not any("private_opponent_id" in step for step in code)
    with pytest.raises(ValueError, match="changed"):
        FrozenRunner(replace(p, source="altered"), 1, "image", None)


def test_bad_program_is_not_an_infrastructure_fallback(tmp_path, monkeypatch):
    from socialrsi.agents.social_tom import local_baselines as local
    info = {"ok":False, "timed_out":True, "stderr":"timeout"}
    monkeypatch.setattr(local, "python_session", lambda *a, **kw:
                        SimpleNamespace(run_code=lambda *_a, **_kw: info))
    actor=get("Frozen","rhs",program=FrozenProgram.read(policy_file(tmp_path),"rhs"))
    result=play(actor, RepeatedHideSeekAdapter(),rhs_state())
    assert not result.action and result.error_category=="program_error" and not result.used_fallback
    info["sandbox_error"]=True
    with pytest.raises(RuntimeError,match="isolation"):
        play(actor, RepeatedHideSeekAdapter(),rhs_state())


def test_structured_reply_does_not_override_the_final_choice():
    seen=[]
    def model(model, system, messages, **kw):
        seen.append((system,messages,kw))
        return {"text":json.dumps(dict(opponent_pattern="repeat", opponent_next_action=0,
                                       my_best_action=1, final_action=0))}
    r=play(get("Structured","rhs",model), RepeatedHideSeekAdapter(),rhs_state("hider"))
    assert len(seen)==1 and "private_opponent_id" not in str(seen)
    assert r.action.payload=={"action":0} and r.audit["structured"]["role_consistent"]
    assert not r.audit["structured"]["followed_best"]
    assert seen[0][2]["max_tokens"] == SOCIAL_TOM_BUDGET_POLICY.max_tokens_per_call
    assert "opponent_pattern" in seen[0][0] and '"reasoning":' not in str(seen[0][1])


def test_structured_format_repair_and_note_lifecycle():
    replies=iter(['{"action":0}', '{"opponent_pattern":"x","opponent_next_action":1,'
                  '"my_best_action":1,"final_action":1}'])
    model=lambda *a,**kw: {"text":next(replies)}
    r=play(get("Structured","rhs",model),RepeatedHideSeekAdapter(),rhs_state())
    assert r.repair_attempted and r.budget["model_calls"]==2 and r.action.payload=={"action":1}
    inputs=[]
    def notes(model, system, messages, **kwargs):
        inputs.append(str(messages))
        return {"text":'{"action":0,"_memory":"a private observation"}'}
    agent=get("Notes","rhs",notes)
    for i,a in enumerate((agent,agent,get("Notes","rhs",notes))):
        assert play(a,RepeatedHideSeekAdapter(),rhs_state(),i+1).action.payload=={"action":0}
    assert ["a private observation" in s for s in inputs]==[False,True,False]


def test_ct_kr_separates_private_goal_and_uses_prediction():
    board=ct.plan(SimpleNamespace(split="smoke",arms=["KR"]))[0]
    adapter=ColoredTrailsAdapter()
    state=adapter.initialize(board.manifest_entry())
    seen=[]
    def model(model,system,messages,**kw):
        seen.append(deepcopy(messages))
        return {"text":'{"desired_holding":"PUBLIC_FORECAST"}' if len(seen)==1 else '{"action":"withdraw"}'}
    result=play(get("KR","ct",model),adapter,state)
    first=json.loads(seen[0][0]["content"])
    assert not {"own_goal","own_initial_utility","opponent_goal","seed"}.intersection(first)
    assert "PUBLIC_FORECAST" in str(seen[1])
    assert result.action.name=="withdraw" and result.budget["subcalls"]==1
    view=adapter.seat_view(state,adapter.evaluated_seat(state)).extra_visible
    assert CTNegotiator(0,view,dummy=0).act(view)==CTNegotiator(0,view,dummy=11).act(view)


def test_rhs_policies_and_past_only_tomsup(monkeypatch):
    from socialrsi.adapters.benchmarks.rhs import tomsup_bridge as bridge
    calls=[]
    class Session:
        def reset(self,**kw):
            calls.append(kw)
        def call(self,cmd,**kw):
            calls.append((cmd,kw))
            return {"action":1}
        def close(self):
            calls.append("closed")
    monkeypatch.setattr(bridge,"TomSupSession",Session)
    actor=get("ToM2","rhs",actor_seed=456)
    view={"history":[],"role":"seeker"}
    actor.choose(view)
    view["history"]=[dict(my_choice=1,opponent_choice=0)]
    actor.choose(view)
    actor.close()
    assert calls==[dict(opponent_name="ToM2",opp_agent_index=0,seed=456),
                   ("actor_move",{"previous":None}),("actor_move",{"previous":0}),"closed"]
    assert rhs_history_action("alternate_rhs",view,1)==0
    assert rhs_history_action("fp_rhs",view,1)==0
    assert rhs_history_action("fp_rhs",{**view,"role":"hider"},1)==1
    view["history"]=[dict(my_choice=i%2,opponent_choice=(i+1)%2) for i in range(8)]
    assert rhs_history_action("lag_rhs",view,0)==1
    assert player_seed("rhs","x","seeker",0)!=player_seed("rhs","x","seeker",1)


def test_hanabi_projections_do_not_expose_unobserved_cards():
    v=dict(observer_player="P0",current_player="P1",own_card_knowledge=[
            dict(color=None,rank=None,plausible_colors=["R"],plausible_ranks=[0,1])],
           partner_card_knowledge=[dict(color="G",rank=None)],partner_hand=[dict(color="G",rank=3)],
           fireworks=dict.fromkeys("RYGWB",0),life_tokens=3,information_tokens=6,deck_size=19,
           discard_pile=[],recent_public_moves=[],legal_moves=[],truth="DO_NOT_SEND")
    assert encode_before(v)==[1,1,6,3,19,0,0,0,0,0,1,2,3]
    assert "DO_NOT_SEND" not in _mycroft_turn(v) and "plausible" not in _mycroft_turn(v)
    after=deepcopy(v)
    after["own_card_knowledge"][0]["rank"]=1
    after["recent_public_moves"]=[dict(player="P1",move={"action_type":"REVEAL_RANK","rank":1})]
    assert encode_after(v,after)==["R",1,1,0]
    after["recent_public_moves"]=[dict(player="P1",move={"action_type":"PLAY","card_index":0})]
    after["fireworks"]["G"]=1
    assert encode_after(v,after)==["P",0,2,0]


@pytest.mark.parametrize("method,persistent",[("CodeAct",False),("CodeActMemory",True)])
def test_codeact_executes_an_action_and_bounds_session_lifetime(method,persistent,monkeypatch):
    from socialrsi.agents.social_tom import inference_baselines as agents
    events=[]
    seeds=[]
    class Session:
        def __init__(self,*a,action_handler,**kw):
            events.append("new")
            self.submit=action_handler
        def run_code(self,code):
            seeds.extend(line for line in code.splitlines() if line.startswith("_rng.seed("))
            assert "private_opponent_id" not in code and "obs =" in code
            assert not self.submit("unknown",{})["ok"]
            assert self.submit("submit",{"action":{"action":1}})["ended_turn"]
            return {"ok":True}
        def close(self):
            events.append("closed")
    monkeypatch.setattr(agents,"python_session",Session)
    model=lambda *a, **kw: {"text":"\x60\x60\x60python\nsubmit({'action':1})\n\x60\x60\x60"}
    agent=get(method,"rhs",model)
    for n in (1,2):
        res=play(agent,RepeatedHideSeekAdapter(),rhs_state(),n)
        assert res.action.payload=={"action":1} and res.budget["tool_calls"]==1
    agent.close()
    assert events == ["new","closed"]*(1 if persistent else 2)
    assert len(set(seeds)) == len(seeds) == (1 if persistent else 2)


@pytest.mark.parametrize("method,expected", [("CodeAct", [0, 0, 0]), ("CodeActMemory", [0, 1, 0])])
def test_real_guest_resets_between_episodes_and_refreshes_obs(method, expected):
    image = suite._docker_image_id("socialexec-ci:py312")
    if not image:
        pytest.skip("Requires the isolated SocialExec guest")
    seen = []

    def chat(model, system, messages, **kwargs):
        step = [0, 1, 0][len(seen)]
        code = ("visits = globals().get('visits', -1) + 1\n"
                f"assert obs['completed_rounds'] == {step}\n"
                "submit({'action':visits})")
        return {"text": "```python\n" + code + "\n```"}

    for length in (2, 1):
        with closing(get(method, "rhs", chat, docker_image=image)) as actor:
            state = rhs_state()
            for n in range(length):
                result = play(actor, RepeatedHideSeekAdapter(), state, n+1)
                assert not result.used_fallback and not result.repair_attempted
                assert result.audit["python"][0]["ok"] and result.budget["model_calls"] == 1
                seen.append(result.action.payload["action"])
                state.history.append(dict(round=n+1, eval_choice=seen[-1], opp_choice=0, eval_payoff=1))
                state.round_no += 1
    assert seen == expected
