"""Exact edits on one model-visible Python file. No filesystem access or host execution."""
from __future__ import annotations

import ast
import hashlib
import json


class FileError(ValueError):
    """Feedback safe to return to the author of the candidate."""


def _text(value, field):
    if type(value) is not str or "\x00" in value:
        raise FileError(f"{field} must be text without NUL")
    try:
        value.encode("utf-8")
    except UnicodeError as exc:
        raise FileError(f"{field} must be UTF-8") from exc
    return value.replace("\r\n", "\n").replace("\r", "\n")


def _keys(obj, allowed):
    if type(obj) is not dict or set(obj) - set(allowed):
        raise FileError("unexpected fields, send one file operation at a time")


def decode(raw):
    """Decode before dispatch so that a second tool or field cannot shadow the first."""
    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise FileError("duplicate JSON key")
        return obj

    try:
        obj = json.loads(raw, object_pairs_hook=unique)
    except FileError:
        raise
    except (ValueError, RecursionError, TypeError) as exc:
        raise FileError("invalid JSON, return one complete operation") from exc
    if type(obj) is not dict:
        raise FileError("return one JSON object")
    return obj


def _replace(text, edits, limit):
    if type(edits) is not list:
        raise FileError("edits must be an array")
    for i, change in enumerate(edits, 1):
        try:
            _keys(change, ("old_string", "new_string"))
            old = _text(change.get("old_string"), "old_string")
            new = _text(change.get("new_string"), "new_string")
        except FileError as exc:
            raise FileError(f"edit {i}: {exc}") from exc
        if not old:
            raise FileError(f"edit {i}: old_string is empty, include an adjacent line")
        pos = text.find(old)
        if pos < 0:
            raise FileError(f"edit {i}: no exact match, check whitespace or Read again")
        if text.find(old, pos + 1) >= 0:
            raise FileError(f"edit {i}: ambiguous match, include more surrounding text")
        text = text[:pos] + new + text[pos + len(old):]
        if len(text.encode()) > limit:
            raise FileError(f"edit {i}: file exceeds {limit} UTF-8 bytes")
    return text


class PolicyFile:
    """One seat's candidate. A whole batch succeeds or the previous text survives."""

    def __init__(self, source="", *, name="rules.py", limit=20_000, validate=None):
        self.name, self.limit, self.validate = name, limit, validate
        self.source = _text(source, "source")
        self.previous = None

    @property
    def version(self):
        return hashlib.sha256(self.source.encode()).hexdigest()[:16]

    def apply(self, command, *, run=None):
        """A supplied validator or runner must raise on failure. Return values never install code."""
        cmd = decode(command) if isinstance(command, str) else command
        if type(cmd) is not dict or cmd.get("file", self.name) != self.name:
            raise FileError(f"only {self.name} is accessible")
        if cmd.get("version", self.version) != self.version:
            raise FileError("stale version, Read again")
        if set(cmd) == {"code"}:  # Old whole-source replies remain usable.
            cmd = {"tool": "Write", "content": cmd["code"]}
        tool = cmd.get("tool", "Edit" if "edits" in cmd else None)
        common = ("tool", "file", "version")
        if tool == "Read":
            _keys(cmd, (*common, "start_line", "end_line"))
            lines = self.source.splitlines(keepends=True)
            lo, hi = cmd.get("start_line", 1), cmd.get("end_line", max(1, len(lines)))
            if type(lo) is not int or type(hi) is not int or not 1 <= lo <= hi or lo > max(1, len(lines)):
                raise FileError("use 1-based inclusive line numbers in the current file")
            return dict(tool=tool, file=self.name, version=self.version, lines=len(lines),
                        start_line=lo, end_line=min(hi, len(lines)), content="".join(lines[lo - 1:hi]))
        if tool == "Run":
            _keys(cmd, common)
            if run is None or not self.source.strip():
                raise FileError("no runnable policy")
            return dict(tool=tool, version=self.version, result=run(self.source))
        if tool == "Edit":
            _keys(cmd, (*common, "edits"))
            candidate = _replace(self.source, cmd.get("edits"), self.limit)
        elif tool == "Write":
            _keys(cmd, (*common, "content"))
            candidate = _text(cmd.get("content"), "content")
        elif tool == "Revert":
            _keys(cmd, common)
            if self.previous is None:
                raise FileError("no previous file version")
            candidate = self.previous
        else:
            raise FileError("expected Read, Edit, Write, Run or Revert")
        if not candidate.strip() and tool != "Revert":
            raise FileError("empty file, use Write to create a policy")
        if len(candidate.encode()) > self.limit:
            raise FileError(f"file exceeds {self.limit} UTF-8 bytes")
        changed = candidate != self.source
        if changed and candidate:
            try:
                ast.parse(candidate)
            except (SyntaxError, RecursionError) as exc:
                raise FileError(f"invalid Python at line {getattr(exc, 'lineno', '?')}") from exc
            if self.validate:
                self.validate(candidate)
        if changed:
            self.previous, self.source = self.source, candidate
        return dict(tool=tool, version=self.version, changed=changed)
