"""Build the RHS Qwen handoff and its Chat Completions payloads.

Keep this module standalone so the WASM runner can use the same code without
installing SocialRSI. Running it as a script only upgrades an existing JSONL.
"""

import argparse
import json
from pathlib import Path
import re


def completion_kwargs(row: dict, *, model: str | None = None, reasoning_effort: str | None = None) -> dict:
    """Project local records to API fields, including for pre-JSON-mode packets."""
    response_format = {"type": "json_object"}
    if row.get("response_format", response_format) != response_format:
        raise ValueError("RHS Qwen requires response_format.type=json_object")

    body = {key: row[key] for key in ("model", "messages", "max_tokens")}
    if row.get("temperature") is not None:
        body["temperature"] = row["temperature"]
    body["response_format"] = response_format
    if model is not None:
        body["model"] = model
    if reasoning_effort is None:
        reasoning_effort = row.get("reasoning_effort")
    if reasoning_effort is not None:
        body["reasoning_effort"] = reasoning_effort
    return body


def _dump(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def request_row(request_id: str, prompt: str, visible: dict) -> dict:
    """Build one D/M program or R/T probability request from a public projection."""
    if not re.fullmatch(r"[DMRT]T[0-9]{3}", request_id):
        raise ValueError("Unknown RHS Qwen request ID")
    body = completion_kwargs({
        "model": "qwen4-35b-a3b",
        "temperature": 0,
        "max_tokens": 8192 if request_id[0] in "DM" else 4096,
        "messages": [
            {"role": "system", "content": prompt},
            {"role": "user", "content": _dump(visible)},
        ],
    })
    return {"id": request_id, **body}


def write_requests(rows, destination: Path) -> None:
    """Write a fresh batch, preserving IDs and keeping local metadata off the wire."""
    lines = [_dump({"id": row["id"], **completion_kwargs(row)}) for row in rows]
    with destination.open("x", encoding="utf-8", newline="\n") as stream:
        stream.write("\n".join(lines) + "\n")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Enable JSON mode in an RHS Qwen request file. No API calls.")
    parser.add_argument("source", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    with args.source.open(encoding="utf-8-sig") as source:
        write_requests((json.loads(line) for line in source), args.destination)
