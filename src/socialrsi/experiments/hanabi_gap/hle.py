"""Local HLE replay. Only focal views are passed to a decision maker."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import subprocess
import tempfile
from functools import lru_cache
from importlib.util import module_from_spec, spec_from_file_location

from socialrsi.experiments.socialexec_study import engine

COLORS = "RYGWB"


def executable(cache: Path) -> Path:
    # Reuse the project compiler on a private module copy. Do not change legacy fingerprints.
    spec = spec_from_file_location(engine.__name__, engine.__file__)
    compiler = module_from_spec(spec)
    spec.loader.exec_module(compiler)
    base = engine.SOURCE.read_text(encoding="utf-8")
    if base.count("int main()") != 1:
        raise ValueError("Check the HLE observation exporter before rebuilding")
    source = base.split("int main()")[0] + Path(__file__).with_name("replay.cpp.inc").read_text(encoding="utf-8")
    # Limit path length for MSVC when pytest runs inside a long Windows AppContainer path.
    build_key = hashlib.sha256((engine.engine_id() + source).encode()).hexdigest()
    folder = cache.resolve() / build_key[:24]
    folder.mkdir(parents=True, exist_ok=True)
    compiler.SOURCE = folder / "gap_replay.cpp"
    if not compiler.SOURCE.exists():
        with tempfile.NamedTemporaryFile(dir=folder, delete=False) as writer:
            writer.write(source.encode())
        os.replace(writer.name, compiler.SOURCE)
    if compiler.SOURCE.read_bytes() != source.encode():
        raise ValueError("HLE replay cache differs from source")
    return compiler.build(folder)


class HLE:
    """An isolated scorer process. Replay from exact deals to check every submitted move."""

    def __init__(self, cache: Path):
        self.binary = executable(cache)
        self.process = subprocess.Popen(
            [str(self.binary)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            text=True, encoding="ascii", bufsize=1,
        )
        self._cached = lru_cache(maxsize=3000)(self._exchange)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.process.stdin.close()
        try:
            self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()
        finally:
            self.process.stdout.close()

    def _exchange(self, cards: tuple[int, ...], log: tuple[str, ...]) -> str:
        if len(cards) != 50 or len(log) > 80 or not all(
            isinstance(a, str) and a.isascii() and a and not any(c.isspace() for c in a)
            for a in log
        ):
            raise ValueError("invalid replay")
        line = f"50 {len(log)} " + " ".join(map(str, cards)) + " " + " ".join(log)
        self.process.stdin.write(line + "\n")
        self.process.stdin.flush()
        reply = self.process.stdout.readline()
        if not reply:
            raise RuntimeError("HLE exited during replay")
        return reply

    def view(self, deck, log) -> dict:
        v = json.loads(self._cached(tuple(deck), tuple(log)))
        if "error" in v:
            raise ValueError(v["error"])
        return v
