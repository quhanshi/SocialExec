"""Generic initial workspace installation, integrity and isolation. No gateway calls."""
from __future__ import annotations

from dataclasses import replace
import json
from types import SimpleNamespace

import pytest

from socialrsi.adapters.benchmarks.rhs.adapter import RHSEpisodeState, RepeatedHideSeekAdapter
from socialrsi.agents.social_tom import build_social_tom_agent
from socialrsi.analysis.social_tom_summary import _validate_manifest_and_tasks, BatchValidationError
from socialrsi.experiments import ct, rhs, hanabi, social_tom_suite as suite
from socialrsi.workspace.initial import InitialWorkspace, starter
from socialrsi.workspace.shell import ShellWorkspace

STRATEGY = """def advise(c, moves, memory):
    memory['seen'] = memory.get('seen', 0) + 1
    return {'action': 1}, {'synthetic_marker': memory['seen']}
"""


def template(game="rhs", src=STRATEGY):
    return InitialWorkspace.build(game, {**starter(), "strategy.py":src})


def test_format_roundtrip_and_rejections(tmp_path):
    t = template()
    p = tmp_path / "workspace.json"
    p.write_text(json.dumps(t.export()))
    assert t == InitialWorkspace.read(p, "rhs")
    with pytest.raises(ValueError, match="mismatch"):
        InitialWorkspace.read(p, "ct")
    for key in ("memory.json", "auto.py", "../escape", "lib/w.py", "signals.py"):
        with pytest.raises(ValueError):
            InitialWorkspace.build("rhs", {**starter(), key:"" if key=="signals.py" else "bad"})
    changed = t.export()
    changed["files"]["checks.py"] += "# edit"
    p.write_text(json.dumps(changed))
    with pytest.raises(ValueError, match="hash"):
        InitialWorkspace.read(p, "rhs")
    with pytest.raises(ValueError):
        replace(t,sha256="mismatch").checkout("rhs")
    with pytest.raises(ValueError):
        t.checkout("hanabi")


def test_private_files_and_no_overwriting_active_seat():
    t = template()
    a, b = [ShellWorkspace(episode=str(i), seat="seeker", unified_mode=True) for i in range(2)]
    assert not a.ready_for_auto()
    a.install_initial(t, "rhs")
    assert a.ready_for_auto()
    a.files.update({"strategy.py":b"edited", "memory.json":b"{}"})
    b.install_initial(t, "rhs")
    assert b.files["strategy.py"] == STRATEGY.encode() and "memory.json" not in b.files
    assert b.manifest()["initial_workspace_sha256"] == t.sha256
    with pytest.raises(ValueError, match="fresh"):
        a.install_initial(t, "rhs")
    with pytest.raises(ValueError):
        ShellWorkspace(episode="z", seat="seeker").install_initial(t, "rhs")


@pytest.mark.parametrize("module,game", [(ct,"ct"), (rhs,"rhs"), (hanabi,"hanabi")])
def test_only_socialexec_loads_seed_and_binds_hash(module,game,tmp_path,monkeypatch):
    t = template(game)
    p = tmp_path / "workspace.json"
    p.write_text(json.dumps(t.export()))
    monkeypatch.setattr(suite, "_docker_image_id", lambda _: "sha256:abc")
    with pytest.raises(ValueError, match="SocialExec"):
        module.plan(SimpleNamespace(arms=["A"],initial_workspace=p,split="smoke"))
    episodes = module.plan(SimpleNamespace(arms=["SocialExec","A"],initial_workspace=p,split="smoke"))
    assert all(e.initial_workspace==(t if e.arm=="socialexec" else None) for e in episodes)
    p.write_text("changed after plan")
    manifest = module.build_manifest(episodes)
    assert manifest["initial_workspace_sha256"] == t.sha256
    assert "strategy.py" not in str(manifest["tasks"])
    rows = {e.record_key:dict(**e.manifest_entry(),model_calls=0) for e in episodes}
    _validate_manifest_and_tasks(manifest,rows)
    changed = next(e for e in episodes if e.arm=="socialexec")
    rows[changed.record_key]["initial_workspace_sha256"]="x"
    with pytest.raises(BatchValidationError,match="workspace"):
        _validate_manifest_and_tasks(manifest,rows)
    with pytest.raises(ValueError,match="Mixed"):
        module.build_manifest(episodes+[replace(changed,initial_workspace=None)])


def agent(t,chat,image="socialexec-ci:py312",**kw):
    return build_social_tom_agent(method_id="SocialExec", benchmark="rhs", episode_key="demo",
                                  seat_name="seeker",call_model=chat, model="scripted",docker_image=image,
                                  initial_workspace=t, **kw)


def test_seed_cannot_enable_another_treatment():
    with pytest.raises(ValueError,match="initial workspace"):
        agent(template(),None,control_revision=16)


@pytest.fixture
def image():
    value = suite._docker_image_id("socialexec-ci:py312")
    if not value:
        pytest.skip("Needs isolated SocialExec guest")
    return value


def decide(a, turn):
    adapter = RepeatedHideSeekAdapter()
    state = RHSEpisodeState(None, 123, "seeker", "private_opponent_id", None, round_no=turn)
    return a.decide_turn(adapter=adapter, state=state, seat_name="seeker", turn_idx=turn, tag_prefix="test")


def test_live_path_advice_is_optional_writable_and_resets(image):
    seen = []
    def chat(model, system, messages, **kwargs):
        seen.append((system,messages))
        return {"text":'{"action":0}'}
    t = template()
    a = agent(t, chat, image)
    out = decide(a,1)
    assert len(seen)==1 and "private_opponent_id" not in str(seen)
    assert "synthetic_marker" in str(seen[0][1]) and "paused" not in str(seen[0][1])
    assert not out.used_fallback and not out.repair_attempted and out.action.payload == {"action":0}
    assert out.audit["initial_workspace_sha256"] == t.sha256
    row, = out.audit["bash_audit"]
    assert row["scheduled_check"] and json.loads(row["stdout"])["move"] == {"action":1}
    ws = a.workspace
    assert json.loads(ws.files["memory.json"])["after"]=={"seen":1}
    ws.dispatch("bash", {"command":"python auto.py"})
    assert json.loads(ws.files["memory.json"])["after"]=={"seen":1}
    ws.dispatch("bash", {"command": "sed -i 's/synthetic_marker/edited_marker/g' strategy.py"})
    assert b"edited_marker" in ws.files["strategy.py"]
    decide(a,2)
    assert "edited_marker" in str(seen[-1][1])
    assert json.loads(ws.files["memory.json"])["after"]=={"seen":2}
    b = agent(t,chat,image)
    assert not b.workspace.audit and "memory.json" not in b.workspace.files
    assert b.workspace.files["strategy.py"]==STRATEGY.encode()


def test_bad_check_pauses_without_overriding_player(image):
    a = agent(template(src="raise ValueError('bad program')"), lambda *_a,**_kw:{"text":'{"action":0}'}, image)
    out = decide(a,1)
    assert out.audit["bash_audit"][0]["exit_code"] != 0
    assert not a.workspace.ready_for_auto()
    assert out.action.payload == {"action":0} and not out.used_fallback
    assert not decide(a,2).audit["bash_audit"]
