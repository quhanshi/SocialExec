"""R15 approval of final actions, cross-turn adaptation, read-only probes and budgets."""
from copy import deepcopy
from dataclasses import replace
import json
from types import SimpleNamespace

import pytest

from socialrsi.adapters.benchmarks.rhs import RepeatedHideSeekAdapter
from socialrsi.agents.social_tom import SOCIAL_TOM_BUDGET_POLICY, ReviewOptions, build_social_tom_agent
from socialrsi.agents.social_tom.review import SeatHistory, prime_history, sensitivity
from socialrsi.experiments import social_review as pilot
from tests.social_tom.test_action_branches import Guest, ROWS, table


def state(n):
    return SimpleNamespace(round_no=n, evaluated_role="seeker", opponent_name="private-name",
                           cumulative_payoff=n-1, history=[dict(round=i, eval_choice=0, opp_choice=0,
                                                          eval_payoff=1, q_truth="private-truth")
                                                          for i in range(1,n)])


def fixture(arm, outputs, *, review="challenge", adapt=True, calls=5, revision=15):
    messages = []
    steps = iter(outputs)
    choices = {}

    def send(model, system, history, tools=None, **kw):
        messages.append((system, deepcopy(history), tools, kw))
        answer = next(steps)
        if answer == "install":
            reply = dict(text="", tool_calls=[dict(id="check", name="bash", input=dict(command=answer))],
                         finish_reason="tool_calls")
        elif isinstance(answer, str):
            reply = dict(text=answer, finish_reason="stop")
        elif isinstance(answer, dict):
            reply = answer
        else:
            reply = dict(text=json.dumps({"action": answer}), finish_reason="stop")
        return dict(usage=dict(input_tokens=20, output_tokens=10), **reply)

    agent = build_social_tom_agent(
        method_id=arm, benchmark="rhs", episode_key="test", seat_name="seeker", call_model=send,
        model="deepseek-fake", control_revision=revision,
        review_options=ReviewOptions(mode=review, adaptation=adapt) if revision == 15 else None,
        budget_policy=replace(SOCIAL_TOM_BUDGET_POLICY, max_model_calls_per_turn=calls))
    if getattr(agent, "workspace", None):
        agent.workspace.backend = Guest()

    def turn(n):
        current = state(n)
        for i, choice in choices.items():
            current.history[i-1].update(eval_choice=choice, eval_payoff=1-2*choice)
        current.cumulative_payoff = sum(row["eval_payoff"] for row in current.history)
        result = agent.decide_turn(adapter=RepeatedHideSeekAdapter(), state=current, seat_name="seeker",
                                   turn_idx=n, tag_prefix="test")
        choices[n] = result.action.payload["action"]
        return result

    return agent, turn, messages


@pytest.mark.parametrize("arm", pilot.ARMS)
def test_one_review_preserves_legal_draft_and_charges_both_requests(arm):
    _, turn, messages = fixture(arm, [0, 1])
    result = turn(1)
    audit = result.audit["decision_review"]
    assert audit["draft"] == {"action": 0} and audit["changed"] and audit["shown"]
    assert result.action.payload == {"action": 1} == result.audit["submitted_action"]["payload"]
    assert result.budget["model_calls"] == 2 and result.budget["total_tokens"] == 60
    assert result.call_records[-1]["stage"] == "decision_review"
    assert len(messages) == 2 and not messages[-1][2]
    assert "different legal alternative" in messages[-1][1][-1]["content"]


@pytest.mark.parametrize("arm", pilot.ARMS)
@pytest.mark.parametrize("revision", ["garbage", '{"action":9}', {"text":'{"action":1}', "finish_reason":"length"}])
def test_invalid_or_partial_revision_retains_valid_draft(arm, revision):
    _, turn, _ = fixture(arm, [0, revision])
    result = turn(1)
    assert not result.used_fallback and result.action.payload == {"action": 0}
    assert result.audit["decision_review"]["status"] in ("invalid", "incomplete")
    assert result.budget["model_calls"] == 2


@pytest.mark.parametrize("arm", pilot.ARMS)
def test_budget_modes_and_legacy_are_separate(arm):
    for kind, requests, status in [("off", 5, "disabled"), ("conditional", 5, "not_triggered"),
                                   ("challenge", 1, "budget")]:
        _, turn, messages = fixture(arm, [1], review=kind, calls=requests)
        r = turn(1)
        assert r.action.payload == {"action": 1} and len(messages) == 1
        assert r.audit["decision_review"]["status"] == status
    _, turn, messages = fixture(arm, [1, 0], review="neutral")
    assert turn(1).audit["decision_review"]["changed"]
    assert "last look" in messages[-1][1][-1]["content"]
    _, old, old_messages = fixture(arm, [1], revision=12)
    assert "decision_review" not in old(1).audit and len(old_messages) == 1


def test_current_version_evidence_uses_committed_action_only():
    agent, turn, messages = fixture("SocialExec", ["install", 0, 1, 0, 0, 0, 1], review="conditional")
    a = turn(1)
    assert a.audit["decision_review"]["sensitivity"]["disagreement"]
    assert a.audit["action_comparison"]["selected"] == 1
    assert agent.workspace.audit[0]["comparison_committed"] == 1
    b = turn(2)
    assert b.audit["comparison_feedback"]["probability"] == .2
    assert b.audit["adaptation"]["comparison"]["last_brier"] == pytest.approx(.64)
    assert not b.audit["adaptation"]["review_due"]
    c = turn(3)
    assert c.audit["adaptation"]["review_due"]
    assert "feedback" in c.audit["decision_review"]["triggers"]
    assert "private-name" not in str(messages) and "private-truth" not in str(messages)


def test_disabled_adaptation_and_real_sensitivity_for_simultaneous_play():
    _, turn, _ = fixture("SocialExec", ["install", 1, 1, 1, 0], adapt=False)
    t = turn(1)
    evidence = t.audit["decision_review"]["sensitivity"]
    # P(1)=.8. A shared 37.5% mixture with point mass at 0 makes P(1)=.5.
    assert evidence["side"] == "shared" and evidence["reply"] == 0
    assert evidence["mix"] == pytest.approx(.375)
    assert "adaptation" not in turn(2).audit


def test_conditional_scores_and_no_fabricated_ranking():
    own, other = ROWS
    comp = table(ROWS)
    assert sensitivity(comp, other["action"])["disagreement"]
    result = sensitivity(comp, own["action"])
    assert result["side"] == "draft" and result["reply"] == "withdraw"
    assert result["mix"] == pytest.approx((475-190)/(475+5))
    assert sensitivity(comp, {"action":"withdraw"}) == {"outside_table":True}
    assert sensitivity(None, own["action"]) == {}


def test_same_projected_history_for_all_arms_and_no_foreign_seat():
    adapter = RepeatedHideSeekAdapter()
    earlier = pilot.p._trial_projection(adapter, state(1), "seeker", 1)
    heads = set()
    for arm in pilot.ARMS:
        agent, turn, messages = fixture(arm, [0], review="off")
        prime_history(agent, [earlier])
        with pytest.raises(ValueError):
            prime_history(agent, [earlier])
        turn(2)
        heads.add(messages[0][1][0]["content"])
    assert len(heads)==1 and "Earlier seat observations" in next(iter(heads))
    assert "private-truth" not in str(heads) and "private-name" not in str(heads)
    with pytest.raises(ValueError):
        SeatHistory("rhs", "hider").observe(earlier)


def test_probe_has_separate_meter_no_action_response_and_no_hidden_state():
    native = RepeatedHideSeekAdapter()
    snapshot = pilot.p._snapshot(native, state(2), "seeker")
    _, messages = pilot.p.SEATS["rhs"]().render_turn_prompt(snapshot, "seeker")
    captured = [*messages, {"role":"assistant", "content":'{"action":0}', "reasoning_content":"forbidden"}]
    original = deepcopy(captured)

    def call(model, system, history, tools, **kw):
        assert "forbidden" not in str(history) and "private-truth" not in str(history)
        assert tools is None and kw["tag"]=="r15/judgment" and kw["max_tokens"]==21876
        assert "Prediction question" in str(history)
        return dict(text='{"0":0.7,"1":0.3}', usage={"input_tokens":20, "output_tokens":4})

    policy = replace(SOCIAL_TOM_BUDGET_POLICY, max_tokens_per_call=21876)
    saved = {}
    response = pilot.probe_request(SimpleNamespace(benchmark="rhs",model="fake",effort="low",budget_policy=policy),
                                   snapshot, None, captured, call, saved_input=saved)
    assert "forbidden" not in str(saved)
    assert pilot.p._digest([saved["system"], saved["messages"]]) == response["input_sha256"]
    assert response["probabilities"] == {"0":.7,"1":.3} and response["usage"]["output_tokens"] == 4
    assert captured == original and "observed" not in response


def test_wrong_controls_or_unknown_variants_are_rejected():
    with pytest.raises(ValueError):
        ReviewOptions(mode="invalid")
    with pytest.raises(ValueError):
        ReviewOptions(ct_preview="choose_for_me")
    with pytest.raises(ValueError):
        build_social_tom_agent(method_id="A", benchmark="ct", model="fake", episode_key="x", seat_name="P0",
                               call_model=None, control_revision=12, review_options=ReviewOptions())
    assert not pilot.parse_args([]).live
    assert pilot.parse_args([]).concurrency == 16
    with pytest.raises(SystemExit):
        pilot.parse_args(["--concurrency", "17"])


@pytest.mark.parametrize("arm", pilot.ARMS)
def test_config_controls_every_outgoing_request(monkeypatch, arm):
    from socialrsi.experiments import social_tom_suite as suite

    monkeypatch.setattr(suite, "load_max_output_tokens", lambda: 21876)
    unit = dict(item_id="rhs_s03", cluster_key="rhs_s03", evaluated_seat="seeker", other_roles="WSLS", env_seed=5,
                opening_sha256="mock", repeat=0, payload={})
    task, = suite.build_counterbalanced_episodes(benchmark="rhs", protocol_version="unit",
                    split="screen", unit_specs=[unit], arms=(arm,), model="deepseek-fake",
                    effort="low", run_mode="r15_pilot")
    policy = replace(task.budget_policy, **pilot.LIMITS)
    assert policy.max_tokens_per_call == 21876 and policy.max_total_tokens_per_turn is None
    agent, turn, seen = fixture(arm, [0, 1])
    agent.budget_policy = policy
    result = turn(1)
    assert [kw["max_tokens"] for _, _, _, kw in seen] == [21876, 21876]
    assert all(c["requested_max_tokens"] == 21876 for c in result.call_records)
    assert 'Return {"action":0} or {"action":1}' in seen[-1][1][-1]["content"]


@pytest.mark.parametrize("cap", [32768, 19763])
def test_toml_to_gateway_payload_for_action_repair_review_and_probe(tmp_path, monkeypatch, cap):
    """Inspect the exact transport arguments offline, including a nondefault TOML value."""
    import asyncio
    from socialrsi import env
    from socialrsi.adapters.models import tool_chat
    from socialrsi.experiments import social_tom_suite as suite

    (tmp_path / "llm.toml").write_text(f"[default]\nmax_output_tokens = {cap}\n", encoding="utf-8")
    monkeypatch.setattr(env, "DEFAULT_WORKSPACE_ROOT", tmp_path)
    unit = dict(item_id="rhs_s03", cluster_key="rhs_s03", evaluated_seat="seeker", other_roles="WSLS",
                env_seed=5, opening_sha256="fake", repeat=0, payload={})
    task, = suite.build_counterbalanced_episodes(benchmark="rhs", protocol_version="unit", split="screen",
                  unit_specs=[unit], arms=("A",), model="deepseek-fake", effort="low", run_mode="r15_pilot")
    task = replace(task, budget_policy=replace(task.budget_policy, **pilot.LIMITS))
    calls = []
    outputs = iter(["", '{"action":0}', '{"action":1}', '{"0":0.25,"1":0.75}'])

    async def transport(client, wire, *, role):
        assert client is None and role == "evaluated"
        calls.append(wire)
        return {"dumped":{"choices":[{"message":{"content":next(outputs)}, "finish_reason":"stop"}],
                          "usage":{"prompt_tokens":10, "completion_tokens":5}}}

    monkeypatch.setattr(tool_chat, "raw_chat", transport)
    snapshot = pilot.p._snapshot(RepeatedHideSeekAdapter(), state(1), "seeker")
    native = pilot.p.SEATS["rhs"]()
    with asyncio.Runner() as runner:
        chat = tool_chat.ToolChat(None)
        chat._runner, chat._client = runner, None
        agent = build_social_tom_agent(method_id="A", benchmark="rhs", episode_key="test", seat_name="seeker",
                                       model=task.model, call_model=chat, control_revision=15,
                                       budget_policy=task.budget_policy)
        decision = agent.decide_turn(adapter=native, state=snapshot, seat_name="seeker",
                                     turn_idx=1, tag_prefix="test")
        assert decision.repair_attempted and decision.audit["decision_review"]["changed"]
        assert decision.action.payload == {"action":1}
        probe = pilot.probe_request(task, snapshot, None, calls[-1]["messages"][1:], chat)
        assert probe["status"] == "valid" and probe["requested_max_tokens"] == cap
    assert [w["max_tokens"] for w in calls] == [cap]*4
    assert all("tools" not in w for w in calls)
