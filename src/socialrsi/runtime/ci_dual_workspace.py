"""CI task workspace -> private snapshot bridge, with explicit permissions.

The task sandbox is authoritative. Guest changes to task/ never write back.
Native read/list/edit/submit remain under the original CI harness.
"""
from __future__ import annotations

from contextlib import nullcontext
from dataclasses import dataclass, field, replace
import hashlib
import json
from pathlib import PurePosixPath
from typing import Any

from socialrsi.phase13.config import FROZEN_BUDGET
from socialrsi.phase13.workspace import DockerPythonExecutor, WorkspaceValidationError

MAX_IMPORT_FILES = 128
MAX_IMPORT_FILE = 512 * 1024
MAX_IMPORT_BYTES = 4 * 1024 * 1024
PRIVATE_EXTENSIONS = (".py", ".md", ".json", ".txt", ".csv", ".tsv", ".yaml", ".yml", ".log")
PRIVATE_TOOLS = frozenset(("private_list", "private_read", "private_write", "private_sync", "private_run_python"))


def safe_path(value):
    """Reject, rather than normalize away, any traversal or absolute path."""
    if not isinstance(value, str) or not value or len(value) > 512:
        raise ValueError("Expected a nonempty relative file path")
    value = value.replace("\\", "/")
    parts = value.split("/")
    if any(not p or p in (".", "..") or ":" in p or any(ord(c) < 32 for c in p) for p in parts):
        raise ValueError("Path must stay within the selected workspace")
    if any(p in ("__pycache__", ".pytest_cache") for p in parts):
        raise ValueError("Cache paths are not workspace inputs")
    return value


def digest(data):
    return hashlib.sha256(data).hexdigest()


def tool(name, description, props=None, required=()):
    return {"name": name, "description": description, "input_schema": {
        "type": "object", "properties": props or {}, "required": list(required),
        "additionalProperties": False}}


STR = {"type": "string"}
INT = {"type": "integer"}
NOTES_TOOLS = (
    tool("private_list", "List private files and imported task snapshot metadata. Prefix filters paths; offset paginates.",
         {"prefix": STR, "offset": INT}),
    tool("private_read", "Read a private file (private/...) or imported snapshot (task/...). Offset is a character offset.",
         {"path": STR, "offset": INT}, ("path",)),
    tool("private_write", "Write a private note or helper under private/; path is relative to private/.",
         {"path": STR, "content": STR}, ("path", "content")),
)
SYNC_TOOL = tool("private_sync", "Import full visible task files into task/. Pass paths, all=true, or neither to refresh previously selected files. Import is logged; no hidden tests or private roles are accessible.",
                 {"paths": {"type": "array", "items": STR, "maxItems": MAX_IMPORT_FILES},
                  "all": {"type": "boolean"}})
EXEC_TOOL = tool("private_run_python", "Run offline Python from /work, with task/ snapshots and private/ persistent helpers. Use code OR a script_path relative to private/. Imported files refresh first; only private/ outputs persist. No task writes are published.",
                 {"code": STR, "script_path": STR})
ARM_MODES = {"solo": "none", "base": "none", "skill": "none",
             "notes": "notes", "mirror_notes": "mirror", "exec": "exec",
             "control": "none"}


def tools_for(mode):
    if mode == "none":
        return []
    if mode not in ("notes", "mirror", "exec"):
        raise ValueError("Unknown private workspace mode")
    out = list(NOTES_TOOLS)
    if mode in ("mirror", "exec"):
        out.append(SYNC_TOOL)
    if mode == "exec":
        out.append(EXEC_TOOL)
    return out


def interface_note(mode):
    if mode == "none":
        return ""
    note = ("Optional PRIVATE workspace: private_list/read/write maintain notes or drafts across turns. "
            "These are not team files, and cannot submit or change the actual task. "
            "Use the original CI edit_file, send_message and submit for official actions. "
            "No private tool call is mandatory.")
    if mode in ("mirror", "exec"):
        note += (" private_sync(paths=[...]) imports selected visible task files, or all=true imports the listed workspace within quotas. "
                 "Imported task/ paths are snapshots of the authoritative native files; inspect hashes and refresh when needed. "
                 "Private writes use paths relative to private/. Read paths begin with task/ or private/.")
    if mode == "exec":
        note += (" private_run_python(code=\"from pathlib import Path; print(list(Path('task').rglob('*.csv')))\") "
                 "runs offline Python. Read task/ and save reusable work in private/ (create the directory if absent). "
                 "Already imported files are refreshed before each execution; task/ changes made in Python are discarded. "
                 "To publish a draft, read private/ output and make an explicit native edit_file call. "
                 "Prefer simple scripts and reuse useful prior work rather than recreating it.")
    return note


class PrivateExecutor(DockerPythonExecutor):
    """Import size is separately bounded. Guest task/ bytes are never extracted."""
    def _extraction_policy(self, path):
        if not path.startswith("private/"):
            return "skip"
        return "workspace"


@dataclass
class DualWorkspace:
    mode: str
    executor: Any = None
    image: str = "socialexec-ci:py312"
    semaphore: Any = None
    private: dict[str, bytes] = field(default_factory=dict)
    imported: dict[str, bytes] = field(default_factory=dict)
    selected: set[str] = field(default_factory=set)
    events: list[dict] = field(default_factory=list)
    round_no: int = 0
    revision: int = 0
    infrastructure_errors: list[str] = field(default_factory=list)

    def __post_init__(self):
        self.budget = replace(FROZEN_BUDGET, docker_image=self.image,
                              allowed_extensions=PRIVATE_EXTENSIONS,
                              max_workspace_files=64, max_workspace_total_bytes=512*1024,
                              max_file_bytes=64*1024, python_timeout_s=20)
        if self.mode == "exec" and self.executor is None:
            self.executor = PrivateExecutor(self.budget)

    def allowed(self):
        return {t["name"] for t in tools_for(self.mode)}

    def _event(self, kind, **data):
        self.events.append({"kind": kind, "round": self.round_no, **data})

    def _sync(self, native, sb, paths=None, all_files=False, *, reason="explicit"):
        # Native list/read are the only source. No access to record.json,
        # hidden tests, peer private facts or host directories.
        if not isinstance(all_files, bool):
            raise ValueError("all must be boolean")
        names = {}
        self._event("native_import_list", reason=reason, native_list_calls=1)
        for raw in native(sb, "list_files", {}).splitlines():
            if not raw:
                continue
            name = safe_path(raw)
            if name in names and names[name] != raw:
                raise ValueError("Ambiguous native file name")
            names[name] = raw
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
        fresh = {}
        for rel in sorted(selected & names.keys()):
            self._event("native_import_read", path=rel, reason=reason, native_read_calls=1)
            text = native(sb, "read_file", {"path": names[rel]})
            if not isinstance(text, str):
                raise ValueError("Native read did not return text")
            data = text.encode("utf-8")
            if len(data) > MAX_IMPORT_FILE:
                raise ValueError(f"Imported file too large: {rel}")
            fresh[rel] = data
        total = sum(map(len, fresh.values()))
        if total > MAX_IMPORT_BYTES:
            raise ValueError("Imported data exceeds total byte quota")
        changed = sorted(k for k, v in fresh.items() if self.imported.get(k) != v)
        deleted = sorted(self.imported.keys() - fresh.keys())
        if changed or deleted:
            self.revision += 1
        self.selected, self.imported = selected, fresh
        self._event("sync", reason=reason, revision=self.revision, bytes=total,
                    changed=changed, deleted=deleted,
                    files={k: digest(v) for k,v in fresh.items()})
        return {"ok": True, "revision": self.revision, "files": len(fresh), "bytes": total,
                "changed_count": len(changed), "deleted_count": len(deleted),
                "changed": changed[:12], "deleted": deleted[:12],
                "note": "Use private_list(prefix='task/') for hashes and file names."}

    def _list(self, prefix="", offset=0):
        if not isinstance(prefix, str) or not isinstance(offset, int) or isinstance(offset, bool) or offset < 0:
            raise ValueError("Invalid prefix or offset")
        files = {**{"task/"+k:v for k,v in self.imported.items()},
                 **{"private/"+k:v for k,v in self.private.items()}}
        names = sorted(k for k in files if k.startswith(prefix))
        result = []
        for k in names[offset:offset+50]:
            row = {"path": k, "bytes": len(files[k]), "sha256": digest(files[k])}
            if len(json.dumps(result+[row], ensure_ascii=False)) > 4400:
                break
            result.append(row)
        end = offset+len(result)
        return {"ok": True, "revision": self.revision, "total": len(names),
                "files": result, "next_offset": end if end < len(names) else None}

    def _read(self, path, offset=0):
        path = safe_path(path)
        prefix, sep, rel = path.partition("/")
        if not sep or prefix not in ("task","private"):
            raise ValueError("Read from task/ or private/")
        source = self.imported if prefix == "task" else self.private
        if rel not in source:
            raise ValueError("File does not exist")
        if not isinstance(offset, int) or isinstance(offset,bool) or offset < 0:
            raise ValueError("Expected nonnegative offset")
        data = source[rel]
        text = data.decode("utf-8", errors="replace")
        end = min(len(text), offset+3000)
        # Bound encoded JSON too, including escapes.
        while len(json.dumps(text[offset:end], ensure_ascii=False)) > 4200:
            end = offset+(end-offset)//2
        self._event("read", path=path, offset=offset, revision=self.revision)
        return {"ok": True, "path": path, "sha256": digest(data), "revision": self.revision,
                "content": text[offset:end], "next_offset": end if end < len(text) else None}

    def _validate_private(self, files):
        if len(files) > self.budget.max_workspace_files or sum(map(len, files.values())) > self.budget.max_workspace_total_bytes:
            raise ValueError("Private workspace quota exceeded")
        for path, data in files.items():
            safe_path(path)
            if not isinstance(data, bytes) or len(data) > self.budget.max_file_bytes:
                raise ValueError("Invalid or oversized private file")
            if PurePosixPath(path).suffix.lower() not in PRIVATE_EXTENSIONS or any(p.startswith(".") for p in path.split("/")):
                raise ValueError("Unsupported private file name or extension")

    def _write(self, path, content):
        path = safe_path(path)
        if not isinstance(content, str):
            raise ValueError("Expected text content")
        updated = {**self.private, path: content.encode("utf-8")}
        self._validate_private(updated)
        self.private = updated
        self._event("write", path=path, sha256=digest(updated[path]))
        return {"ok": True, "path": "private/"+path, "bytes": len(updated[path])}

    def _execute(self, native, sb, code=None, script_path=None):
        if (code is None) == (script_path is None):
            raise ValueError("Provide exactly one of code or script_path")
        if code is not None and (not isinstance(code, str) or len(code.encode("utf-8")) > self.budget.max_file_bytes):
            raise ValueError("Invalid inline code")
        if script_path is not None:
            script_path = safe_path(script_path)
            if script_path not in self.private or not script_path.endswith(".py"):
                raise ValueError("Script must be a saved private Python file")
        # Refresh only previously selected names; discovering new files remains explicit.
        if self.selected:
            self._sync(native, sb, reason="before_python")
        payload = {**{"task/"+k:v for k,v in self.imported.items()},
                   **{"private/"+k:v for k,v in self.private.items()},
                   "_sync_manifest.json": json.dumps({"revision":self.revision,
                       "files":{k:digest(v) for k,v in self.imported.items()}}).encode("utf-8")}
        try:
            with self.semaphore if self.semaphore is not None else nullcontext():
                result = self.executor.execute(files=payload, code=code,
                    script_path="private/"+script_path if script_path is not None else None)
        except Exception as exc:
            self.infrastructure_errors.append(type(exc).__name__)
            raise RuntimeError("Private Docker executor failed") from exc
        updated = result.get("updated_files")
        if result.get("sandbox_error"):
            self.infrastructure_errors.append("private_sandbox_error")
        if result.get("ok") and isinstance(updated, dict):
            # Defense in depth even if an alternate executor returns task/ files.
            new = {safe_path(k[len("private/"):]):v for k,v in updated.items() if k.startswith("private/")}
            self._validate_private(new)
            self.private = new
        self._event("python", ok=bool(result.get("ok")), revision=self.revision,
                    inline_chars=len(code or ""), elapsed_s=result.get("elapsed_s"),
                    private_files=len(self.private), exit_code=result.get("exit_code"))
        return {"ok": bool(result.get("ok")), "exit_code": result.get("exit_code"),
                "revision":self.revision, "stdout":str(result.get("stdout") or "")[:2000],
                "stderr":str(result.get("stderr") or "")[:1000],
                "timed_out":bool(result.get("timed_out")),
                "note":"Only successful private/ outputs persist; task/ changes are discarded."}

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
                out = self._sync(native, sb, paths=args.get("paths"), all_files=args.get("all",False))
            elif name == "private_run_python":
                out = self._execute(native, sb, **args)
            else:
                raise ValueError("Unknown private tool")
        except (ValueError, TypeError, WorkspaceValidationError, UnicodeError) as exc:
            out = {"ok": False, "error": str(exc)[:1000]}
        self._event("tool", name=name, ok=out["ok"])
        encoded = json.dumps(out, ensure_ascii=False)
        if len(encoded) > 5900:
            return json.dumps({"ok":out["ok"], "revision":self.revision,
                               "output_truncated":True, "preview":encoded[:2500]}, ensure_ascii=False)
        return encoded
