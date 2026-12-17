"""CI task workspace -> private snapshot bridge, with explicit permissions.

The task sandbox is authoritative. Successful Python changes are staged;
only explicit, version-checked publication invokes native edit_file.
Native read/list/edit/submit remain under the original CI harness.
"""
from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass, field
import json
import os
from pathlib import PurePosixPath
import stat
from typing import Any

from socialrsi.adapters.benchmarks.ci.observations import OBSERVATION_FILE, Observations, TurnStatus, event_filter
from socialrsi.core.models import WorkspaceLimits
from socialrsi.runtime.accounting import activity, diagnostic_error
from socialrsi.workspace.errors import WorkspaceValidationError
from socialrsi.workspace.paths import digest, is_unsafe_windows_segment, safe_path
from socialrsi.workspace.sandbox import PrivatePythonExecutor
from socialrsi.workspace.store import CheckReceipt, EpisodeWorkspaceStore, StagedFile

MAX_IMPORT_FILES = 128
MAX_IMPORT_FILE = 512 * 1024
MAX_IMPORT_BYTES = 4 * 1024 * 1024
MAX_PUBLISH_FILES = 32
MAX_OBSERVATION_BYTES = 512 * 1024
EXEC_MODES = ("exec", "exec_manual", "exec_auto", "exec_observed")
OBSERVED_MODES = ("mirror_observed", "exec_observed")
MIRROR_MODES = ("mirror", "mirror_observed", *EXEC_MODES)
PUBLISH_MODES = ("exec", "exec_auto", "exec_observed")
PRIVATE_EXTENSIONS = (".py", ".md", ".json", ".txt", ".csv", ".tsv", ".yaml", ".yml", ".log")
PRIVATE_TOOLS = frozenset(
    (
        "private_list",
        "private_read",
        "private_write",
        "private_sync",
        "private_run_python",
        "private_publish",
        "private_observe",
        "private_status",
        "private_run_check",
    )
)

# Historical Phase 17 dual-workspace execution limits (injected cleanly via WorkspaceLimits).
DEFAULT_DUAL_LIMITS = WorkspaceLimits(
    docker_image="socialexec-ci:py312",
    allowed_extensions=PRIVATE_EXTENSIONS,
    max_file_bytes=64 * 1024,
    max_workspace_files=64,
    max_workspace_total_bytes=512 * 1024,
    max_tool_output_chars=6000,
    python_timeout_s=20.0,
)


def tool(name, description, props=None, required=()):
    return {
        "name": name,
        "description": description,
        "input_schema": {
            "type": "object",
            "properties": props or {},
            "required": list(required),
            "additionalProperties": False,
        },
    }


STR = {"type": "string"}
INT = {"type": "integer"}
NOTES_TOOLS = (
    tool(
        "private_list",
        "List available workspace paths, sizes and hashes. Use the returned paths with private_read.",
        {"prefix": STR, "offset": INT},
    ),
    tool(
        "private_read",
        "Read a workspace file by its listed path, e.g. private/notes.md. Offset is a character offset.",
        {"path": STR, "offset": INT},
        ("path",),
    ),
    tool(
        "private_write",
        "Write a private note or helper under private/; path is relative to private/.",
        {"path": STR, "content": STR},
        ("path", "content"),
    ),
)
SYNC_TOOL = tool(
    "private_sync",
    "Import full visible task files into task/. Pass paths, all=true, or neither to refresh previously selected files. Import is logged; no hidden tests or private roles are accessible.",
    {"paths": {"type": "array", "items": STR, "maxItems": MAX_IMPORT_FILES}, "all": {"type": "boolean"}},
)
EXEC_TOOL = tool(
    "private_run_python",
    'Run offline Python from /work. First use imports visible task files; import solution directly or use Path("task/..."). Use code OR script_path relative to private/. Write task/... to stage an edit; optionally specify publish_paths to publish named outputs after success. Private/ outputs persist on success.',
    {
        "code": STR,
        "script_path": STR,
        "publish_paths": {"type": "array", "items": STR, "maxItems": MAX_PUBLISH_FILES},
    },
)
MANUAL_EXEC_TOOL = tool(
    "private_run_python",
    "Run offline Python; imported files refresh first. Only private/ outputs persist. Use native edit_file to publish.",
    {"code": STR, "script_path": STR},
)
AUTO_EXEC_TOOL = tool(
    "private_run_python",
    "Run offline Python. Optionally pass publish_paths (relative task paths) to publish only those changed outputs after successful execution and version checks. Other task changes remain staged.",
    {
        "code": STR,
        "script_path": STR,
        "publish_paths": {"type": "array", "items": STR, "maxItems": MAX_PUBLISH_FILES},
    },
)
PUBLISH_TOOL = tool(
    "private_publish",
    "Publish staged task/ outputs by relative paths without reading or regenerating contents. Checks original file versions, then invokes native edit_file. Cannot publish private notes or delete files.",
    {"paths": {"type": "array", "items": STR, "maxItems": MAX_PUBLISH_FILES}},
    ("paths",),
)
EVENT_FILTER = {"after_id": INT, "seats": {"type": "array", "items": STR, "maxItems": 32}}
OBSERVE_TOOL = tool(
    "private_observe",
    "Read a page of numbered visible channel messages and your native action receipts. Use after_id to continue and seats to filter. Read observations.jsonl with private_read for full text.",
    EVENT_FILTER,
)
STATUS_TOOL = tool(
    "private_status",
    "Show current submission availability, the latest native action and any pending work.",
)
CHECK_TOOL = tool(
    "private_run_check",
    "Run a saved deterministic script on exactly the listed native files and filtered observations.jsonl. No changes persist. Print one JSON object with verdict pass, fail or unknown and a short detail. Reuses the result while the script and inputs match.",
    {"script_path": STR, "paths": {"type": "array", "items": STR, "maxItems": MAX_IMPORT_FILES}, **EVENT_FILTER},
    ("script_path", "paths"),
)
ARM_MODES = {
    "solo": "none",
    "base": "none",
    "skill": "none",
    "notes": "notes",
    "mirror_notes": "mirror",
    "exec": "exec",
    "exec_manual": "exec_manual",
    "exec_auto": "exec_auto",
    "mirror_observed": "mirror_observed",
    "exec_observed": "exec_observed",
    "control": "none",
}
# Same private permissions and interface text, independently of static SKILL.
NO_SKILL_WORKSPACES = ("notes_no_skill", "mirror_notes_no_skill", "exec_no_skill")
ARM_MODES.update({arm: ARM_MODES[arm.removesuffix("_no_skill")] for arm in NO_SKILL_WORKSPACES})

CHAT_STEPS = 4
CHAT_PYTHON = tool(
    "private_run_python",
    "Run offline Python from /work with code OR script_path relative to private/. "
    "Only files under private/ persist on success.",
    {"code": STR, "script_path": STR},
)

# Backwards-compatible alias for PrivateExecutor
PrivateExecutor = PrivatePythonExecutor


def workspace_mode(arm: str, environment: str) -> str:
    mode = ARM_MODES[arm]
    if environment == "sandbox":
        return mode
    if environment != "chat" or mode not in ("none", "notes", "exec"):
        raise ValueError(f"Unsupported arm {arm} for {environment}")
    return "none" if mode == "none" else "chat_" + mode


def tools_for(mode: str) -> list[dict]:
    if mode == "none":
        return []
    if mode in ("chat_notes", "chat_exec"):
        return [*NOTES_TOOLS, *([CHAT_PYTHON] if mode == "chat_exec" else [])]
    if mode not in ("notes", *MIRROR_MODES):
        raise ValueError("Unknown private workspace mode")
    out = list(NOTES_TOOLS)
    if mode in MIRROR_MODES:
        out.append(SYNC_TOOL)
    if mode in EXEC_MODES:
        out.append({"exec_manual": MANUAL_EXEC_TOOL, "exec_auto": AUTO_EXEC_TOOL}.get(mode, EXEC_TOOL))
        if mode in PUBLISH_MODES:
            out.append(PUBLISH_TOOL)
    if mode in OBSERVED_MODES:
        out.extend((OBSERVE_TOOL, STATUS_TOOL))
    if mode == "exec_observed":
        out.append(CHECK_TOOL)
    return out


def interface_note(mode: str) -> str:
    if mode == "none":
        return ""
    if mode in ("chat_notes", "chat_exec"):
        python = (
            " private_run_python runs offline Python in /work. Use code or script_path "
            "relative to private/. Only private/ files persist on success."
        ) if mode == "chat_exec" else ""
        return (
            "Optional PRIVATE workspace: private_list, private_read and private_write maintain "
            "notes across turns in this episode. Write relative to private/ (e.g. notes.md), "
            "then read private/notes.md."
            + python
            + f" Up to {CHAT_STEPS} private tool steps per turn. To post your one message, reply "
            "with plain text and no tool calls. Text accompanying tool calls stays private."
        )
    note = (
        "Optional PRIVATE workspace: private_list, private_read and private_write maintain notes across turns in this episode. "
        "Write relative to private/ (e.g. notes.md), then read the returned path (private/notes.md). "
        "Private notes are not team files. Official actions use edit_file, send_message and submit. "
        "No private tool call is mandatory."
    )
    if mode in MIRROR_MODES:
        note += (
            " private_sync(paths=[...]) imports selected visible task files, or all=true imports the listed workspace within quotas. "
            "Read snapshots under task/. Inspect hashes and refresh when needed."
        )
    if mode in EXEC_MODES:
        note += (
            " private_run_python(code=\"from pathlib import Path; print(list(Path('task').rglob('*.csv')))\") "
            "runs offline Python. Read task/ and save reusable work in private/ (create the directory if absent). "
            "First Python execution imports all visible task text within quotas unless you selected files first; subsequent executions refresh selected files. "
            "Working directory is /work. Use Path('task/<path>') for task files, Path('private/...') for your own files; import solution or import task.solution works for a root solution.py. Save reusable scripts under private/ and call script_path='helper.py'. Return concise findings, not full files. "
        )
        if mode == "exec_manual":
            note += " Task/ changes are discarded; publish via the original edit_file."
        else:
            note += (
                " Write the final text directly to task/<relative path> in Python. "
                "Successful changes are staged; private_publish(paths=['inventory.csv']) "
                "publishes bytes via native edit_file without copying text into chat. "
                "Only imported existing files or new files absent at execution start can be staged. "
                "Pending changes appear under staged/; task/ always shows authoritative snapshots. "
                "A changed source version blocks publication; refresh and regenerate rather than overwrite. "
                "No deletion or implicit submit."
            )
            note += " To execute and publish in one call, pass publish_paths=['inventory.csv'] to private_run_python; only explicitly named changes from that execution are published."
    if mode in OBSERVED_MODES:
        note += (
            " private_observe(after_id=0) lists numbered visible messages and your native action receipts. "
            "Use next_after_id to continue or private_read(path='observations.jsonl') for full text. "
            "Messages are claims; an action receipt records what the native tool actually did. "
            "private_status shows the latest native action and whether submit is available."
        )
    if mode == "exec_observed":
        note += (
            " Python can read observations.jsonl in /work. For repeatable checks, save a script in private/ "
            "and use private_run_check(script_path='check.py', paths=['inventory.csv']). "
            "It receives only the named files and matching observations. Use seats=[] for file-only checks, "
            "or filter by seat names and an after_id. Print one JSON object with verdict (pass, fail or unknown) "
            "and short detail with source IDs or filenames. Use deterministic checks; identical inputs reuse the result. "
            "Check results are your own findings. Use native actions to communicate or submit."
        )
    return note


@dataclass
class DualWorkspace:
    mode: str
    executor: Any = None
    image: str = "socialexec-ci:py312"
    semaphore: Any = None
    limits: WorkspaceLimits | None = None
    _private_store: EpisodeWorkspaceStore = field(init=False, repr=False)
    turn_input: bytes | None = field(default=None, init=False, repr=False)
    imported: dict[str, bytes] = field(default_factory=dict)
    selected: set[str] = field(default_factory=set)
    staged: dict[str, StagedFile] = field(default_factory=dict)
    native_names: dict[str, str] = field(default_factory=dict)
    native_versions: dict[str, tuple] = field(default_factory=dict)
    native_identity: Any = None
    events: list[dict] = field(default_factory=list)
    round_no: int = 0
    revision: int = 0
    infrastructure_errors: list[str] = field(default_factory=list)
    event_sink: Any = None
    turn: TurnStatus | None = None
    observations: Observations | None = field(init=False, default=None)
    checks: dict[str, CheckReceipt] = field(default_factory=dict)
    consult_handler: Any = None
    consult_timeout_s: float = 120.0
    cancel_event: Any = None

    def __post_init__(self):
        base = self.limits or DEFAULT_DUAL_LIMITS
        self.budget = WorkspaceLimits(
            docker_image=self.image,
            allowed_extensions=base.allowed_extensions,
            max_file_bytes=base.max_file_bytes,
            max_workspace_files=base.max_workspace_files,
            max_workspace_total_bytes=base.max_workspace_total_bytes,
            max_tool_output_chars=base.max_tool_output_chars,
            python_timeout_s=base.python_timeout_s,
        )
        self._private_store = EpisodeWorkspaceStore(
            persist_across_turns=True,
            limits=self.budget,
        )
        if self.mode in (*EXEC_MODES, "chat_exec") and self.executor is None:
            self.executor = PrivateExecutor(self.budget)
        if self.mode in OBSERVED_MODES:
            self.observations = Observations()

    @property
    def private(self) -> dict[str, bytes]:
        """Single source of truth backed by EpisodeWorkspaceStore."""
        return self._private_store.files

    @private.setter
    def private(self, value: dict[str, bytes]) -> None:
        self._private_store.files = dict(value)

    def discard_turn_notes(self):
        if self.mode != "chat_notes":
            raise ValueError("Turn-local storage requires chat_notes")
        self._private_store.persist_across_turns = False
        self._private_store.end_round()
        self._event("turn_notes_cleared")

    def allowed(self):
        return {t["name"] for t in tools_for(self.mode)}

    def _event(self, kind, **data):
        event = {"kind": kind, "round": self.round_no, **data}
        self.events.append(event)
        if self.event_sink is not None:
            self.event_sink(event)

    def _native_names(self, native, sb, reason):
        names = {}
        self._event("native_import_list", reason=reason, native_list_calls=1)
        for raw in native(sb, "list_files", {}).splitlines():
            if not raw:
                continue
            name = safe_path(raw)
            if name in names and names[name] != raw:
                raise ValueError("Ambiguous native file name")
            names[name] = raw
        if os.name == "nt" and len({n.casefold() for n in names}) != len(names):
            raise ValueError("Ambiguous native file names on Windows")
        return names

    def invalidate(self, path=None):
        if path is None:
            self.native_versions.clear()
        else:
            try:
                rel = safe_path(path)
            except ValueError:
                self.native_versions.clear()
                return
            for key in list(self.native_versions):
                if key == rel or (os.name == "nt" and key.casefold() == rel.casefold()):
                    self.native_versions.pop(key, None)

    def _native_version(self, sb, raw):
        if sb is None or not callable(getattr(sb, "_safe", None)) or not hasattr(sb, "dir"):
            return None
        try:
            p = sb._safe(raw)
            if not p.resolve().is_relative_to(sb.dir.resolve()):
                return None
            info = p.stat()
            if not stat.S_ISREG(info.st_mode):
                return None
            return (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
        except (OSError, ValueError, AttributeError):
            return None

    def _read_native(self, native, sb, rel, raw, reason):
        self._event("native_import_read", path=rel, reason=reason, native_read_calls=1)
        text = native(sb, "read_file", {"path": raw})
        if not isinstance(text, str):
            raise ValueError("Native read did not return text")
        data = text.encode("utf-8")
        if len(data) > MAX_IMPORT_FILE:
            raise ValueError(f"Imported file too large: {rel}")
        return data

    def _sync(self, native, sb, paths=None, all_files=False, *, reason="explicit"):
        if not isinstance(all_files, bool):
            raise ValueError("all must be boolean")
        names = self._native_names(native, sb, reason)
        if paths is not None and (not isinstance(paths, list) or len(paths) > MAX_IMPORT_FILES):
            raise ValueError("paths must be a bounded list of relative file names")
        if all_files and paths is not None:
            raise ValueError("Use paths OR all=true, not both")
        requested = set(names) if all_files else {safe_path(p) for p in (paths or [])}
        selected = self.selected | requested
        if len(selected) > MAX_IMPORT_FILES:
            raise ValueError("Import file limit exceeded; choose a smaller set")
        if requested - names.keys():
            raise ValueError("Requested task file is absent from the native file list")
        fresh, versions = {}, {}
        cached = 0
        if self.native_identity is not sb:
            self.native_versions.clear()
            self.native_identity = sb
        for rel in sorted(selected & names.keys()):
            version = self._native_version(sb, names[rel])
            if version is not None and self.native_versions.get(rel) == version and rel in self.imported:
                fresh[rel] = self.imported[rel]
                versions[rel] = version
                cached += 1
                continue
            fresh[rel] = self._read_native(native, sb, rel, names[rel], reason)
            if version is not None and self._native_version(sb, names[rel]) == version:
                versions[rel] = version
        total = sum(map(len, fresh.values()))
        if total > MAX_IMPORT_BYTES:
            raise ValueError("Imported data exceeds total byte quota")
        changed = sorted(k for k, v in fresh.items() if self.imported.get(k) != v)
        deleted = sorted(self.imported.keys() - fresh.keys())
        if changed or deleted:
            self.revision += 1
        self.selected, self.imported, self.native_names = selected, fresh, names
        self.native_versions = versions
        self._event(
            "sync",
            reason=reason,
            revision=self.revision,
            bytes=total,
            changed=changed,
            deleted=deleted,
            cache_hits=cached,
            files={k: digest(v) for k, v in fresh.items()},
        )
        return {
            "ok": True,
            "revision": self.revision,
            "files": len(fresh),
            "bytes": total,
            "changed_count": len(changed),
            "deleted_count": len(deleted),
            "cache_hits": cached,
            "changed": changed[:12],
            "deleted": deleted[:12],
            "note": "Use private_list(prefix='task/') for hashes and file names.",
        }

    def _list(self, prefix="", offset=0):
        if not isinstance(prefix, str) or not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
            raise ValueError("Invalid prefix or offset")
        if self.mode in ("chat_notes", "chat_exec") and prefix and not prefix.startswith("private/"):
            prefix = "private/" + prefix
        files = {
            **{"task/" + k: v for k, v in self.imported.items()},
            **{"private/" + k: v for k, v in self.private.items()},
            **{"staged/" + k: v.data for k, v in self.staged.items()},
        }
        names = sorted(k for k in files if k.startswith(prefix))
        result = []
        for k in names[offset : offset + 50]:
            row = {"path": k, "bytes": len(files[k]), "sha256": digest(files[k])}
            if k.startswith("staged/"):
                row["base_sha256"] = self.staged[k[7:]].base_sha256
            if len(json.dumps(result + [row], ensure_ascii=False)) > 4400:
                break
            result.append(row)
        end = offset + len(result)
        return {
            "ok": True,
            "revision": self.revision,
            "total": len(names),
            "files": result,
            "next_offset": end if end < len(names) else None,
            **(
                {"hint": "No task files imported yet. Use private_sync(all=true) to import visible files."}
                if self.mode in MIRROR_MODES and not self.selected
                else {}
            ),
        }

    def _read(self, path, offset=0):
        path = safe_path(path)
        if self.mode in ("chat_notes", "chat_exec") and not path.startswith("private/"):
            path = "private/" + path
        if not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
            raise ValueError("Expected nonnegative offset")
        if path == OBSERVATION_FILE and self.observations is not None:
            data = self.observations.payload()
        else:
            prefix, sep, rel = path.partition("/")
            if not sep or prefix not in ("task", "private", "staged"):
                raise ValueError("Use a path returned by private_list, e.g. private/notes.md")
            source = (
                self.imported
                if prefix == "task"
                else ({k: v.data for k, v in self.staged.items()} if prefix == "staged" else self.private)
            )
            if rel not in source:
                raise ValueError("File does not exist")
            data = source[rel]
        text = data.decode("utf-8", errors="replace")
        end = min(len(text), offset + 3000)
        while len(json.dumps(text[offset:end], ensure_ascii=False)) > 4200:
            end = offset + (end - offset) // 2
        chunk = text[offset:end]
        version = digest(data)
        self._event("read", path=path, offset=offset, revision=self.revision, sha256=version, chars=len(chunk))
        return {
            "ok": True,
            "path": path,
            "sha256": version,
            "revision": self.revision,
            "content": chunk,
            "next_offset": end if end < len(text) else None,
        }

    def _validate_private(self, files):
        self._private_store.validate_files_map(files)

    def _write(self, path, content):
        if self.mode in ("chat_notes", "chat_exec"):
            path = safe_path(path).removeprefix("private/")
        self._private_store.begin_round(self.round_no)
        rel, data, version = self._private_store.write_strict(path, content)
        self._event("write", path=rel, sha256=version)
        return {"ok": True, "path": "private/" + rel, "bytes": len(data)}

    def _observation_payload(self, scope=(0, None)):
        payload = self.observations.payload(*scope)
        if len(payload) > MAX_OBSERVATION_BYTES:
            raise ValueError("Observations too large for execution; filter the event range or seats")
        return payload

    def _run_python(self, payload, *, code=None, script_path=None):
        try:
            with activity("docker_wait"):
                with self.semaphore if self.semaphore is not None else nullcontext():
                    with activity("python"):
                        if self.consult_handler is not None:
                            result = self.executor.execute(
                                files=payload,
                                code=code,
                                script_path=script_path,
                                consult_handler=self.consult_handler,
                                consult_timeout_s=self.consult_timeout_s,
                                cancel_event=self.cancel_event,
                            )
                        else:
                            result = self.executor.execute(files=payload, code=code, script_path=script_path)
        except WorkspaceValidationError:
            raise
        except Exception as exc:
            detail = diagnostic_error(exc)
            self.infrastructure_errors.append(detail)
            self._event("docker_error", detail=detail)
            raise RuntimeError("Private Docker executor failed: " + detail) from exc
        if result.get("sandbox_error"):
            detail = str(result.get("error_message") or result.get("stderr") or "private sandbox failed")[:2000]
            self.infrastructure_errors.append(detail)
            self._event("docker_error", detail=detail)
        return result

    def _run_check(self, native, sb, script_path, paths, after_id=0, seats=None):
        script_path = safe_path(script_path)
        if not script_path.endswith(".py") or script_path not in self.private:
            raise ValueError("Check must use a saved private Python file")
        if not isinstance(paths, list) or len(paths) > MAX_IMPORT_FILES:
            raise ValueError("paths must list the task files the check may read")
        paths = sorted({safe_path(path) for path in paths})
        scope = event_filter(after_id, seats)
        if after_id > len(self.observations.events):
            raise ValueError("after_id is beyond the latest visible event")
        if script_path not in self.checks and len(self.checks) >= self.budget.max_workspace_files:
            raise ValueError("Too many distinct checks in this episode")

        observations = self._observation_payload(scope)
        observations_sha256 = digest(observations)
        script = self.private[script_path]
        script_sha256 = digest(script)
        names = self._native_names(native, sb, "check") if paths else {}
        if set(paths) - names.keys():
            raise ValueError("A check input is absent from the native file list")
        inputs, file_versions = {}, {}
        total_bytes = 0
        for path in paths:
            raw = names[path]
            before = self._native_version(sb, raw)
            data = self._read_native(native, sb, path, raw, "check")
            if before is not None and before != self._native_version(sb, raw):
                raise ValueError(f"Check input changed during read: {path}")
            total_bytes += len(data)
            if total_bytes > MAX_IMPORT_BYTES:
                raise ValueError("Check inputs exceed total byte quota")
            inputs[path] = data
            file_versions[path] = (raw, before)
        file_hashes = {path: digest(data) for path, data in inputs.items()}
        previous = self.checks.get(script_path)
        reused = (
            previous is not None
            and previous.script_sha256 == script_sha256
            and previous.event_scope == scope
            and previous.observations_sha256 == observations_sha256
            and previous.file_hashes == file_hashes
        )
        if reused:
            verdict = previous.result
        else:
            guest_script = "private/" + script_path
            payload = {
                guest_script: script,
                OBSERVATION_FILE: observations,
                **{"task/" + path: data for path, data in inputs.items()},
            }
            execution = self._run_python(payload, script_path=guest_script)
            self._event(
                "python",
                check=script_path,
                ok=bool(execution.get("ok")),
                elapsed_s=execution.get("elapsed_s"),
                exit_code=execution.get("exit_code"),
            )
            if not execution.get("ok"):
                return {
                    "ok": False,
                    "error": "Check script execution failed",
                    "stderr": str(execution.get("stderr") or "")[:1000],
                }
            try:
                parsed = json.loads(execution.get("stdout") or "")
            except json.JSONDecodeError:
                parsed = None
            if (
                not isinstance(parsed, dict)
                or parsed.get("verdict") not in ("pass", "fail", "unknown")
                or not isinstance(parsed.get("detail", ""), str)
            ):
                raise ValueError("Check must print one JSON object with verdict pass, fail or unknown and text detail")
            verdict = {"verdict": parsed["verdict"], "detail": parsed.get("detail", "")[:1000]}

        self.checks[script_path] = CheckReceipt(
            script_sha256, scope, observations_sha256, file_hashes, file_versions, verdict
        )
        self._event(
            "check",
            script_path=script_path,
            reused=reused,
            verdict=verdict["verdict"],
            file_hashes=file_hashes,
            observations_sha256=observations_sha256,
            event_scope=scope,
        )
        return {
            "ok": True,
            "script_path": script_path,
            **verdict,
            "reused": reused,
            "files_checked": len(file_hashes),
            "observations_sha256": observations_sha256,
        }

    def _status(self, sb, offset=0):
        if type(offset) is not int or not 0 <= offset <= len(self.checks):
            raise ValueError("Invalid check offset")
        checks = []
        for script_path in sorted(self.checks)[offset : offset + 4]:
            receipt = self.checks[script_path]
            current_script = self.private.get(script_path)
            if (
                current_script is None
                or digest(current_script) != receipt.script_sha256
                or digest(self.observations.payload(*receipt.event_scope)) != receipt.observations_sha256
            ):
                validity = "inputs_changed"
            elif any(
                version is not None and version != self._native_version(sb, raw)
                for raw, version in receipt.file_versions.values()
            ):
                validity = "inputs_changed"
            elif any(version is None for _, version in receipt.file_versions.values()):
                validity = "refresh_needed"
            else:
                validity = "current"
            checks.append({"script_path": script_path, "last_verdict": receipt.result["verdict"], "validity": validity})
        latest_action = next(
            (event for event in reversed(self.observations.events) if event["kind"] == "native_action"), None
        )
        if latest_action is not None:
            latest_action = {**latest_action, "result": latest_action["result"][:250]}
        return {
            "ok": True,
            "turn": self.turn.as_dict() if self.turn else None,
            "pending_drafts": sorted(self.staged)[:4],
            "pending_count": len(self.staged),
            "last_native_action": latest_action,
            "checks": checks,
            "next_offset": offset + len(checks) if offset + len(checks) < len(self.checks) else None,
        }

    def _execute(self, native, sb, code=None, script_path=None, publish_paths=None):
        if publish_paths is not None:
            if self.mode not in PUBLISH_MODES:
                raise ValueError("publish_paths requires a publication-enabled Exec condition")
            publish_paths = self._publish_paths(publish_paths)
        if (code is None) == (script_path is None):
            raise ValueError("Provide exactly one of code or script_path")
        if code is not None and (not isinstance(code, str) or len(code.encode("utf-8")) > self.budget.max_file_bytes):
            raise ValueError("Invalid inline code")
        if script_path is not None:
            script_path = safe_path(script_path)
            if self.mode == "chat_exec":
                script_path = script_path.removeprefix("private/")
            if script_path not in self.private or not script_path.endswith(".py"):
                raise ValueError("Script must be a saved private Python file")
        if self.mode != "chat_exec":
            self._sync(native, sb, all_files=not self.selected, reason="before_python")
        source_snapshot = dict(self.imported)
        source_names = dict(self.native_names)
        payload = {
            **{"task/" + k: v for k, v in self.imported.items()},
            **{"private/" + k: v for k, v in self.private.items()},
            "_sync_manifest.json": json.dumps(
                {"revision": self.revision, "files": {k: digest(v) for k, v in self.imported.items()}}
            ).encode("utf-8"),
        }
        if self.turn_input is not None:
            payload["turn.json"] = self.turn_input
        if self.observations is not None:
            payload[OBSERVATION_FILE] = self._observation_payload()
        self._event(
            "python_start",
            code=code,
            script_path=script_path,
            revision=self.revision,
            imported_files=len(self.imported),
        )
        result = self._run_python(
            payload,
            code=code,
            script_path="private/" + script_path if script_path is not None else None,
        )
        updated = result.get("updated_files")
        generated = {}
        if result.get("ok"):
            if not isinstance(updated, dict):
                self.infrastructure_errors.append("missing_private_outputs")
                raise RuntimeError("Missing private execution output")
            new = {safe_path(k[len("private/") :]): v for k, v in updated.items() if k.startswith("private/")}
            self._validate_private(new)
            if self.mode not in ("exec_manual", "chat_exec"):
                for k, data in updated.items():
                    if not k.startswith("task/"):
                        continue
                    rel = safe_path(k[5:])
                    if source_snapshot.get(rel) == data:
                        continue
                    rel = self._target_path(rel)
                    if rel not in source_snapshot and self._resolve_name(source_names, rel) is not None:
                        raise ValueError(f"Import existing target before editing: {rel}")
                    if not isinstance(data, bytes) or len(data) > MAX_IMPORT_FILE:
                        raise ValueError(f"Oversized staged file: {rel}")
                    data = data.decode("utf-8").replace("\r\n", "\n").replace("\r", "\n").encode("utf-8")
                    base = digest(source_snapshot[rel]) if rel in source_snapshot else None
                    generated[rel] = StagedFile(data, base, self.revision)
                staged = {**self.staged, **generated}
                if len(staged) > MAX_IMPORT_FILES or sum(len(v.data) for v in staged.values()) > MAX_IMPORT_BYTES:
                    raise ValueError("Staged file quota exceeded")
                self.staged = staged
                for rel, draft in generated.items():
                    self._event(
                        "stage",
                        path=rel,
                        base_sha256=draft.base_sha256,
                        output_sha256=digest(draft.data),
                        bytes=len(draft.data),
                        revision=draft.revision,
                    )
            self._private_store.begin_round(self.round_no)
            changes = self._private_store.replace_all_strict(new)
            for path, new_sha in changes:
                self._event("python_private_change", path=path, sha256=new_sha)
        self._event(
            "python",
            ok=bool(result.get("ok")),
            revision=self.revision,
            inline_chars=len(code or ""),
            elapsed_s=result.get("elapsed_s"),
            private_files=len(self.private),
            exit_code=result.get("exit_code"),
            stderr=str(result.get("stderr") or "")[:2000],
            timed_out=bool(result.get("timed_out")),
            sandbox_error=bool(result.get("sandbox_error")),
        )
        publication = None
        if result.get("ok") and publish_paths is not None:
            if not set(publish_paths) <= generated.keys():
                publication = {"ok": False, "error": "Requested paths must all be changed outputs of this execution"}
            else:
                publication = self._publish(native, sb, publish_paths, reason="auto")
        return {
            "ok": bool(result.get("ok")) and (publication is None or publication["ok"]),
            "python_ok": bool(result.get("ok")),
            "exit_code": result.get("exit_code"),
            "staged_paths": sorted(generated)[:24],
            "staged_count": len(generated),
            "publication": publication,
            "revision": self.revision,
            "stdout": str(result.get("stdout") or "")[:2000],
            "stderr": str(result.get("stderr") or "")[:1000],
            "timed_out": bool(result.get("timed_out")),
            "note": (
                "Only private/ files persist."
                if self.mode == "chat_exec"
                else "Task edits discarded."
                if self.mode == "exec_manual"
                else "Staged files need private_publish unless already published."
            ),
        }

    @staticmethod
    def _target_path(path):
        rel = safe_path(path)
        if any(part.startswith(".") or is_unsafe_windows_segment(part) for part in rel.split("/")):
            raise ValueError("Unsupported publication path")
        return rel

    @staticmethod
    def _resolve_name(names, rel):
        if rel in names:
            return names[rel]
        if os.name == "nt":
            match = next((name for name in names if name.casefold() == rel.casefold()), None)
            if match is not None:
                return names[match]
        return None

    def _publish_paths(self, paths):
        if not isinstance(paths, list) or not 1 <= len(paths) <= MAX_PUBLISH_FILES:
            raise ValueError("Provide 1–32 explicit relative task paths")
        result = [self._target_path(p) for p in paths]
        if len(set(p.casefold() if os.name == "nt" else p for p in result)) != len(result):
            raise ValueError("Duplicate publish paths")
        return result

    def _publish(self, native, sb, paths, *, reason="explicit"):
        if self.mode not in PUBLISH_MODES:
            raise PermissionError("Publication unavailable")
        paths = self._publish_paths(paths)
        if not set(paths) <= self.staged.keys():
            raise ValueError("All requested paths must have staged output")
        if len(self.selected | set(paths)) > MAX_IMPORT_FILES:
            raise ValueError("Publication exceeds imported file quota")
        projected = {**self.imported, **{rel: self.staged[rel].data for rel in paths}}
        if sum(map(len, projected.values())) > MAX_IMPORT_BYTES:
            raise ValueError("Publication exceeds imported byte quota")
        names = self._native_names(native, sb, "publish_preflight")
        conflicts = []
        for rel in paths:
            draft = self.staged[rel]
            actual = self._resolve_name(names, rel)
            current = None
            if actual is not None:
                self._event("native_import_read", path=rel, reason="publish_preflight", native_read_calls=1)
                current = digest(native(sb, "read_file", {"path": actual}).encode("utf-8"))
            if current != draft.base_sha256:
                conflicts.append(rel)
        if conflicts:
            self._event("publish_conflict", paths=conflicts, reason=reason)
            return {
                "ok": False,
                "conflicts": conflicts,
                "published": [],
                "error": "Source changed since execution; sync and regenerate the staged output.",
            }
        published = []
        for rel in paths:
            draft = self.staged[rel]
            try:
                self._event(
                    "publish_attempt",
                    path=rel,
                    reason=reason,
                    base_sha256=draft.base_sha256,
                    output_sha256=digest(draft.data),
                    native_edit_calls=1,
                )
                native(sb, "edit_file", {"path": rel, "content": draft.data.decode("utf-8")})
                self._event("native_import_read", path=rel, reason="publish_verify", native_read_calls=1)
                actual = native(sb, "read_file", {"path": rel}).encode("utf-8")
                if actual != draft.data:
                    raise RuntimeError("Published file content differs from staged content")
            except Exception as exc:
                self._event("publish_error", path=rel, reason=reason, error_type=type(exc).__name__)
                return {
                    "ok": False,
                    "published": published,
                    "failed_path": rel,
                    "remaining": paths[len(published) :],
                    "error": "Native write or verification failed; inspect authoritative files before retrying.",
                }
            self.invalidate(rel)
            self.selected.add(rel)
            self.imported[rel] = actual
            del self.staged[rel]
            self.revision += 1
            published.append(rel)
            self._event(
                "publish",
                path=rel,
                reason=reason,
                revision=self.revision,
                base_sha256=draft.base_sha256,
                output_sha256=digest(actual),
                bytes=len(actual),
            )
        return {"ok": True, "published": published, "revision": self.revision}

    def dispatch(self, native, sb, name, args):
        if name not in self.allowed():
            raise PermissionError("Private tool unavailable for this condition")
        try:
            if not isinstance(args, dict):
                raise ValueError("Expected object arguments")
            if name == "private_list":
                out = self._list(**args)
            elif name == "private_read":
                out = self._read(**args)
            elif name == "private_write":
                out = self._write(**args)
            elif name == "private_sync":
                out = self._sync(native, sb, paths=args.get("paths"), all_files=args.get("all", False))
            elif name == "private_run_python":
                out = self._execute(native, sb, **args)
            elif name == "private_publish":
                out = self._publish(native, sb, **args)
            elif name == "private_observe":
                out = self.observations.page(**args)
            elif name == "private_status":
                out = self._status(sb, **args)
            elif name == "private_run_check":
                out = self._run_check(native, sb, **args)
            else:
                raise ValueError("Unknown private tool")
        except (ValueError, TypeError, WorkspaceValidationError, UnicodeError) as exc:
            out = {"ok": False, "error": str(exc)[:1000]}
        self._event("tool", name=name, ok=out["ok"], error=out.get("error"))
        encoded = json.dumps(out, ensure_ascii=False)
        if len(encoded) > 5900:
            return json.dumps(
                {"ok": out["ok"], "revision": self.revision, "output_truncated": True, "preview": encoded[:2500]},
                ensure_ascii=False,
            )
        return encoded
