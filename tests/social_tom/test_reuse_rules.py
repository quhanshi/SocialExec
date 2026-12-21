"""V4.4 remains optional and never resolves an ambiguous rule or acts for the model."""
import pytest

from socialrsi.agents.social_tom.workspace_c import workspace_options
from socialrsi.experiments import social_tom_suite as suite
from socialrsi.workspace import lean, parallel, unified
from socialrsi.workspace.shell import ShellWorkspace
from socialrsi.workspace.shell_backend import ShellBackend
from tests.social_tom.test_parallel_rules import player


@pytest.mark.parametrize("cmd,kind", [
    ("python -m w promote", "promote"),
    ("cd /work && python -m w promote && cat auto.py | head -20", "promote"),
    ("cd /work 2>/dev/null; python -m w promote; python auto.py", "promote"),
    ("python3 -m w trial 2>/dev/null", "trial"),
    ("echo python -m w promote", None), ("python -m w promote2", None),
    ("python -m w trial bad", None), ("cd /tmp; python -m w promote", None),
    ("python -m w <<'PY'\n# python -m w promote\nPY", None),
])
def test_explicit_commands_only(cmd,kind):
    assert lean.trial_command(cmd)==kind


def test_resume_instruction_changes_only_with_an_enabled_check():
    turn,agent,_=player(["one",None,None,"stop",None],method="SocialExecV4.4")
    prompt=lambda: lean.reuse_instruction("rhs",agent.workspace)
    initial=prompt()
    assert "f(my,opp)" in initial and "w.n" in initial
    turn(1)
    assert "override" in prompt() and "Bash" in prompt() and "w.test" in prompt()
    reuse=turn(2)
    assert reuse.budget["model_calls"]==1 and reuse.budget["tool_calls"]==1
    assert reuse.audit["forecast"]["value"]==1 and not reuse.audit.get("program_submitted")
    turn(3)
    assert prompt()==initial


def test_v43_guest_remains_unchanged():
    ws=ShellWorkspace(episode="guest",seat="s",**workspace_options("socialexec_v43"))
    assert not ws.reuse_first and b'_test_checked' not in ws._lib["w/__init__.py"]


def test_docker_sole_rule_explicit_choice_and_atomic_promotion():
    if not suite._docker_image_id("socialexec-ci:py312"):
        pytest.skip("Docker unavailable")
    ws=ShellWorkspace(episode="sole",seat="s",backend=ShellBackend(),**workspace_options("socialexec_v44"))
    ws.forecast_benchmark="rhs"
    ws.begin_turn(context={"round":1,"seat":"s"},history=[],events=[],public_moves=[],
                  parameters={"round_history":[]})
    def submit(line):
        source=("python -m w <<'PY'\nimport w\nassert w.n == 1 and not w.moves\n"
                "def a(my,opp): return 1\ndef b(my,opp): return 0\n"+line+"\nPY")
        return ws.dispatch("bash",{"command":source})
    submit("w.test({'a':a})")
    assert ws.audit[-1]["forecast"]["primary"]=="a"
    submit("w.test({'b':b})")
    assert ws.audit[-1]["trial_forecast"]["primary"]=="b"
    saved=dict(ws.files)
    submit("w.test({'b':b,'a':a})")
    assert "use='NAME'" in ws.audit[-1]["stderr"]
    assert ws.files==saved and parallel.ready(ws.files,ws.audit)
    assert "ready" in lean.reminder(ws.files,ws.audit,retain_trial=True)
    error=ws.dispatch("bash",{"command":"cd /work; python -m w promote; python auto.py"})
    assert "promote alone" in error and ws.files==saved and parallel.ready(ws.files,ws.audit)
    ws.dispatch("bash",{"command":"cd /work && python -m w promote && cat auto.py | head -20"})
    assert ws.files["auto.py"]==saved["trial.py"] and "trial.py" not in ws.files
    assert ws.audit[-1]["trial_event"]=="promote" and unified.check_ready(ws.files,ws.audit)
