"""Boundary shared by the protocols. Only Prompt.messages() goes on the wire."""

from __future__ import annotations

import csv
import hashlib
import json
import math
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from statistics import fmean
from typing import Protocol

from socialrsi.env import DEEPSEEK_FLASH

ROOT = Path.cwd()
STUDY = ROOT / ".cache/socialexec-study-v1.1"
MODEL = DEEPSEEK_FLASH
EFFORT = "low"
MAX_TOKENS = 32768
MAX_CALLS = 5
MAX_TOOLS = 3
CONCURRENCY = 16


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":"))


def digest(obj):
    return hashlib.sha256(encode(obj).encode()).hexdigest()


def file_digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))


def csv_rows(path):
    with Path(path).open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream))


def require(test, message):
    if not test:
        raise ValueError(message)


def probability(value):
    return type(value) in (int, float) and 0 <= value <= 1 and math.isfinite(value)


def words(value):
    return isinstance(value, str) and bool(value.strip())


def mean(values):
    data = list(values)
    return fmean(data) if data else None


def ratio(n, d):
    return {"n": n, "d": d, "value": n / d if d else None}


@dataclass(frozen=True)
class Prompt:
    kind: str
    instruction: str
    facts: dict

    def messages(self):
        return [
            {"role": "system", "content": self.instruction + " Return only one JSON object."},
            {"role": "user", "content": encode(self.facts)},
        ]


class Ask(Protocol):
    """step is a local idempotency key. An invalid answer is missing, never an action."""

    def __call__(
        self, step: str, prompt: Prompt, valid: Callable[[dict], bool], *, turn: int = 0
    ) -> dict | None: ...


def errors(records):
    """Only call on forecasts matched to already observed outcomes."""
    rows = [
        {
            "k": r["k"],
            "error": round(r["p1"] - r["actual"], 8),
            "square": round((r["p1"] - r["actual"]) ** 2, 8),
        }
        for r in records
    ]
    recent = rows[-4:]
    return {
        "differences": rows,
        "last_four": {
            "count": len(recent),
            "mean_error": mean(r["error"] for r in recent),
            "brier": mean(r["square"] for r in recent),
        },
    }
