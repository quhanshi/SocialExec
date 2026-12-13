"""Path validation, bounded archive extraction, and safe host snapshot helpers."""
from __future__ import annotations

import hashlib
import io
import os
from pathlib import Path
import posixpath
import tarfile
from typing import Iterable

from socialrsi.workspace.errors import WorkspaceValidationError

MAX_FILES = 512
MAX_BYTES = 16 * 1024 * 1024
MAX_FILE = 2 * 1024 * 1024
SKIP = frozenset({"__pycache__", ".pytest_cache"})
BASH_ALLOWED_EXTENSIONS = frozenset({".py", ".md", ".json", ".txt", ".sh"})
WINDOWS_RESERVED_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def truncate_text(text: str, limit: int) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    head = limit // 2
    tail = limit - head
    return text[:head] + "\n...[truncated]...\n" + text[-tail:], True


def safe_path(value: str) -> str:
    """Reject, rather than normalize away, any traversal or absolute path."""
    if not isinstance(value, str) or not value or len(value) > 512:
        raise ValueError("Expected a nonempty relative file path")
    value = value.replace("\\", "/")
    parts = value.split("/")
    if any(not p or p in (".", "..") or ":" in p or any(ord(c) < 32 for c in p) for p in parts):
        raise ValueError("Path must stay within the selected workspace")
    if any(p in SKIP for p in parts):
        raise ValueError("Cache paths are not workspace inputs")
    return value


def sanitize_workspace_rel_path(rel_path: str, allowed_extensions: Iterable[str]) -> str:
    """Validate a workspace relative path against hidden segments and extension allowlists."""
    allowed = tuple(allowed_extensions)
    raw = (rel_path or "").strip().replace("\\", "/")
    if not raw or raw.startswith("/") or ":" in raw:
        raise WorkspaceValidationError(f"Invalid relative path: {rel_path!r}")
    norm = posixpath.normpath(raw)
    if not norm or norm in {".", ".."} or norm.startswith("..") or "/../" in norm:
        raise WorkspaceValidationError(f"Invalid relative path: {rel_path!r}")
    parts = norm.split("/")
    for seg in parts:
        if not seg or seg.startswith(".") or seg == "__pycache__":
            raise WorkspaceValidationError(f"Disallowed hidden or cache path segment in {norm!r}")
    _, ext = posixpath.splitext(norm)
    if ext.lower() not in allowed:
        raise WorkspaceValidationError(
            f"Disallowed file extension for {norm!r}; allowed={list(allowed)}"
        )
    if norm == "_p13_inline_run.py":
        raise WorkspaceValidationError("Reserved internal filename `_p13_inline_run.py`")
    return norm


def validate_container_rel_path(
    rel_path: str,
    *,
    enforce_ext: bool = True,
    allowed_extensions: Iterable[str] = BASH_ALLOWED_EXTENSIONS,
) -> str:
    """Validate a relative container path under /work."""
    allowed = frozenset(allowed_extensions)
    norm = posixpath.normpath(rel_path.replace("\\", "/")).lstrip("/")
    if not norm or norm == "." or norm.startswith("..") or "/../" in norm:
        raise ValueError(f"Unsafe container relative path: {rel_path!r}")
    if enforce_ext:
        _, ext = posixpath.splitext(norm)
        if ext.lower() not in allowed:
            raise ValueError(f"Disallowed file extension for {norm!r}; allowed={sorted(allowed)}")
    return norm


def is_unsafe_windows_segment(segment: str) -> bool:
    return (
        segment.rstrip(" .") != segment
        or segment.split(".")[0].upper() in WINDOWS_RESERVED_NAMES
        or any(c in segment for c in '<>"|?*')
    )


def check_files(
    files: dict[str, bytes],
    *,
    max_files: int = MAX_FILES,
    max_bytes: int = MAX_BYTES,
    max_file: int = MAX_FILE,
) -> None:
    if len(files) > max_files or sum(map(len, files.values())) > max_bytes:
        raise ValueError("CI workspace exceeds native execution limits")
    for path, data in files.items():
        safe_path(path)
        if len(data) > max_file:
            raise ValueError("CI file exceeds native execution limit")
    # Reject ambiguous case aliases on Windows before any copy-back.
    if os.name == "nt" and len({p.casefold() for p in files}) != len(files):
        raise ValueError("Case-colliding file names")


def snapshot(
    cwd: Path | str,
    *,
    max_files: int = MAX_FILES,
    max_bytes: int = MAX_BYTES,
    max_file: int = MAX_FILE,
) -> dict[str, bytes]:
    root_path = Path(cwd).resolve(strict=True)
    files: dict[str, bytes] = {}
    total = 0
    for root, dirs, names in os.walk(root_path, followlinks=False):
        dirs[:] = [d for d in dirs if d not in SKIP and not (Path(root) / d).is_symlink()]
        for name in names:
            p = Path(root) / name
            if p.is_symlink() or not p.is_file():
                continue
            rel = safe_path(p.relative_to(root_path).as_posix())
            size = p.stat().st_size
            total += size
            if size > max_file or total > max_bytes or len(files) >= max_files:
                raise ValueError("CI workspace exceeds native execution limits")
            files[rel] = p.read_bytes()
    check_files(files, max_files=max_files, max_bytes=max_bytes, max_file=max_file)
    return files


def extract_tar(
    blob: bytes,
    *,
    max_archive_bytes: int = 64 * 1024 * 1024,
    max_files: int = MAX_FILES,
    max_bytes: int = MAX_BYTES,
    max_file: int = MAX_FILE,
) -> dict[str, bytes]:
    """Never extract an untrusted archive to host filesystem."""
    if len(blob) > max_archive_bytes:
        raise ValueError("CI output archive too large")
    out: dict[str, bytes] = {}
    total = 0
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:") as tf:
        for m in tf:
            if m.isdir():
                continue
            if not m.isreg():
                # Exclude symlinks and hardlinks rather than materializing them.
                if m.issym() or m.islnk():
                    continue
                raise ValueError("Unsupported special file in CI output")
            rel = m.name.removeprefix("./")
            if SKIP & set(rel.split("/")):
                continue
            rel = safe_path(rel)
            total += m.size
            if rel in out or m.size > max_file or total > max_bytes or len(out) >= max_files:
                raise ValueError("Duplicate or oversized CI output")
            f = tf.extractfile(m)
            if f is None:
                raise ValueError("Incomplete CI output")
            out[rel] = f.read()
    check_files(out, max_files=max_files, max_bytes=max_bytes, max_file=max_file)
    return out


def copy_back(cwd: Path | str, before: dict[str, bytes], after: dict[str, bytes]) -> None:
    root_path = Path(cwd).resolve(strict=True)
    check_files(after)
    # Validate all paths, collisions and directories before mutating any file.
    for rel in set(before) | set(after):
        p = root_path / rel
        if not p.resolve().is_relative_to(root_path) or any(
            q.is_symlink() for q in (p, *p.parents) if q != root_path and q.is_relative_to(root_path)
        ):
            raise ValueError("Unsafe host copy-back path")
        if os.name == "nt" and any(is_unsafe_windows_segment(x) for x in rel.split("/")):
            raise ValueError("Unsupported Windows file name")
    # Fail closed on file/directory replacements rather than partially applying.
    for rel in after:
        p = root_path / rel
        if p.is_dir() or any(q.is_file() for q in p.parents if q != root_path and q.is_relative_to(root_path)):
            raise ValueError("Unsupported file/directory replacement")
    for rel, data in after.items():
        if before.get(rel) != data:
            p = root_path / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
    for rel in before.keys() - after.keys():
        (root_path / rel).unlink(missing_ok=True)
