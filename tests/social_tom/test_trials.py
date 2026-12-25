"""Private, seat-projected examples and optional evidence-producing policies."""
import json
from types import SimpleNamespace

import pytest

from socialrsi.adapters.benchmarks.rhs import RepeatedHideSeekAdapter
from socialrsi.agents.social_tom import build_social_tom_agent, resolve_method_id
from socialrsi.agents.social_tom.policy import install_command, policy_advice
from socialrsi.agents.social_tom.workspace_c import workspace_options
from socialrsi.experiments import rhs, social_tom_suite
from socialrsi.workspace.shell import ShellWorkspace
from socialrsi.workspace.shell_backend import ShellExecResult


RULE = """def choose(c):
    if not trials:
        return 'insufficient examples'
    old, replies = trials[-1]
    assert old['round_no'] == c['round_no'] - 1
    assert replies == moves[-1:]
    if c['round_no'] == 3:
        return '{"action": 1}'
    return {'action': int(replies[0]['my_choice'])}
"""


def state(n):
    return SimpleNamespace(round_no=n, evaluated_role="seeker", events=[],
                           history=[dict(round=i, eval_choice=1, opp_choice=1, eval_payoff=1,
                                         q_truth=.51, b_truth=.34) for i in range(1,n)],
                           opponent_name="secret", cumulative_payoff=n - 1)


def ws(arm):
    return ShellWorkspace(episode="test", seat="seeker", **workspace_options(resolve_method_id(arm)))


@pytest.mark.parametrize(("fields", "access"), [
    ({"board": [[0]]}, "c['board'][r][col]"),
    ({"partner_hand": []}, "k['color']"),
    ({"round_history": []}, "moves[i]['my_choice']"),
])
def test_trial_hints_use_real_keys_and_count_only_prior_decisions(fields, access):
    shell = ws("S3")
    for step in (1, 2):
        shell.begin_turn(context={"seat":"seeker", "round":step}, history=[], events=[],
                         public_moves=[], parameters=fields)
        assert f"{step-1} past trials" in shell.turn_hint()
        assert access in shell.turn_hint()


def test_hanabi_prompt_labels_match_the_actual_context_keys(monkeypatch):
    from socialrsi.workspace import hanabi_faces
    from socialrsi.adapters.benchmarks.hanabi import HanabiAdapter

    adapter = HanabiAdapter()
    card = dict(color="Y", rank=1)
    known = dict(color=None, rank=1, plausible_colors=["R", "Y"], plausible_ranks=[1])
    fields = dict(rank_copies=[3,2,2,2,1], fireworks={"Y": 0}, partner_hand=[card],
                  own_card_knowledge=[known], partner_card_knowledge=[known], discard_pile=[],
                  deck_size=40, life_tokens=3, information_tokens=8, legal_moves=[])
    view = SimpleNamespace(extra_visible=hanabi_faces.to_faces(fields), visible_messages=[])
    monkeypatch.setattr(adapter, "seat_view", lambda state, seat: view)
    state = SimpleNamespace(public_log=[])
    _, messages = adapter.render_turn_prompt(state, "P0")
    shown = messages[-1]["content"]
    projection = adapter.shell_projection(state, "P0", 1)["parameters"]
    for key in projection["own_card_knowledge"][0]:
        assert f"{key}=" in shown
    assert "hinted_color=" not in shown and "rank_idx=" not in shown
    assert "Y2 (rank=2)" in shown
    assert "ranks 1..5" in shown


def test_projection_keeps_public_contexts_and_exact_action_windows():
    shell = ws("S3")
    moves = [{"player": "other", "id": 1}]
    original = [1, 2]
    for step in range(1,4):
        context = {"seat": "seeker", "round": step}
        shell.begin_turn(context=context, history=[], events=[], public_moves=moves, parameters={"data": original})
        data = json.loads(shell._inputs["trials.json"])
        assert data["moves"] == moves
        assert [index for _, index in data["views"]] == list(range(1, step * 2 - 1, 2))
        assert "trials" not in json.loads(shell._inputs["context.json"])
        if step > 1:
            assert data["views"][0][0]["data"] == [1, 2]
        original.append(3)
        moves.extend([{"player":"seeker", "id":step*2}, {"player":"other", "id":step*2+1}])
    moves[0]["id"] = -1
    with pytest.raises(ValueError, match="history changed"):
        shell.begin_turn(context={"seat":"seeker","round":4}, history=[], events=[], public_moves=moves)
    assert "trials.json" not in ws("S1")._inputs


def test_batch_uses_the_frozen_image_after_a_tag_changes(tmp_path, monkeypatch):
    image = "sha256:" + "1" * 64
    other = "sha256:" + "2" * 64
    manifest = {"arms":[resolve_method_id("S3")], "experiment_id":"example",
                "docker_image":"latest", "docker_image_id":image}
    seen = []
    def mock_batch(*, tasks, prepare, worker, **kwargs):
        prepare(tmp_path)
        for task in tasks:
            worker(task, SimpleNamespace(docker_semaphore=None))
        return {"state":"completed"}
    def play(*, docker_image, **kwargs):
        seen.append(docker_image)
        return {},{}
    monkeypatch.setattr(social_tom_suite, "execute_batch", mock_batch)
    monkeypatch.setattr(social_tom_suite, "summarize_social_tom_run", lambda *a, **kw:{})
    monkeypatch.setattr(social_tom_suite, "play_social_tom_episode", play)
    monkeypatch.setattr(social_tom_suite, "_docker_image_id", lambda tag: image if tag==image else other)
    kwargs = dict(episodes=[object(),object()], manifest=manifest, run_dir=tmp_path, adapter_factory=None,
                  partner_controller_factory=None, offline_call_model=object(), max_balance_drop=1,
                  docker_image="latest")
    social_tom_suite.run_live_or_offline_batch(**kwargs)
    assert seen == [image,image]
    monkeypatch.setattr(social_tom_suite, "_docker_image_id", lambda tag: None)
    with pytest.raises(RuntimeError, match="Frozen Docker image"):
        social_tom_suite.run_live_or_offline_batch(**kwargs)
    assert seen == [image,image]


def test_fresh_workspace_has_no_earlier_decision_snapshot():
    adapter = RepeatedHideSeekAdapter()
    s = state(40)
    shell = ws("S4")
    shell.begin_turn(**adapter.shell_projection(s, "seeker", 1), public_moves=adapter.workspace_moves(s, "seeker"))
    data = json.loads(shell._inputs["trials.json"])
    assert len(data["moves"]) == 39 and not data["views"]
    assert "simultaneous round" in shell.turn_hint() and "first in replies" not in shell.turn_hint()
    assert all(x not in str(shell._inputs) for x in ("q_truth", "b_truth", "secret"))


def test_trial_workspace_ids_and_manifests(monkeypatch):
    monkeypatch.setattr(social_tom_suite, "_docker_image_id", lambda _: "test")
    args = SimpleNamespace(split="smoke", roles=["seeker"], opponents=["WSLS"], arms=["S1","S2","S3","S4"])
    m = rhs.build_manifest(rhs.plan(args))
    for a in args.arms:
        w = m["shell_workspaces"][resolve_method_id(a)]
        assert ("w/trials.py" in w["library_sha256"]) == (a in ("S3", "S4"))
        assert ("policy_tool" in w) == (a in ("S2", "S4"))
        if a == "S4":
            assert "string" in w["policy_tool"]["description"]
        for other in ("craft", "enact"):
            with pytest.raises(ValueError):
                resolve_method_id(a, benchmark=other)


class Backend:
    def run(self, command, files, inputs, library):
        assert all(k not in str(inputs) for k in ("q_truth", "b_truth", "secret"))
        n = json.loads(inputs["context.json"])["round_no"]
        data = json.loads(inputs["trials.json"])
        assert len(data["views"]) == len(data["moves"]) == n - 1
        if n == 1:
            source, expected = install_command({"python":RULE}, with_trials=True)
            assert expected == command
            files["policy.py"] = source
        else:
            assert command == "python policy.py"
        stdout = {1: '"insufficient examples"', 2: '{"action":1}', 3: json.dumps('{"action": 1}')}[n]
        return ShellExecResult(command, stdout, "", 0, False, False, .01), files


@pytest.mark.parametrize("arm,docker", [("S4",False),("S4",True),("S6",False)])
def test_evidence_is_not_a_submission_and_replay_uses_updated_trials(arm, docker):
    if docker and social_tom_suite._docker_image_id("socialexec-ci:py312") is None:
        pytest.skip("Requires the isolated SocialExec guest")
    calls = []
    def chat(model, system, messages, **kwargs):
        calls.append(str(messages))
        install = len(calls) == 1
        data = {"action": int(len(calls) == 2)}
        if arm == "S6":
            data["_next"] = "opponent stays"
        return dict(text="" if install else json.dumps(data),
                    tool_calls=[dict(id="p", name="policy", input={"python":RULE})] if install else [],
                    finish_reason="tool_calls" if install else "stop", usage={"input_tokens":8, "output_tokens":5})
    agent = build_social_tom_agent(method_id=arm, benchmark="rhs", episode_key="test", seat_name="seeker",
                                   call_model=chat, model="scripted")
    if not docker:
        agent.workspace.backend = Backend()
    adapter = RepeatedHideSeekAdapter()
    results = [agent.decide_turn(adapter=adapter, state=state(n), seat_name="seeker", turn_idx=n,
                                 tag_prefix="test") for n in (1,2,3)]
    assert len(calls) == 3
    assert "insufficient examples" in calls[1] and "Evidence from your policy" in calls[2]
    assert [r.action.name for r in results] == ["choose_1","choose_1","choose_0"]
    assert [r.budget["model_calls"] for r in results] == [2,0,1]
    if arm == "S6":
        assert results[0].audit["forecast_out"] == "opponent stays"
        assert [r.audit["forecast_in"] for r in results] == ["", "", ""]
        assert "opponent stays" not in str(calls)
    assert results[2].audit["bash_audit"][0]["policy_advice"]
    assert results[2].audit["bash_audit"][0]["result_delivered"]
    assert not results[2].audit["program_submitted"]
    assert len(policy_advice(json.dumps("a" * 800))) == 640
    assert policy_advice('{"action":1}') is None

