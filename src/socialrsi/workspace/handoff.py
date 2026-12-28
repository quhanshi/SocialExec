"""Opt-in mount for the existing S4 seat. Policy decisions stay in /work."""
from pathlib import Path

from socialrsi.agents.social_tom.methods import METHOD_TRIAL_POLICY
from socialrsi.agents.social_tom.policy import install_command

SCRIPTS = Path(__file__).with_name("shell_lib") / "handoff"


def guest_files(template, *, directory=SCRIPTS):
    """Load the existing frozen strategy and the prebuilt guest scripts as bytes."""
    files = template.checkout("rhs")
    for name in ("monitor.py", "seat_rhs.py"):
        files[name] = (directory / name).read_bytes().replace(b"\r\n", b"\n")
    return files


def preload(agent, template, mode="miss", *, directory=SCRIPTS):
    """Arm one fresh S4 seat without modifying any default baseline or selection logic."""
    ws = agent.workspace
    if agent.method_id != METHOD_TRIAL_POLICY or not agent.with_trials:
        raise ValueError("Requires an S4 seat")
    if ws.files or ws.audit or agent._policy_source is not None or agent._step:
        raise ValueError("Use a fresh seat")
    if type(mode) is not str:
        raise ValueError("Expected a mode name")
    files = guest_files(template, directory=directory)
    code = f"from seat_rhs import play\nreturn play(c, moves, {mode!r})"
    files["policy.py"], _ = install_command({"python": code}, with_trials=True)
    ws.files = files
    agent._policy_source = files["policy.py"]
