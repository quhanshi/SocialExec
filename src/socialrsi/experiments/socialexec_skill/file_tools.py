"""Opt-in file editing for H. Keep the frozen H prompt, guest and manifest untouched."""
import json

from socialrsi.workspace.policy_file import FileError, PolicyFile, decode
from socialrsi.experiments.socialexec_loop import gateway, prompt
from socialrsi.experiments.socialexec_loop.plan import dump, require
from . import protocol
from .history import runtime

GUIDE = """The editable file rules.py contains only your def decide(x) override. Read is automatic:
use draft_code if present, otherwise active_rule ("base" means an empty file). The base is read-only.
Instead of sending the full test code, use {"tool":"Edit","edits":[{"old_string":"exact text","new_string":"replacement"}]}.
Each match must be unique in order. Use {"tool":"Write","content":"def decide(x): ..."} to create or rewrite.
Run tests again with {"tool":"Run"}. Revert tests the prior code. Use the normal final edit="back" or "reset" to restore a policy.
These operations only request a test, consuming one reply. Never mix a tool with a move. Authorize separately with the latest ticket.
At replies_left=1 send only a final decision."""


def current(view):
    active = view["active_rule"]
    previous = view["previous_rule"]
    body = view.get("draft_code", active)
    file = PolicyFile("" if body == "base" else body, limit=2400)
    file.previous = active if "draft_code" in view else previous
    if file.previous == "base":
        file.previous = ""
    return file


def _test_request(file, command):
    """Expand a file request into a noncommitting H test, never an installation."""
    # Run here only prepares a request. The checked guest runs the source once.
    result = file.apply(command, run=lambda body: None)
    if result["tool"] == "Read":
        return {"file_feedback": dump(result)}
    if not file.source:
        raise FileError("the base is read-only. Use Write to create an override or reset to restore base")
    reply = dict(edit="test", code=file.source)
    if protocol.BAD.search(dump(reply)):
        raise FileError("invalid policy text")
    return reply


class Workspace(runtime.Workspace):
    def send(self, op, data):
        # H's retry channel consumes one reply without invalidating a pending guest ticket.
        if op == "answer" and set(data) == {"file_feedback"}:
            return {"rejected": data["file_feedback"]}
        return super().send(op, data)


def with_files(ask):
    """Use with Workspace so reads and edit errors stay local and count against the same limit."""
    def request(scenario, turn, trial, messages, eligible):
        view = json.loads(messages[1]["content"])
        file = current(view)
        view["file_version"] = file.version
        prompt.public_only(view)
        expanded = [dict(role="system", content=messages[0]["content"] + "\n\n" + GUIDE),
                    dict(role="user", content=dump(view))]
        try:
            gateway.wire(expanded, trial)
        except RuntimeError:
            # The original H prompt has already passed its wire checks. Never drop evidence
            # or increase the input limit to fit optional instructions on a long turn.
            gateway.wire(messages, trial)
        else:
            messages[:] = expanded
        raw = ask(scenario, turn, trial, messages, eligible)
        try:
            cmd = decode(raw)
            encoded = dump(cmd)
            if len(encoded.encode()) > 8000 or protocol.BAD.search(encoded) or "file_feedback" in cmd:
                raise FileError("invalid reply or output size")
            if not {"tool", "edits", "file"}.intersection(cmd):
                return raw
            if trial == 2:
                raise FileError("no reply remaining for authorization")
            return dump(_test_request(file, cmd))
        except (ValueError, RecursionError) as exc:
            issue = str(exc) if isinstance(exc, FileError) else "invalid JSON or output size"
            return dump({"file_feedback": issue})
    return request


def episode(job, ask, **options):
    """Separate entry point. Original H uses its original workspace and wire protocol."""
    require("workspace_factory" not in options, "file tools provide their own workspace")
    return runtime.episode(job, with_files(ask), workspace_factory=Workspace, **options)
