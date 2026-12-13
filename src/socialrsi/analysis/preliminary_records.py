"""Select result rows by experiment schema, not merely by JSONL extension."""
from pathlib import Path
from typing import Any

from socialrsi.runtime.storage import read_jsonl


def _matches(kind: str, row: dict[str, Any]) -> bool:
    if kind == "static":
        parsed = row.get("parsed") or row
        return bool(row.get("task")) and isinstance(parsed, dict) and "is_correct" in parsed
    if kind == "interactive":
        return (
            ("hands" in row and "summary_metrics" in row)
            or ("state_id" in row and "parsed" in row)
            or ("scenario_id" in row and "final_alloc" in row)
            or (row.get("task") in ("negotiation", "poker") and isinstance(row.get("score"), dict))
            or ("scenario_id" in row and isinstance(row.get("agreed"), bool))
        )
    group = row.get("group") or row.get("arm")
    if not group or not isinstance(row.get("pass"), bool) or row.get("error") is not None:
        return False
    if kind == "tool_access":
        return "use_stirrup_bash" in row
    if kind == "memory":
        return group in ("G1_fixed_bash", "G1_with_memory") and any(
            key in row for key in ("enable_memory", "memory_enabled", "extra_memory_chars_total")
        )
    raise ValueError(f"Unknown preliminary result kind: {kind}")


def result_rows(path: Path, kind: str):
    if not path.exists():
        raise FileNotFoundError(path)
    files = sorted(path.rglob("*.jsonl")) if path.is_dir() else [path]
    rows = []
    count = ignored = 0
    for file in files:
        if file.suffix.lower() != ".jsonl":
            raise ValueError(f"Expected a JSONL results file: {file}")
        before = len(rows)
        for row in read_jsonl(file):
            if isinstance(row, dict) and _matches(kind, row):
                rows.append(row)
            else:
                ignored += 1
        count += int(len(rows) > before)
    if not rows:
        raise ValueError(f"No {kind} results in {path}")
    return rows, {"result_files": count, "ignored_records": ignored}
