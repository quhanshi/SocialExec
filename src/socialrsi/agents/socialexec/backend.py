"""Keep the initial advisor, scratch work, and tested revision in distinct snapshots."""
from __future__ import annotations

from dataclasses import replace

from socialrsi.workspace.initial import FILES
from socialrsi.workspace.shell_backend import ShellFiles
from socialrsi.workspace.unified import RUN_CHECK


class ProtectedBackend:
    """Commit only automatic memory from advisor runs and only scratch from manual runs."""

    def __init__(self, backend, initial):
        self.backend = backend
        self.initial = {name: initial[name] for name in FILES}
        self.blocked = 0

    def run(self, command, files, inputs, library):
        if any(files.get(k) != value for k, value in self.initial.items()):
            raise RuntimeError("The initial workspace has changed")
        check = command.strip() in (RUN_CHECK, "python3 auto.py")
        snapshot = (ShellFiles((k, files[k]) for k in (*FILES, "memory.json") if k in files)
                    if check else ShellFiles(files))
        locked = list(FILES)
        if not check and "memory.json" in files:
            locked.append("memory.json")
        script = "chmod 0444 " + " ".join(locked) + " || exit 1\n" + command
        result, after = self.backend.run(script, snapshot, inputs, library)
        if result.sandbox_error or result.timed_out or result.snapshot_error:
            return result, files
        if not check and "memory.json" not in locked:
            locked.append("memory.json")  # also block creation on an empty workspace
        if any(after.get(k) != files.get(k) for k in locked):
            self.blocked += 1
            return replace(result, stdout="", stderr="Protected advisor or memory. No changes saved.",
                           exit_code=1, snapshot_error="Invalid advisor transaction"), files
        if check:
            merged = ShellFiles(files)
            if "memory.json" in after:
                merged["memory.json"] = after["memory.json"]
            else:
                merged.pop("memory.json", None)
            after = merged
        return result, after
