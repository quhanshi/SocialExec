"""Run the pinned CI harness's Python and pytest callbacks in fresh Docker sandboxes.

Same input files, arguments and explicit environment as upstream. Changes to the
official workspace are copied back as bounded regular files. No private workspace
or provider credentials enter these containers. No local execution fallback.
"""
from __future__ import annotations

from contextlib import nullcontext
from dataclasses import replace
import io
import os
from pathlib import Path
import shlex
import subprocess
import tarfile
import time

from socialrsi.phase3.docker_bash import IsolatedDockerSandbox
from socialrsi.phase13.config import FROZEN_BUDGET
from socialrsi.phase13.workspace import DockerPythonExecutor
from socialrsi.runtime.ci_dual_workspace import safe_path
from socialrsi.runtime.accounting import activity, diagnostic_error

MAX_FILES = 512
MAX_BYTES = 16*1024*1024
MAX_FILE = 2*1024*1024
SKIP = {"__pycache__", ".pytest_cache"}


def check_files(files):
    if len(files) > MAX_FILES or sum(map(len,files.values())) > MAX_BYTES:
        raise ValueError("CI workspace exceeds native execution limits")
    for path, data in files.items():
        safe_path(path)
        if len(data) > MAX_FILE:
            raise ValueError("CI file exceeds native execution limit")
    # Reject ambiguous case aliases on Windows before any copy-back.
    if os.name == "nt" and len({p.casefold() for p in files}) != len(files):
        raise ValueError("Case-colliding file names")


def snapshot(cwd):
    cwd = Path(cwd).resolve(strict=True)
    files = {}
    total = 0
    for root, dirs, names in os.walk(cwd, followlinks=False):
        dirs[:] = [d for d in dirs if d not in SKIP and not (Path(root)/d).is_symlink()]
        for name in names:
            p = Path(root)/name
            if p.is_symlink() or not p.is_file():
                continue
            rel = safe_path(p.relative_to(cwd).as_posix())
            size = p.stat().st_size
            total += size
            if size > MAX_FILE or total > MAX_BYTES or len(files) >= MAX_FILES:
                raise ValueError("CI workspace exceeds native execution limits")
            files[rel] = p.read_bytes()
    check_files(files)
    return files


def extract_tar(blob):
    """Never extract an untrusted archive to host filesystem."""
    if len(blob) > 64*1024*1024:
        raise ValueError("CI output archive too large")
    out, total = {}, 0
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:") as tf:
        for m in tf:
            if m.isdir():
                continue
            if not m.isreg():
                # As upstream Inspect's regular-file walk, exclude symlinks.
                if m.issym() or m.islnk():
                    continue
                raise ValueError("Unsupported special file in CI output")
            rel = m.name.removeprefix("./")
            if SKIP & set(rel.split("/")):
                continue
            rel = safe_path(rel)
            total += m.size
            if rel in out or m.size > MAX_FILE or total > MAX_BYTES or len(out) >= MAX_FILES:
                raise ValueError("Duplicate or oversized CI output")
            f = tf.extractfile(m)
            if f is None:
                raise ValueError("Incomplete CI output")
            out[rel] = f.read()
    check_files(out)
    return out


def copy_back(cwd, before, after):
    cwd = Path(cwd).resolve(strict=True)
    check_files(after)
    # Validate all paths, collisions and directories before mutating any file.
    for rel in set(before) | set(after):
        p = cwd / rel
        if not p.resolve().is_relative_to(cwd) or any(q.is_symlink() for q in (p,*p.parents) if q != cwd and q.is_relative_to(cwd)):
            raise ValueError("Unsafe host copy-back path")
        if os.name == "nt" and any(x.rstrip(" .") != x or x.split(".")[0].upper() in
            {"CON","PRN","AUX","NUL",*(f"COM{i}" for i in range(1,10)),*(f"LPT{i}" for i in range(1,10))}
            or any(c in x for c in '<>"|?*') for x in rel.split("/")):
            raise ValueError("Unsupported Windows file name")
    # Fail closed on file/directory replacements rather than accidentally
    # deleting unrelated files or partially applying a structural change.
    for rel in after:
        p = cwd / rel
        if p.is_dir() or any(q.is_file() for q in p.parents if q != cwd and q.is_relative_to(cwd)):
            raise ValueError("Unsupported file/directory replacement")
    for rel, data in after.items():
        if before.get(rel) != data:
            p = cwd/rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(data)
    for rel in before.keys()-after.keys():
        (cwd/rel).unlink(missing_ok=True)


class SandboxInfrastructureError(RuntimeError):
    """A paid episode cannot be safely scored; require an explicit retry after diagnosis."""
    nonretryable = True


class NativeDockerRunner:
    def __init__(self, image, semaphore=None):
        self.image, self.semaphore = image, semaphore
        self.runs, self.infrastructure_errors = [], []

    @activity("native_docker")
    def python_run(self, cwd, args, env, timeout_s):
        started = time.monotonic()
        try:
            before = snapshot(cwd)
        except Exception as exc:
            self.infrastructure_errors.append(diagnostic_error(exc))
            raise RuntimeError("Native CI snapshot failed") from exc
        # INHERIT refers only to the container, not the host or API environment.
        inherited = {"PATH":"/usr/local/bin:/usr/bin:/bin", "HOME":"/work",
                     "LANG":"C.UTF-8", "LC_ALL":"C.UTF-8"}
        mapped = {k: inherited.get(k,"") if v is None else "/work" if v == "{dir}" else v
                  for k,v in env.items()}
        if any(not isinstance(k,str) or "=" in k or not isinstance(v,str) for k,v in mapped.items()):
            raise ValueError("Invalid CI subprocess environment")
        # Keep the official import semantics (no Python -I here).
        command = shlex.join(["env","-i", *[f"{k}={v}" for k,v in mapped.items()],
                              "/usr/local/bin/python", *["/work" if a=="{dir}" else "/dev/null" if a=="{devnull}" else a for a in args]])
        sandbox = IsolatedDockerSandbox(image=self.image, name_prefix="socialexec_ci",
                   cpus="1.0", memory="768m", pids_limit=64,
                   work_tmpfs_mb=64, tmp_tmpfs_mb=32, default_timeout_s=timeout_s,
                   max_output_chars=40000)
        try:
            with self.semaphore if self.semaphore is not None else nullcontext():
                try:
                    sandbox.start()
                    DockerPythonExecutor(replace(FROZEN_BUDGET,docker_image=self.image))._inject_raw_tar(sandbox,before)
                    result = sandbox.exec_bash(command,timeout_s=timeout_s,max_output_chars=40000)
                    if result.sandbox_error:
                        raise RuntimeError("Native CI sandbox execution failed: "+str(result.error_message or result.stderr)[:2000])
                    p = subprocess.run(["docker","exec","-u","1000:1000",sandbox.container_name,
                                        "tar","-cf","-","-C","/work","."],
                                       capture_output=True,timeout=30,check=True)
                    after = extract_tar(p.stdout)
                finally:
                    if not sandbox.cleanup():
                        raise RuntimeError("Could not verify native CI container cleanup")
            copy_back(cwd,before,after)
            self.runs.append({"returncode":None if result.timed_out else result.exit_code,
                              "elapsed_s":round(time.monotonic()-started,3),
                              "changed":sorted(k for k,v in after.items() if before.get(k)!=v),
                              "deleted":sorted(before.keys()-after.keys())})
            if result.timed_out:
                return None,"",""
            return result.exit_code,result.stdout,result.stderr
        except Exception as exc:
            self.infrastructure_errors.append(diagnostic_error(exc))
            raise RuntimeError("Native CI Docker infrastructure failed: "+diagnostic_error(exc)) from exc

    def __call__(self,cwd,targets,exitfirst,noconftest,timeout_s):
        from collab_intel.harness.sandbox import pytest_args
        args = pytest_args("{dir}",targets,exitfirst=exitfirst,noconftest=noconftest,devnull="{devnull}")
        with activity("native_tests"):
            rc,out,err = self.python_run(cwd,["-m","pytest",*args],
                {"PATH":None,"PYTHONDONTWRITEBYTECODE":"1","HOME":"{dir}"},timeout_s)
        return rc,(out+err)[-20000:]
