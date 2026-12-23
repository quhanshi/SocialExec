"""Episode-local policy access for standard SocialExec. No change to shared agent sources."""
from __future__ import annotations

from dataclasses import replace
import json

from socialrsi.workspace.initial import FILES
from socialrsi.workspace.shell_backend import ShellFiles
from socialrsi.workspace.unified import RUN_CHECK

from .design import ARMS, MODEL, MAX_TOKENS, canonical

MUTABLE = ("strategy.py", "signals.py")
PROMPT = (
    "The preloaded policy runs before your decision and gives fallible advice. You choose the final action. "
    "Check advice against your visible evidence and the likely response. You may disagree. "
    "For a recurring error, distinguish an isolated outcome from a rule that should change. "
    "Private scratch files and notes last only this game. The automatic policy uses the original file set "
    "and memory.json only. auto.py, checks.py and GUIDE.md stay fixed. "
)
ACCESS = {
    "read": "strategy.py and signals.py are read-only. You may inspect them and test alternatives in scratch.",
    "edit": "You may edit strategy.py and signals.py for this game. Test any change with python auto.py.",
}


def policy_hash(files):
    return canonical({k: files[k].decode("utf-8") for k in MUTABLE})


class PolicyBackend:
    """Protect the committed policy snapshot; run every Bash command in the original isolated guest."""

    def __init__(self, backend, initial, arm):
        assert arm in ARMS
        self.backend = backend
        self.initial = dict(initial)
        self.locked = tuple(k for k in FILES if arm == "read" or k not in MUTABLE)
        self.blocked = 0

    def run(self, command, files, inputs, library):
        assert all(files.get(k) == self.initial[k] for k in self.locked)
        check = command.strip() in (RUN_CHECK, "python3 auto.py")
        # Do not let a scratch module shadow an import during the next scheduled decision.
        snapshot = (ShellFiles((k, files[k]) for k in (*FILES, "memory.json") if k in files)
                    if check else ShellFiles(files))
        locked = FILES if check else self.locked
        script = "chmod 0444 " + " ".join(locked) + " || exit 1\n" + command
        result, after = self.backend.run(script, snapshot, inputs, library)
        if result.sandbox_error or result.timed_out or result.snapshot_error:
            return result, files
        # chmod catches accidental writes. This byte-level check also covers replacing a file.
        conflict = any(after.get(k) != snapshot[k] for k in locked)
        for name in MUTABLE:
            data = after.get(name, b"")
            if not data.strip() or len(data) > 96 * 1024 or b"\x00" in data:
                conflict = True
            try:
                data.decode("utf-8")
            except UnicodeDecodeError:
                conflict = True
        if conflict:
            self.blocked += 1
            return replace(result, stdout="", stderr="Protected or invalid policy file. No changes saved.",
                           exit_code=1, snapshot_error="Invalid policy transaction"), files
        if check:
            # Only the program's episode memory may survive a scheduled evaluation.
            merged = ShellFiles(files)
            if "memory.json" in after:
                merged["memory.json"] = after["memory.json"]
            else:
                merged.pop("memory.json", None)
            after = merged
        return result, after


def install(agent, case, arm):
    ws = agent.workspace
    assert ws.initial_workspace_sha256 == case.template.sha256 and set(ws.files) == set(FILES)
    ws.backend = PolicyBackend(ws.backend, ws.files, arm)
    ws.tool = {**ws.tool, "description": (
        "Private offline Bash in /work. Scratch and notes persist for this game only. "
        "Inspect GUIDE.md and the policy as needed. Print concise results. python auto.py tests current policy."
    )}
    return ws


def prepare_request(case, arm, model, system, messages, kwargs):
    """Remove the default unrestricted-edit hint and state the actual policy permissions each turn."""
    assert model == MODEL and kwargs.get("reasoning_effort") == "low"
    assert kwargs.get("max_tokens") == MAX_TOKENS and not kwargs.keys() - {
        "tools", "reasoning_effort", "max_tokens", "_role", "tag"}
    generic = ("\nA task workspace is preloaded. auto.py uses strategy.py and signals.py to give fallible advice. "
               "You can inspect GUIDE.md, edit files for this game, or ignore its advice. You choose the final action.")
    system = system.replace(generic, "") + "\n" + PROMPT + ACCESS[arm]
    assert "edit files for this game" not in system
    tools = kwargs.get("tools")
    assert not tools or [tool["name"] for tool in tools] == ["bash"]
    spec = [model, "low", MAX_TOKENS, system, messages, tools]
    body = json.dumps(spec, ensure_ascii=False, allow_nan=False).lower()
    forbidden = ("env_seed", "deck_seed", "q_truth", "b_truth", "offline_truth", "pair_key",
                 "other_roles", "r18script", "r18_script", case.task.item_id.lower(), case.pair.lower())
    if any(word in body for word in forbidden) or len(body.encode()) > 98304:
        raise ValueError("Input outside the registered scope")
    return system, canonical(spec)
