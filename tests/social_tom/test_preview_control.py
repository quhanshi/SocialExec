"""Single-call previews and opt-in four-arm control behavior."""
from copy import deepcopy

import pytest

from socialrsi.agents.social_tom.methods import METHOD_SOCIALEXEC as S, METHOD_SOCIALEXEC_DOMAIN as SD
from socialrsi.agents.social_tom.workspace_c import workspace_options
from socialrsi.workspace import ct_offers, unified
from socialrsi.workspace.shell import ShellWorkspace
from socialrsi.workspace.shell_backend import ShellExecResult


class Echo:
    def __init__(self):
        self.commands = []

    def run(self, command, files, inputs, library):
        self.commands.append(command)
        out = "a" * 1150 + "middle" + "b" * 1150
        return ShellExecResult(command, out, "", 0, False, False, 0.01), files


def workspace(enabled=True):
    options = workspace_options(S, benchmark="ct", control_revision=12) if enabled else workspace_options(S)
    ws = ShellWorkspace(episode="demo", seat="P1", backend=Echo(), max_calls=12, **options)
    ws.begin_turn(context={"round": 1, "seat": "P1"}, history=[], events=[], public_moves=[])
    return ws


def test_bounded_and_ephemeral():
    ws = workspace()
    schema = ws.tool["input_schema"]
    assert schema["required"] == ["command"]
    assert schema["properties"]["preview_chars"]["maximum"] == 4096
    args = {"command": "cat trials.json"}
    low = ws.dispatch("bash", args)
    assert "middle" not in low and "omitted" in low and len(low) <= 900
    assert unified.repeated_read(args, ws.audit, default_preview=900) == 1
    higher = dict(args, preview_chars=3000)
    assert unified.repeated_read(higher, ws.audit, default_preview=900) is None
    assert "middle" in ws.dispatch("bash", higher)
    assert unified.repeated_read(higher, ws.audit, default_preview=900) == 2
    assert unified.repeated_read(dict(args, preview_chars=0), ws.audit, default_preview=900) is None
    assert ws.audit[-1]["preview_chars"] == 3000 and not ws.audit[-1]["preview_clipped"]
    assert ws.dispatch("bash", args) == low
    assert ws.audit[-1]["preview_chars"] is None and ws.audit[-1]["preview_limit"] == 900
    assert len(ws.dispatch("bash", dict(args, preview_chars=256), final_tool=True)) <= 256
    assert "middle" in ws.dispatch("bash", dict(args, preview_chars=4096), final_tool=True)
    assert ws.backend.commands == ["cat trials.json"] * 5
    assert "Expected bash" in ws.dispatch("bash", higher, scheduled=True)
    assert "middle" not in ws.dispatch("bash", args, scheduled=True)
    assert ws.audit[-1]["scheduled_check"] and "preview_chars" not in ws.audit[-1]
    assert "middle" not in ws.dispatch("bash", args, final_tool=True)
    assert ws.audit[-1]["preview_limit"] == 2000
    assert len(ws.audit[-1]["stdout"]) == 2306


@pytest.mark.parametrize("invalid", (None, True, 255, 4097, -2, 900.0, "900", [], {}))
def test_never_executes_invalid_length(invalid):
    ws = workspace()
    result = ws.dispatch("bash", dict(command="echo x", preview_chars=invalid))
    assert "integer" in result and not ws.backend.commands and not ws.audit and ws.calls == 1
    reason = ("preview_type" if type(invalid) is not int else
              "preview_above_max" if invalid>4096 else "preview_below_min")
    assert ws.rejections==[dict(call=1,reason=reason,comparison_command=False)]
    old = workspace(False)
    assert "preview_chars" not in old.tool["input_schema"]["properties"]
    assert "Expected bash" in old.dispatch("bash", dict(command="echo x", preview_chars=3000))
    assert not old.backend.commands and not old.rejections


def test_missing_command_and_rejected_workspace_do_not_store_guest_text():
    from socialrsi.workspace.errors import WorkspaceValidationError

    class Invalid:
        def run(self, *args):
            raise WorkspaceValidationError("invalid snapshot")

    ws = workspace()
    ws.backend = Invalid()
    assert "Expected bash" in ws.dispatch("bash", {"extra":"private"})
    assert "Workspace rejected" in ws.dispatch("bash", {"command":"python compare.py"})
    assert not ws.audit and ws.rejections==[
        dict(call=1,reason="invalid_arguments",comparison_command=None),
        dict(call=2,reason="workspace_validation",comparison_command=True)]


@pytest.mark.parametrize("limit", (256, 257, 360, 900, 1600, 2304, 4096))
def test_combined_stdout_and_stderr_never_overflow(limit):
    for notice in ("", "diagnostic " * 21, "x" * 500):
        entry = dict(exit_code=1, warning="", stdout="stdout" * 1024, stderr="stderr" * 1024,
                     timed_out=False, truncated=False, preview_chars=limit)
        msg = unified.receipt(entry, notice, compact=True)
        assert len(msg) <= limit and entry["preview_clipped"] and entry["preview_limit"] == limit
        if limit >= 2304 and not notice:
            assert len(msg) > 1600 and "last.out" in msg and "last.err" in msg
        old = deepcopy(entry)
        old.pop("preview_chars")
        for special in ("forecast", "trial_forecast", "scheduled_check"):
            assert unified.receipt(dict(entry, **{special: True}), notice) == unified.receipt(
                dict(old, **{special: True}), notice)


def test_shared_controls_keep_legacy_ids_and_generic_bash_separate():
    def view(arm, game):
        options = workspace_options(arm, benchmark=game, control_revision=12)
        return ShellWorkspace(episode="unit", seat="P1", **options).manifest()
    assert view(S, "rhs") == view(SD, "rhs") == view(S, "ct")
    assert "ct_offers" not in view(S, "ct") and view(SD, "ct")["ct_offers"]
    assert view(S, "ct")["tool"] == view(SD, "ct")["tool"]
    assert workspace_options(S) == workspace_options(SD) == {"unified_mode": True}
    with pytest.raises(ValueError):
        workspace_options(S, benchmark="ct", control_revision=99)
    data = {"proposals": [1, 2, 3]}
    assert ct_offers.domain_query({}, data, {"offers_from": 1})["proposals"] == [2, 3]
    for args in ({"offers_from": True}, {"offers_from": 0, "offset": 1}, {"offers_from": -1}):
        with pytest.raises(ValueError):
            ct_offers.domain_query({}, data, args)
