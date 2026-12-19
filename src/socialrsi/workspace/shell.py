"""One Bash interface per episode/seat. No model or provider configuration."""
from __future__ import annotations

from collections import deque
import json
from pathlib import Path
from typing import Any

from .errors import SandboxInfrastructureError, WorkspaceValidationError
from .paths import check_files, digest, truncate_text
from .shell_backend import MAX_COMMAND_BYTES, ShellBackend, ShellFiles, guest_path

PROTOCOL = "socialexec_shell_v6"
MAX_CALLS = 8
GUEST = Path(__file__).with_name("shell_lib")
_COMMON = (
    "Offline Bash + Python in /work. Files in /work and /tmp persist for this seat and episode. Read-only inputs: task.md, "
    "transcript.txt, events.jsonl, context.json. Logs: _runs/history.txt, _runs/last.{sh,out,err}. "
)
BASH_TOOL = {
    "name": "bash",
    "description": (
        _COMMON + "python -c 'from w import messages,context; print(messages[-1:])' See lib/README.md."
    ),
    "input_schema": {"type": "object", "properties": {"command": {"type": "string"}},
                     "required": ["command"], "additionalProperties": False},
}
PLAIN_BASH_TOOL = {**BASH_TOOL, "description": _COMMON + (
    """python -c 'import json; rows=list(map(json.loads,open("events.jsonl"))); print(rows[-1:])'"""
)}
GAME_BASH_TOOL = {**BASH_TOOL, "description": (
    "Optional offline Bash in /work. Files in /work and /tmp persist for this seat and game. "
    "Python: from w.game import c, moves, new_moves. Print compact results (1600 chars)."
)}


def guest_files() -> dict[str, bytes]:
    """Only ship the public library, never project code, run logs or credentials."""
    files = {name: GUEST / name for name in (
        "w/__init__.py", "w/_evidence.py", "README.md", "guide.md", "examples/receipts.py", "examples/what_if.py",
    )}
    for name in ("components.py", "coverage.py"):
        files[f"w/{name}"] = GUEST.parent / name
    return {name: path.read_bytes().replace(b"\r\n", b"\n") for name, path in files.items()}


def _json(data: Any) -> bytes:
    return json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode()


def public_text(events):
    """Use the exact representation shown in the pilot prompt."""
    return "\n".join(
        f"{e['id']} {e['speaker']}  {e['text']}" if e["kind"] == "message"
        else f"{e['id']} {e['receipt']} {json.dumps(e['args'])}"
        for e in events
    )


def input_files(context, history, events, *, task="", parameters=None) -> dict[str, bytes]:
    """Serialize the output of shell_views, never a raw transcript."""
    if not isinstance(context, dict) or not {"seat", "round"} <= context.keys() or context.keys() - {
        "seat", "round", "people", "rooms", "objects", "containers",
        "goals", "calls_used", "max_native_calls",
    }:
        raise ValueError("Expected projected seat context")
    if any(not isinstance(m, dict) or set(m) != {"role", "content"} or m["role"] not in {"user", "assistant"}
           or not isinstance(m["content"], str) for m in history):
        raise ValueError("Expected visible text history")
    keys = {"message": {"id", "kind", "speaker", "text"},
            "action": {"id", "kind", "action", "args", "ok", "receipt"}}
    for i, event in enumerate(events, 1):
        if not isinstance(event, dict) or set(event) != keys.get(event.get("kind")) or event["id"] != i:
            raise ValueError("Expected projected visible events with consecutive IDs")
    if parameters:
        context = {**parameters, **context}
    return {"task.md": task.encode(), "transcript.txt": public_text(events).encode(),
            "context.json": _json(context), "history.json": _json(history),
            "events.jsonl": b"".join(_json(row) + b"\n" for row in events)}


class ShellWorkspace:
    """Keep bounded file snapshots. Only the Docker backend interprets commands."""

    def __init__(self, *, episode: str, seat: str, backend=None, max_calls: int = MAX_CALLS,
                 with_library: bool = True, game_mode: str | None = None):
        if not episode or not seat or max_calls < 1:
            raise ValueError("Provide episode, seat and positive per-turn call limit")
        self.episode, self.seat, self.max_calls = episode, seat, max_calls
        self.backend = ShellBackend() if backend is None else backend
        self.files = ShellFiles()
        self._runs = deque(maxlen=3)
        self._previous = None
        self._hint = ""
        self._lib = guest_files() if with_library else {}
        self.tool = BASH_TOOL if with_library else PLAIN_BASH_TOOL
        self.game_mode = game_mode
        if game_mode:
            if not with_library or game_mode not in {"continuity", "decision"}:
                raise ValueError("Game modes require w and either continuity or decision")
            self.tool = GAME_BASH_TOOL
            self._lib["w/game.py"] = (GUEST / "w/game.py").read_bytes()
            self._lib["README.md"] = (GUEST / "game.md").read_bytes()
            if game_mode == "decision":
                self._lib["w/decision.py"] = (GUEST / "w/decision.py").read_bytes()
                self._lib["README.md"] += (
                    b"\nfrom w.decision import evaluate, regret\n"
                    b"# Native dict/list actions work. Supply your own scenarios and score.\n"
                    b"rows = evaluate(actions, {'low': 1, 'high': 3}, lambda a, x: a['gain'] - x*a['cost'])\n"
                    b"print(regret(rows))  # (action, worst gap to best), higher scores are better\n"
                )
        self._inputs: dict[str, bytes] = {}
        self.round = -1
        self.calls = 0
        self.audit: list[dict] = []

    def manifest(self):
        return {"protocol": PROTOCOL if not self.game_mode else "socialexec_game_v1_" + self.game_mode,
                "max_calls": self.max_calls, "tool": self.tool,
                "library_sha256": {path: digest(blob) for path, blob in self._lib.items()}}

    def begin_turn(self, *, context, history, events, task="", parameters=None):
        if context["seat"] != self.seat or context["round"] <= self.round:
            raise ValueError("Fresh turn from the same seat required")
        self._inputs = input_files(context, history, events, task=task, parameters=parameters)
        self._previous = next((a for a in reversed(self.audit)
                               if a["round"] == self.round and a["exit_code"] == 0
                               and not a["warning"] and "_runs/" not in a["command"]), None)
        if self.game_mode:
            self._hint = self._game_hint(parameters)
            self.round, self.calls = context["round"], 0
            return
        parts = [f"events.jsonl 全量 {len(events)} 条"]
        if events and events[0]["kind"] == "message":
            first = events[0]
            parts.append("首行 " + _json({**first, "text": first["text"][:52]}).decode())
            fields = first["text"].split()
            if len(first["text"]) <= 48 and 2 <= len(fields) <= 6:
                parts.append('row["text"].split() = ' + _json(fields).decode())
            other = next((e for e in events if e["kind"] == "message"
                          and len(e["text"].split()) != len(fields) and len(e["text"]) <= 48), None)
            if other:
                parts.append("另例 " + _json(other).decode())
        if parameters:
            names = [
                f"{k}[0]={_json(v[0]).decode()}" if isinstance(v, list) and v else k
                for k, v in parameters.items()
            ]
            parts.append("context.json 含 " + ", ".join(names))
        if self.files:
            names = sorted(map(guest_path, self.files), key=lambda n: (not n.endswith((".py", ".sh")), n))
            parts.append("保留文件 " + json.dumps(names[:8], ensure_ascii=False)[:240])
        if self._previous:
            parts.append("上轮命令可查 _runs/previous.sh")
        self._hint = "。".join(parts)
        self.round, self.calls = context["round"], 0

    def _game_hint(self, parameters):
        moves = parameters["moves"]
        start = parameters["new_from"]
        parts = [f"{len(moves)} public moves, {len(moves) - start} new since prior decision."]
        if self.round < 0:
            parts.append("c keys: " + ", ".join(k for k in parameters if k not in {"moves", "new_from"}))
        if moves and start == 0:
            parts.append("Latest public row: " + _json(moves[-1]).decode())
        if self.files:
            paths = sorted(map(guest_path, self.files), key=lambda p: (not p.endswith((".py", ".sh")), p))
            parts.append("Saved: " + json.dumps(paths[:6], ensure_ascii=False)[:180])
        return " ".join(parts)

    def turn_hint(self):
        return self._hint

    def dispatch(self, name: str, args: dict) -> str:
        """Compatible with run_private_chat_turn. Return short text to the seat."""
        if not self._inputs:
            raise RuntimeError("Call begin_turn with the current visible view first")
        if self.calls >= self.max_calls:
            return "Bash limit reached. Return your action."
        self.calls += 1
        if (name != "bash" or not isinstance(args, dict) or set(args) != {"command"}
                or not isinstance(args["command"], str) or not args["command"].strip()
                or "\0" in args["command"] or len(args["command"].encode()) > MAX_COMMAND_BYTES):
            return "Expected bash(command) with one nonempty command up to 32 KiB."
        command = args["command"]
        snapshot = ShellFiles(self.files)
        if self._previous:
            snapshot["_runs/previous.sh"] = self._previous["command"].encode()
        if self.audit:
            history = "".join(f"# round {a['round']} call {a['call']} exit={a['exit_code']}\n{a['command']}\n\n"
                              for a in self.audit)
            snapshot["_runs/history.txt"] = history.encode()[-1024 * 1024:]
        for tag, run in zip(("last", "prev", "older"), reversed(self._runs)):
            for ext, text in run.items():
                snapshot[f"_runs/{tag}.{ext}"] = text.encode()
        try:
            result, updated = self.backend.run(command, snapshot, dict(self._inputs), dict(self._lib))
        except WorkspaceValidationError as exc:
            return f"Workspace rejected, no changes saved: {exc}"
        if result.sandbox_error:
            raise SandboxInfrastructureError(result.error_message or "Bash sandbox failed")
        run = {"sh": command, "out": result.stdout, "err": result.stderr}
        self._runs.append(run)
        before = self.files
        warning = ""
        if result.timed_out:
            warning = "Timeout. Changes discarded."
        elif result.snapshot_error:
            warning = f"Private snapshot rejected, changes discarded: {result.snapshot_error[:320]}"
        else:
            changes = ShellFiles(updated)
            for name in list(changes):
                if name.startswith("_runs/"):
                    del changes[name]
            changes.directories.discard("_runs")
            try:
                # Reserve capacity for the next turn's diagnostic files.
                check_files(changes, max_files=480, max_bytes=12 * 1024 * 1024)
            except ValueError as exc:
                warning = f"Private snapshot rejected, changes discarded: {exc}"
            else:
                self.files = changes
        self.audit.append({
            "episode": self.episode, "seat": self.seat, "round": self.round, "call": self.calls,
            "input_sha256": {k: digest(v) for k, v in self._inputs.items()},
            "command": command, "stdout": result.stdout, "stderr": result.stderr,
            "exit_code": result.exit_code, "elapsed_s": result.elapsed_s,
            "truncated": result.truncated, "timed_out": result.timed_out, "warning": warning,
            "changed": {guest_path(p): digest(v) for p, v in self.files.items() if before.get(p) != v},
            "deleted": sorted(map(guest_path, before.keys() - self.files.keys())),
        })
        out, clipped = truncate_text(result.stdout, 1600)
        err, err_clipped = truncate_text(result.stderr, 960)
        note = (f"Preview. Omitted {max(0,len(result.stdout)-1600)} stdout and "
                f"{max(0,len(result.stderr)-960)} stderr chars. See _runs/last.out and _runs/last.err."
                if clipped or err_clipped else "")
        if result.truncated:
            note = "Output cap reached. Logs retain head and tail. Redirect large results to a file."
        return "\n".join(x for x in (
            f"exit={result.exit_code}", warning, out.strip(), err.strip(), note,
        ) if x)


def smoke():
    """Run only fixed synthetic data in a real container. No API requests."""
    from .shell_views import chat_view

    ws = ShellWorkspace(episode="smoke", seat="Alex")
    messages = [{"seat": "Lee", "text": "Draft ready"}]
    ws.begin_turn(**chat_view(messages, round_no=1, seat=ws.seat))
    for command in (
        "cat > check.py <<'PY'\nfrom w import *\nprint(messages[-1]['body'])\nPY\npython check.py",
        "grep KeyError _runs/last.err && sed -i 's/body/text/' check.py && python check.py",
    ):
        print(ws.dispatch("bash", {"command": command}))
    messages.append({"seat": "Lee", "text": "Revised"})
    ws.begin_turn(**chat_view(messages, round_no=2, seat=ws.seat))
    print(ws.dispatch("bash", {"command": "python check.py"}))
    if ([r["exit_code"] for r in ws.audit] != [1, 0, 0]
            or "Draft ready" not in ws.audit[1]["stdout"] or ws.audit[2]["stdout"].strip() != "Revised"):
        raise RuntimeError("Expected failure, repair and updated replay")
    print("Bash smoke passed.")


if __name__ == "__main__":
    smoke()
