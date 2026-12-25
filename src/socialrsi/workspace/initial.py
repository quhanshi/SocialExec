"""Portable SocialExec initial workspaces. Generated Python is opaque data on the host."""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path

from .paths import digest
from .shell_backend import ShellFiles

FORMAT = "socialexec.initial.v1"
TEMPLATE = Path(__file__).with_name("shell_lib") / "starter"
EDITABLE = ("strategy.py", "signals.py", "checks.py", "GUIDE.md")
FILES = ("auto.py", *EDITABLE)


def starter():
    return {p: (TEMPLATE / p).read_text(encoding="utf-8") for p in FILES}


def _hash(benchmark, files):
    payload = json.dumps([FORMAT, benchmark, files], sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return digest(payload.encode("utf-8"))


@dataclass(frozen=True)
class InitialWorkspace:
    """Only checked UTF-8 source files cross the boundary into a new seat."""
    benchmark: str
    sha256: str
    _blobs: tuple[tuple[str, bytes], ...]

    @classmethod
    def build(cls, benchmark: str, files: dict[str, str]) -> InitialWorkspace:
        if benchmark not in ("ct", "rhs", "hanabi"):
            raise ValueError("Unsupported initial workspace task")
        if not isinstance(files, dict) or set(files) != set(FILES):
            raise ValueError("Unexpected workspace paths or missing files")
        if files["auto.py"] != starter()["auto.py"]:
            raise ValueError("The generic entry point changed")
        blobs = []
        for name in FILES:
            text = files[name]
            if not isinstance(text, str) or not text.strip() or "\x00" in text or len(text.encode()) > 96 * 1024:
                raise ValueError(f"Invalid initial workspace file: {name}")
            blobs.append((name, text.encode("utf-8")))
        return cls(benchmark, _hash(benchmark, files), tuple(blobs))

    @classmethod
    def read(cls, path, benchmark: str) -> InitialWorkspace:
        obj = json.loads(Path(path).read_bytes())
        if not isinstance(obj, dict) or obj.get("format") != FORMAT or obj.get("benchmark") != benchmark:
            raise ValueError("Initial workspace format or task mismatch")
        result = cls.build(benchmark, obj.get("files"))
        if result.sha256 != obj.get("sha256"):
            raise ValueError("Initial workspace hash mismatch")
        return result

    def export(self):
        return {"format": FORMAT, "benchmark": self.benchmark, "sha256": self.sha256,
                "files": {k: v.decode("utf-8") for k, v in self._blobs}}

    def checkout(self, benchmark: str) -> ShellFiles:
        if self.benchmark != benchmark or self.build(benchmark, self.export()["files"]) != self:
            raise ValueError("Initial workspace contents or task changed")
        return ShellFiles(self._blobs)


def bind_hanabi(files, library):
    """Adapt a v1 template in its guest. Keep strategy, signals and original snapshot intact."""
    from . import hanabi_faces

    # Only auto.py is a project-owned, byte-checked entry point. Never patch model-authored code.
    call = b"    move, evidence = strategy.advise(w.c, w.moves, memory)"
    seed = b'    random.seed(json.dumps(w.c, sort_keys=True, separators=(",", ":")))'
    launcher = files["auto.py"]
    if launcher.count(call) != 1 or launcher.count(seed) != 1:
        raise ValueError("Unrecognized v1 advisor launcher")
    library["w/hanabi_faces.py"] = Path(hanabi_faces.__file__).read_bytes().replace(b"\r\n", b"\n")
    files["auto.py"] = launcher.replace(seed, b"""    # v1 strategy.advise uses HLE indices. Other workspace code sees face ranks.
    from w.hanabi_faces import to_faces, to_indices
    c, moves = w.c, w.moves
    faces = c.get("rank_base") == 1
    if faces:
        c, moves = to_indices(c), to_indices(moves)
        c.pop("rank_base")
    random.seed(json.dumps(c, sort_keys=True, separators=(",", ":")))""").replace(
        call, b"""    move, evidence = strategy.advise(c, moves, memory)
    if faces:
        move = to_faces(move)
        # The comparison advisor returns structured actions alongside free-form evidence.
        if isinstance(evidence, dict) and "prefer_alternative" in evidence:
            evidence = {k: to_faces(v) if k in ("prior", "alternative") else v
                        for k, v in evidence.items()}""")
