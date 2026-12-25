"""Game-local guests. The host stores bytes and never evaluates submitted code."""

from __future__ import annotations

from base64 import b64decode, b64encode
from dataclasses import asdict, replace
import json

from socialrsi.workspace.initial import FILES
from socialrsi.workspace.paths import digest as bytes_hash
from socialrsi.workspace.shell import ShellWorkspace
from socialrsi.workspace.shell_backend import ShellBackend, ShellExecResult, ShellFiles
from socialrsi.workspace.unified import RUN_CHECK

from .common import MAX_TOOLS, digest, require

MUTABLE = ("strategy.py", "signals.py")


def pack(files):
    return dict(
        blobs={k: b64encode(v).decode("ascii") for k, v in files.items()},
        directories=sorted(files.directories),
        executables=sorted(files.executables),
    )


def unpack(data):
    files = ShellFiles({k: b64decode(v, validate=True) for k, v in data["blobs"].items()})
    files.directories.update(data["directories"])
    files.executables.update(data["executables"])
    return files


def version(files):
    return digest({k: bytes_hash(files[k]) for k in MUTABLE if k in files})


def advice(stdout):
    try:
        report = json.loads(stdout)
        if isinstance(report, dict) and isinstance(report.get("move"), dict):
            return report
    except (ValueError, TypeError):
        pass
    return None


class PolicySandbox:
    """ReadOnly protects policy bytes even if a command replaces a file or uses scratch imports."""

    def __init__(self, backend, initial, arm, cache):
        self.backend, self.initial, self.arm, self.cache = backend, dict(initial), arm, cache
        self.locked = tuple(k for k in initial if k not in MUTABLE or arm in ("Program", "ReadOnly"))
        self.turn = self.index = 0
        self.prior = None
        self.revisions = []
        self.runs = []

    def _execute(self, command, files, inputs, library, automatic):
        snapshot = (
            ShellFiles((k, files[k]) for k in (*FILES, "memory.json") if k in files)
            if automatic and self.initial
            else ShellFiles(files)
        )
        locked = tuple(FILES) if automatic and self.initial else self.locked
        script = ("chmod 0444 " + " ".join(locked) + " || exit 1\n" if locked else "") + command
        result, after = self.backend.run(script, snapshot, inputs, library)
        require(not result.sandbox_error, "guest infrastructure failure")
        if result.timed_out or result.snapshot_error:
            return result, files
        conflict = any(after.get(k) != snapshot[k] for k in locked)
        if self.initial:
            for k in MUTABLE:
                blob = after.get(k, b"")
                try:
                    blob.decode("utf-8")
                except UnicodeDecodeError:
                    conflict = True
                if not blob.strip() or b"\0" in blob or len(blob) > 96 * 1024:
                    conflict = True
        if conflict:
            return (
                replace(
                    result,
                    stdout="",
                    stderr="Invalid or protected policy. No changes saved.",
                    exit_code=1,
                    snapshot_error="Protected files",
                ),
                files,
            )
        if automatic and self.initial:
            merged = ShellFiles(files)
            if result.exit_code == 0 and "memory.json" in after:
                merged["memory.json"] = after["memory.json"]
            return result, merged
        return result, after

    def run(self, command, files, inputs, library):
        self.index += 1
        automatic = command.strip() in (RUN_CHECK, "python3 auto.py")
        stamp = digest([command, pack(files), {k: bytes_hash(v) for k, v in inputs.items()}])

        def execute():
            result, after = self._execute(command, files, inputs, library, automatic)
            return dict(result=asdict(result), after=pack(after))

        data = self.cache(f"tool/{self.turn}/{self.index}", stamp, execute)
        result, after = ShellExecResult(**data["result"]), unpack(data["after"])
        if self.initial:
            before, saved = version(files), version(after)
            if before != saved:
                self.prior = {k: files[k] for k in MUTABLE}
                self.revisions.append(
                    dict(
                        revision=len(self.revisions) + 1,
                        turn=self.turn,
                        before=before,
                        after=saved,
                        source={k: after[k].decode() for k in MUTABLE},
                    )
                )
            if automatic:
                report = advice(result.stdout) if result.exit_code == 0 else None
                event = dict(
                    turn=self.turn,
                    version=before,
                    revision=len(self.revisions),
                    success=bool(report),
                    move=report["move"] if report else None,
                    memory_in=bytes_hash(files.get("memory.json", b"")),
                    memory_out=bytes_hash(after.get("memory.json", b"")),
                )
                if self.prior is not None and report:
                    # A scoring-only shadow execution. Same input and pre-update memory,
                    # previous sources. Its resulting files never enter the real guest.
                    previous = ShellFiles(files)
                    previous.update(self.prior)

                    def shadow():
                        baseline, _ = self._execute(command, previous, inputs, library, True)
                        return advice(baseline.stdout) if baseline.exit_code == 0 else None

                    old = self.cache(
                        f"shadow/{self.turn}/{self.index}", digest([stamp, version(previous)]), shadow
                    )
                    event.update(
                        previous=version(previous),
                        old_move=old["move"] if old else None,
                        changed_suggestion=old["move"] != report["move"] if old else None,
                    )
                self.runs.append(event)
        return result, after


class Workspace:
    def __init__(self, task, image, cache):
        self.arm = task.arm
        self.ws = None
        if self.arm != "Text":
            self.ws = ShellWorkspace(
                episode="private",
                seat=task.evaluated_seat,
                unified_mode=True,
                max_calls=MAX_TOOLS,
                backend=ShellBackend(image=image),
            )
            if task.initial_workspace:
                self.ws.install_initial(task.initial_workspace, task.benchmark)
            self.ws.backend = PolicySandbox(self.ws.backend, self.ws.files, task.arm, cache)

    def begin(self, game, state, seat, turn):
        self.tools = []
        self.turn = turn
        if not self.ws:
            return None
        self.ws.backend.turn, self.ws.backend.index = turn, 0
        self.ws.begin_turn(
            **game.shell_projection(state, seat, turn), public_moves=game.workspace_moves(state, seat)
        )
        if not self.ws.ready_for_auto():
            return None
        self.bash(RUN_CHECK, scheduled=True)
        entry = self.ws.audit[-1]
        if entry["exit_code"] == 0 and not entry["warning"] and not entry["truncated"]:
            return advice(entry["stdout"])
        return None

    def bash(self, command, scheduled=False):
        require(self.ws and len(self.tools) < MAX_TOOLS, "tool limit")
        start = len(self.ws.audit)
        receipt = self.ws.dispatch("bash", {"command": command}, scheduled=scheduled)
        entry = self.ws.audit[-1] if len(self.ws.audit) > start else {"rejected": True}
        self.tools.append(dict(command=command, scheduled=scheduled, receipt=receipt, audit=entry))
        return receipt

    def revision(self):
        return version(self.ws.files) if self.ws and self.ws.initial_workspace_sha256 else None
