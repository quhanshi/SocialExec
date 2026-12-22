"""Private state and bounded receipts for the unified SocialExec workspace."""
from __future__ import annotations

import json
import re

from .paths import digest
from .shell_backend import guest_path

PROTOCOL = "socialexec_workspace_v1"
AUTO = "auto.py"
RUN_CHECK = "python auto.py"
MAX_REMINDER = 800
COMPACT_PREVIEW = 900
PREVIEW = 2000
EXCERPT = 1600
SCHEDULED_PREVIEW = 1280  # The shared tool loop admits 1400 characters.
MIN_PREVIEW_CHARS = 256
MAX_PREVIEW_CHARS = 4096


def valid_preview_chars(value):
    return type(value) is int and MIN_PREVIEW_CHARS <= value <= MAX_PREVIEW_CHARS


def archive(moves, views, current):
    """Store a history column once only when every view has that exact public prefix."""
    fields = [k for k, value in current.items() if moves and isinstance(value, list)
              and len(value) == len(moves) and json.dumps(value) == json.dumps(moves)
              and all(json.dumps(before.get(k)) == json.dumps(moves[:start]) for before, start in views)]
    if not fields:
        return {"moves": moves, "views": views}
    compact = [({k: v for k, v in before.items() if k not in fields}, start) for before, start in views]
    return {"moves": moves, "views": compact, "history_fields": fields}


def check_ready(files, audit):
    """The last approved version survives checkpoint replay via the normal audit."""
    return (AUTO in files and bool(audit)
            and audit[-1].get("armed_sha256") == digest(files[AUTO]))


def _complete(entry):
    return entry["exit_code"] == 0 and not (entry["warning"] or entry["timed_out"] or entry["truncated"])


def repeated_read(args, this_turn, *, default_preview=None):
    """Only elide literal reads of immutable inputs already shown in this conversation."""
    if not isinstance(args, dict) or not isinstance(args.get("command"), str):
        return None
    requested = args.get("preview_chars", default_preview)
    if set(args) != {"command"} and (
            default_preview is None or set(args) != {"command", "preview_chars"} or not valid_preview_chars(requested)):
        return None
    cmd = args["command"].strip()
    if not re.fullmatch(r"(?:cat|head|tail) (?:context\.json|trials\.json|events\.jsonl|"
                        r"history\.json|task\.md|transcript\.txt)", cmd):
        return None
    for row in this_turn:
        if row["command"].strip() != cmd or not _complete(row) or row["stderr"]:
            continue
        # A wider retry can reveal data omitted from an earlier receipt.
        if (default_preview is not None and row.get("preview_clipped")
                and requested > row.get("preview_limit", default_preview)):
            continue
        return row["call"]
    return None


def track_check(files, audit, *, scheduled):
    """Only a successful manual save or explicit test can arm a new version."""
    entry = audit[-1]
    if scheduled:
        entry["scheduled_check"] = True
    if AUTO not in files:
        return "auto.py disabled." if AUTO in entry["deleted"] else ""
    changed = AUTO in entry["changed"]
    tested = entry["command"].strip() in (RUN_CHECK, "python3 auto.py")
    if not (changed or tested):
        if len(audit) > 1 and audit[-2].get("armed_sha256") == digest(files[AUTO]):
            entry["armed_sha256"] = audit[-2]["armed_sha256"]
        return ""
    if _complete(entry) and not (tested and changed):
        entry["armed_sha256"] = digest(files[AUTO])
        return "" if scheduled else "auto.py enabled."
    return "auto.py paused. Fix and run python auto.py."


def _purpose(source):
    for line in source[:512].decode("utf-8", "replace").splitlines():
        line = line.strip()
        if not line or line.startswith("#!"):
            continue
        if line.startswith(("#", '"""', "'''")):
            return " ".join(line.strip("#'\" ").split())[:64]
        break
    return ""


def _status(path, audit):
    for entry in reversed(audit):
        if entry.get("script") == path:
            status = "ok" if _complete(entry) else ("incomplete" if entry["exit_code"] == 0 else "failed")
            return f"t{entry['round']} {status}"
        if path in entry["changed"]:
            break
    return "untested"


def reminder(files, audit, *, versioned=False):
    """Only prior annotations and script metadata. Never paste an old result into fresh evidence."""
    data = {}
    if AUTO in files:
        data["auto"] = "enabled" if check_ready(files, audit) else "paused"
        if versioned:
            data["version"] = digest(files[AUTO])[:8]
    raw = files.get(".notes.json", b"")
    if raw:
        try:
            obj = json.loads(raw) if len(raw) <= 4096 else None
            if isinstance(obj, dict):
                for k in ("hypothesis", "fact", "question"):
                    if isinstance(obj.get(k), str) and obj[k].strip():
                        data[k] = " ".join(obj[k].split())[:160]
        except (ValueError, RecursionError):
            pass
        if versioned:
            updated = next((e["round"] for e in reversed(audit) if ".notes.json" in e["changed"]), None)
            if updated is not None:
                data["notes_changed_t"] = updated
    scripts = {guest_path(k): v for k, v in files.items() if k.endswith((".py", ".sh"))}
    if scripts:
        names = sorted((p for p in scripts if re.fullmatch(r"[\w./-]{1,64}", p, re.ASCII)),
                       key=lambda p: (p != AUTO, p))
        data["scripts"] = {}
        for p in names[:4]:
            status = _status(p, audit)
            if versioned and status == "untested":
                status = "run unconfirmed"
            data["scripts"][p] = " ".join(filter(None, (status, _purpose(scripts[p]))))
        if len(scripts) > len(data["scripts"]):
            data["more"] = len(scripts) - len(data["scripts"])
    if not data:
        return ""
    # Escape control characters and isolated surrogates in untrusted private files.
    def render():
        return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode("utf-8", "replace").decode()

    while len(text := render()) > MAX_REMINDER:
        if len(data.get("scripts", {})) > 1:
            data["scripts"].popitem()
            data["more"] = data.get("more", 0) + 1
        else:
            longest = max(("hypothesis", "fact", "question"), key=lambda k: len(data.get(k, "")))
            data[longest] = data[longest][:len(data[longest]) // 2] + "…"
    return text


def _excerpt(text, limit, stream, *, explicit=False):
    if len(text) <= limit:
        return text
    if explicit and limit < 128:
        # Small explicit previews can leave very little space after diagnostics.
        marker = f"… (_runs/last.{stream}) …"
        if limit <= len(marker):
            return "…" if limit > 0 else ""
        room = limit - len(marker)
        head = room // (4 if stream == "err" else 2)
        return text[:head] + marker + text[-(room - head):]
    # Keep the end of a traceback and the final calculation. Prefer complete lines.
    head = limit // (4 if stream == "err" else 2)
    tail = limit - head - 64
    end = text.rfind("\n", head // 2, head)
    start = text.find("\n", len(text) - tail, len(text) - tail // 2)
    left = end if end >= 0 else head
    right = start + 1 if start >= 0 else len(text) - tail
    return f"{text[:left]}\n… {right-left} chars omitted (_runs/last.{stream}) …\n{text[right:]}"


def receipt(entry, notice, *, compact=False):
    """Bound the new observation once. Leave earlier messages and reasoning intact."""
    limit = SCHEDULED_PREVIEW if entry.get("scheduled_check") else PREVIEW
    if compact and not entry.get("scheduled_check") and _complete(entry) and not entry["stderr"]:
        # Bound verbose new stdout once. Keep earlier tool messages cacheable.
        limit = COMPACT_PREVIEW
    requested = entry.get("preview_chars")
    if entry.get("scheduled_check") or entry.get("forecast") or entry.get("trial_forecast"):
        requested = None
    if requested is not None:
        limit = requested
    if "preview_chars" in entry:
        entry["preview_limit"] = limit
        # Preserve the exact receipt settings for offline counterfactual rendering.
        entry["preview_notice"] = notice
        entry["preview_compact"] = compact
    out, err = entry["stdout"].strip(), entry["stderr"].strip()
    header = "\n".join(x for x in (
        f"exit={entry['exit_code']}", entry["warning"], notice,
        "Output cap reached. Redirect to a file." if entry["truncated"] else "",
    ) if x)
    explicit = requested is not None
    available = limit - len(header) - 10
    if explicit and available <= 0:
        entry["preview_clipped"] = bool(out or err or len(header) > limit)
        return header if len(header) <= limit else header[:limit - 1] + "…"
    # An explicit budget also overrides the default excerpt size.
    if not explicit and len(out) + len(err) > available:
        available = min(available, EXCERPT)
    errors = min(len(err), max(available // 2, available - len(out)))
    output = available - errors
    entry["preview_clipped"] = len(out) > output or len(err) > errors
    return "\n".join(x for x in (
        header, _excerpt(out, output, "out", explicit=explicit),
        "stderr: " + _excerpt(err, errors, "err", explicit=explicit) if err and (errors or not explicit) else "",
    ) if x)


def compact_closing(events):
    """Only shorten older Bash commands on tool-free closing. Preserve outputs and latest code."""
    result = []
    for i, event in enumerate(events):
        command = event["args"].get("command")
        if event["name"] == "bash" and i < len(events)-1 and isinstance(command, str) and len(command) > 320:
            shortened = command[:128] + "\n… earlier command shortened …\n" + command[-128:]
            event = {**event, "args": {**event["args"], "command": shortened}}
        result.append(event)
    return result
