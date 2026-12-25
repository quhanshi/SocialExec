"""Run the repository's HLE worker against a local build of the pinned upstream tree."""
from __future__ import annotations

import hashlib
import importlib.metadata
import os
from pathlib import Path
import platform
import subprocess
import sys
import tempfile

from socialrsi.experiments.resources import ROOT

WORKER = ROOT / "resources/docker/hle_54e7959/hle_worker.py"
PACKAGE = "hanabi_learning_environment"
SOURCE = ROOT / "external/hanabi-learning-environment" / PACKAGE
# SHA-256 of the headers, sources and Python modules from 54e7959, in sorted path order.
SOURCE_DIGEST = "3845b8c739184d6143c433237862ecbb04f0cac069c415c09b5ef2d142a95f62"
BINDING = "libpyhanabi.so"


def _sources(root: Path) -> dict[str, bytes]:
    names = ["__init__.py", "pyhanabi.py", "rl_env.py", "agents/__init__.py",
             "agents/simple_agent.py", "pyhanabi.h", "pyhanabi.cc"]
    if not (root / "hanabi_lib").is_dir():
        raise RuntimeError(f"HLE 54e7959 sources missing at {root}")
    names.extend(p.relative_to(root).as_posix() for p in (root / "hanabi_lib").iterdir()
                 if p.suffix in (".h", ".cc"))
    files = {n: (root / n).read_bytes().replace(b"\r\n", b"\n") for n in sorted(names)}
    digest = hashlib.sha256()
    for name, data in files.items():
        digest.update(name.encode() + b"\0" + data + b"\0")
    if digest.hexdigest() != SOURCE_DIGEST:
        raise RuntimeError("HLE source differs from 54e7959. Restore the pinned upstream files.")
    return files


def package_dir() -> Path:
    return ROOT / ".cache/socialrsi-linux" / f"hle-{platform.machine()}-{SOURCE_DIGEST[:16]}" / PACKAGE


def _validate(root: Path) -> str:
    _sources(root)
    actual = hashlib.sha256((root / BINDING).read_bytes()).hexdigest()
    if (root / "build.sha256").read_text(encoding="ascii").strip() != actual:
        raise RuntimeError("Linux HLE binary differs from the prepared build")
    return actual


def prepare() -> Path:
    """Build locally and publish a complete cache directory in one rename. No network access."""
    if sys.platform != "linux":
        raise RuntimeError("Linux HLE must be built on Linux")
    dest = package_dir()
    if not dest.exists():
        files = _sources(SOURCE)
        dest.parent.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=dest.parent.parent) as tmp:
            root = Path(tmp) / PACKAGE
            for name, data in files.items():
                path = root / name
                path.parent.mkdir(exist_ok=True, parents=True)
                path.write_bytes(data)
            subprocess.run(["g++", "-std=c++17", "-O2", "-fPIC", "-shared", "-Ihanabi_lib",
                            *(p for p in files if p.endswith(".cc")), "-o", BINDING],
                           cwd=root, check=True, timeout=240)
            digest = hashlib.sha256((root / BINDING).read_bytes()).hexdigest()
            (root / "build.sha256").write_text(digest, encoding="ascii")
            dest.parent.mkdir(exist_ok=True)
            try:
                root.rename(dest)
            except OSError:
                if not dest.exists():  # Another concurrent prepare may have published first.
                    raise
    _validate(dest)
    return dest


def identity() -> str:
    root = package_dir()
    if not root.exists():
        raise RuntimeError("Linux HLE is not built. Run python -m socialrsi.adapters.benchmarks.hanabi.linux_hle")
    versions = [importlib.metadata.version(p) for p in ("cffi", "numpy")]
    parts = [SOURCE_DIGEST, _validate(root), sys.version, *versions]
    return "linux-hle:" + hashlib.sha256("\n".join(parts).encode() + WORKER.read_bytes()).hexdigest()


def launch():
    """The trusted environment receives actions only, never policy code or gateway variables."""
    identity()
    root = package_dir().parent
    cmd = [sys.executable, "-I", "-B", "-u", "-c",
           "import runpy, sys; sys.path.insert(0, sys.argv[1]); runpy.run_path(sys.argv[2], run_name='__main__')",
           str(root), str(WORKER)]
    return subprocess.Popen(cmd, cwd=root, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.PIPE, text=True, encoding="utf-8", bufsize=1,
                            env={"LANG": "C.UTF-8", "PATH": os.defpath, "OPENBLAS_NUM_THREADS": "1",
                                 "MKL_NUM_THREADS": "1", "OMP_NUM_THREADS": "1"})


if __name__ == "__main__":
    print(prepare())
    print(identity())
