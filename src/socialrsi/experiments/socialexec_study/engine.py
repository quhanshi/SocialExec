"""Build the small observation exporter against the local, unmodified HLE."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

from .common import ROOT, STUDY, csv_rows, digest, file_digest, require

LIB = ROOT / "external/hanabi-learning-environment/hanabi_learning_environment/hanabi_lib"
SOURCE = Path(__file__).with_name("views.cpp")


def sources():
    return [SOURCE] + sorted(p for p in LIB.glob("*.cc") if p.name != "canonical_encoders.cc")


def engine_id():
    require((LIB / "hanabi_state.cc").exists(), f"Missing HLE source in {LIB}")
    return digest({p.name: file_digest(p) for p in sources() + sorted(LIB.glob("*.h"))})


def build(folder):
    folder.mkdir(exist_ok=True, parents=True)
    binary = folder / ("views.exe" if os.name == "nt" else "views")
    if binary.is_file():
        return binary
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        target = Path(tmp).resolve() / binary.name
        env = os.environ.copy()
        files = [str(p.resolve()) for p in sources()]
        if os.name == "nt":
            # Use an active Developer PowerShell or find the installed MSVC/SDK.
            if not shutil.which("cl.exe"):
                vs = Path(os.environ["ProgramFiles"]) / "Microsoft Visual Studio"
                kit = Path(os.environ["ProgramFiles(x86)"]) / "Windows Kits/10"
                bin_dirs = sorted(vs.glob("*/*/VC/Tools/MSVC/*/bin/Hostx64/x64/cl.exe"))
                versions = sorted(
                    p.name
                    for p in (kit / "Include").glob("*")
                    if (p / "ucrt").is_dir() and (kit / "Lib" / p.name / "um/x64").is_dir()
                )
                require(bin_dirs and versions, "Run from Developer PowerShell with MSVC and Windows SDK")
                vc, version = bin_dirs[-1].parents[3], versions[-1]
                env["PATH"] = os.pathsep.join(
                    [str(bin_dirs[-1].parent), str(kit / "bin" / version / "x64"), env["PATH"]]
                )
                env["INCLUDE"] = os.pathsep.join(
                    [str(vc / "include")]
                    + [str(kit / "Include" / version / d) for d in ("ucrt", "um", "shared")]
                )
                env["LIB"] = os.pathsep.join(
                    [str(vc / "lib/x64")] + [str(kit / "Lib" / version / d / "x64") for d in ("ucrt", "um")]
                )
            compiler = shutil.which("cl.exe", path=env["PATH"])
            require(compiler, "cl.exe missing")
            cmd = [
                compiler,
                "/nologo",
                "/std:c++17",
                "/EHsc",
                "/utf-8",
                "/W1",
                f"/I{LIB}",
                *files,
                f"/Fe:{target}",
            ]
        else:
            cmd = [env.get("CXX", "c++"), "-std=c++17", f"-I{LIB}", *files, "-o", str(target)]
        proc = subprocess.run(cmd, cwd=tmp, env=env, capture_output=True, timeout=180)
        if proc.returncode:
            raise RuntimeError((proc.stdout + proc.stderr).decode(errors="replace")[-3000:])
        target.replace(binary)
    return binary


def cases(folder=STUDY, cache=ROOT / ".cache/socialexec-study-build"):
    raw = (folder / "scorer_only/hanabi_inputs.txt").read_text(encoding="ascii")
    checks = csv_rows(folder / "hanabi_checks.csv")
    export = subprocess.run(
        [str(build(cache / engine_id()))],
        input=raw,
        text=True,
        encoding="ascii",
        capture_output=True,
        timeout=30,
        check=True,
    )
    require(len(checks) == len({c["case"] for c in checks}) == 24, "Hanabi case count")
    for line, output, check in zip(raw.splitlines(), export.stdout.splitlines(), checks, strict=True):
        name, seat, delay, target, discard, *_ = line.split()
        before, a, a_scores, b, b_scores = json.loads(output)
        require(
            name == check["case"]
            and f"P{seat}" == check["seat"]
            and (2 + 2 * int(delay)) == int(check["intervening_moves"])
            and int(int(discard) < int(target)) == int(check["slot_shift"])
            and a["legal"] == b["legal"]
            and len(a["legal"]) == int(check["legal_moves_per_branch"])
            and a["information"] == b["information"] == int(check["information_tokens"])
            and a["life"] == b["life"] == 3,
            f"unbalanced HLE fixture {name}",
        )
        require(
            a["history"][:-1] == b["history"][:-1]
            and a["history"][: len(before["history"])] == before["history"],
            "different common history",
        )
        yield dict(
            case=name,
            target=int(target),
            before=before,
            branches=[
                dict(view=view, feedback=dict(zip(view["legal"], outcomes, strict=True)))
                for view, outcomes in ((a, a_scores), (b, b_scores))
            ],
        )
