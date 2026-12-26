"""A fixed, opt-in panel from screen. No official/test openings or generated worlds."""
import hashlib
import json
from pathlib import Path
import subprocess

from socialrsi.workspace import hanabi_faces, linux_sandbox
from socialrsi.runtime import reasoning
from socialrsi.experiments.socialexec_study import design

HERE = Path(__file__).resolve().parent
WORKERS = 16
MODEL = "deepseek-v4.1-flash-1214"
IMAGE = "socialexec-ci:py312"
IMAGES = {IMAGE: "13b17740058fba4900bcf2207822cc87f9bc14123887bf6b5b28c0ca56313e66",
          "socialexec-hle:54e7959": "e2b3859bc70d3f05ca57a5b17c09301dbf100eb11a2fd5d381931ac348b394b7"}
PANEL = {
    "ct": (1, 2, 3, 4, 15, 17, 20, 22, 25, 28, 30, 31),
    "hanabi": (5, 6, 7, 8, 33, 34, 35, 36, 37, 38, 39, 40),
    "rhs": (9, 10, 11, 12, 41, 42, 43, 44, 45, 46, 47, 48),
}


def require(ok, msg):
    if not ok:
        raise RuntimeError(msg)


def dump(obj):
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False, sort_keys=True, allow_nan=False)


def sha(data):
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode()).hexdigest()


def jobs():
    available = {j.scenario:j for j in design.games("screen") if j.arm == "Program"}
    selected = []
    for i in range(12):
        for b, ids in PANEL.items():
            j = available[f"D{ids[i]:02d}"]
            require(j.data.benchmark == b and j.spec["split"] == "screen", "panel mismatch")
            selected.append(j)
    require(len({j.spec["pair_key"] for j in selected}) == 36, "duplicate job")
    return selected


def check_images(*, benchmarks=("ct", "rhs", "hanabi")):
    require(benchmarks and set(benchmarks) <= PANEL.keys(), "unknown workspace benchmark")
    if linux_sandbox.enabled():
        linux_sandbox.check_python()
        if "hanabi" in benchmarks:
            from socialrsi.adapters.benchmarks.hanabi.linux_hle import identity
            identity()
        if "rhs" in benchmarks:
            from socialrsi.adapters.benchmarks.rhs.tomsup_bridge import tomsup_env_ready
            ok, version = tomsup_env_ready()
            require(ok, version)
        return
    images = IMAGES if "hanabi" in benchmarks else {IMAGE: IMAGES[IMAGE]}
    ids = subprocess.check_output(["docker", "image", "inspect", *images, "--format", "{{.Id}}"],
                                  timeout=20, text=True).splitlines()
    require(ids == ["sha256:" + digest for digest in images.values()], "Docker image drift")


def fingerprint(items):
    items = list(items)
    images = IMAGES
    if linux_sandbox.enabled():
        images = {"backend": linux_sandbox.backend(), "guest": linux_sandbox.identity()}
        if any(j.data.benchmark == "hanabi" for j in items):
            from socialrsi.adapters.benchmarks.hanabi.linux_hle import identity
            images["environment"] = identity()
        if any(j.data.benchmark == "rhs" for j in items):
            from socialrsi.adapters.benchmarks.rhs.tomsup_bridge import linux_identity
            images["tomsup"] = linux_identity()
    files = {p.relative_to(HERE).as_posix(): sha(p.read_bytes())
             for p in HERE.rglob("*.py") if p.name not in ("report.py", "test_loop.py")}
    for module in (hanabi_faces, reasoning):
        files[module.__name__] = sha(Path(module.__file__).read_bytes())
    return dict(protocol="socialexec_loop_screen_02", hanabi_ranks=hanabi_faces.SCHEMA,
                model=MODEL, concurrency=WORKERS,
                max_usd=5, images=images, source=files, jobs=[j.spec for j in items])
