"""Run the pinned CI harness's Python and pytest callbacks in fresh Docker sandboxes.

Same input files, arguments and explicit environment as upstream. Changes to the
official workspace are copied back as bounded regular files. No private workspace
or provider credentials enter these containers. No local execution fallback.
"""
from __future__ import annotations

from contextlib import nullcontext
from pathlib import Path
import shlex
import subprocess
import sys
import time

from socialrsi.archive import repo_path
from socialrsi.adapters.benchmarks.ci.loader import ROOT
from socialrsi.runtime.accounting import activity, diagnostic_error
from socialrsi.workspace.errors import SandboxInfrastructureError
from socialrsi.workspace.paths import (
    MAX_BYTES,
    MAX_FILE,
    MAX_FILES,
    SKIP,
    check_files,
    copy_back,
    extract_tar,
    safe_path,
    snapshot,
)
from socialrsi.workspace.sandbox import IsolatedDockerSandbox, inject_raw_tar

IMAGE = "socialexec-ci:py312"
LOCAL_BASE_IMAGE = "socialrsi-bash:py312"
OFFICIAL_BASE_IMAGE = (
    "python:3.12.14-slim-bookworm@sha256:392307d22300de8b5986851a12d9176dfc0fc073e65bf6523ebd7dcbeb23564e"
)


def image_id(image: str = IMAGE) -> str:
    return subprocess.check_output(
        ["docker", "image", "inspect", image, "--format", "{{.Id}}"], text=True, timeout=20
    ).strip()


def local_image_id(image: str) -> str | None:
    result = subprocess.run(
        ["docker", "image", "inspect", image, "--format", "{{.Id}}"],
        capture_output=True,
        text=True,
        timeout=20,
    )
    return result.stdout.strip() if result.returncode == 0 else None


def build_image(
    root: Path = ROOT,
    *,
    base_image: str | None = None,
    pip_index_url: str | None = None,
    docker_context: Path | None = None,
) -> dict:
    # Prefer the already-built local base image. No registry pull is needed
    # when Docker's local image store has the requested base image.
    base = base_image or (LOCAL_BASE_IMAGE if local_image_id(LOCAL_BASE_IMAGE) else OFFICIAL_BASE_IMAGE)
    before = local_image_id(base)
    print(f"CI sandbox base: {base} ({'local' if before else 'registry required'})", file=sys.stderr, flush=True)
    ctx_dir = docker_context
    if ctx_dir is None:
        canonical = Path(root) / "resources" / "docker" / "ci_sandbox_v1"
        ctx_dir = canonical if (canonical / "Dockerfile").is_file() else (repo_path(Path(root), "phase17") / "docker")
    cmd = ["docker", "build", "--pull=false", "--build-arg", f"BASE_IMAGE={base}"]
    if pip_index_url:
        cmd += ["--build-arg", f"PIP_INDEX_URL={pip_index_url}"]
    cmd += ["-t", IMAGE, str(ctx_dir)]
    subprocess.run(cmd, check=True)
    return {
        "image": IMAGE,
        "id": image_id(),
        "base_image": base,
        "base_image_id": local_image_id(base),
        "reused_local_base": bool(before),
    }


class NativeDockerRunner:
    def __init__(self, image: str, semaphore=None):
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
        inherited = {
            "PATH": "/usr/local/bin:/usr/bin:/bin",
            "HOME": "/work",
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
        }
        mapped = {
            k: inherited.get(k, "") if v is None else "/work" if v == "{dir}" else v
            for k, v in env.items()
        }
        if any(not isinstance(k, str) or "=" in k or not isinstance(v, str) for k, v in mapped.items()):
            raise ValueError("Invalid CI subprocess environment")
        # Keep the official import semantics (no Python -I here).
        command = shlex.join(
            [
                "env",
                "-i",
                *[f"{k}={v}" for k, v in mapped.items()],
                "/usr/local/bin/python",
                *["/work" if a == "{dir}" else "/dev/null" if a == "{devnull}" else a for a in args],
            ]
        )
        sandbox = IsolatedDockerSandbox(
            image=self.image,
            name_prefix="socialexec_ci",
            cpus="1.0",
            memory="768m",
            pids_limit=64,
            work_tmpfs_mb=64,
            tmp_tmpfs_mb=32,
            default_timeout_s=timeout_s,
            max_output_chars=40000,
        )
        try:
            with self.semaphore if self.semaphore is not None else nullcontext():
                try:
                    sandbox.start()
                    inject_raw_tar(sandbox, before)
                    result = sandbox.exec_bash(command, timeout_s=timeout_s, max_output_chars=40000)
                    if result.sandbox_error:
                        raise RuntimeError(
                            "Native CI sandbox execution failed: " + str(result.error_message or result.stderr)[:2000]
                        )
                    p = subprocess.run(
                        ["docker", "exec", "-u", "1000:1000", sandbox.container_name, "tar", "-cf", "-", "-C", "/work", "."],
                        capture_output=True,
                        timeout=30,
                        check=True,
                    )
                    after = extract_tar(p.stdout)
                finally:
                    if not sandbox.cleanup():
                        raise RuntimeError("Could not verify native CI container cleanup")
            copy_back(cwd, before, after)
            self.runs.append(
                {
                    "returncode": None if result.timed_out else result.exit_code,
                    "elapsed_s": round(time.monotonic() - started, 3),
                    "changed": sorted(k for k, v in after.items() if before.get(k) != v),
                    "deleted": sorted(before.keys() - after.keys()),
                }
            )
            if result.timed_out:
                return None, "", ""
            return result.exit_code, result.stdout, result.stderr
        except Exception as exc:
            self.infrastructure_errors.append(diagnostic_error(exc))
            raise RuntimeError("Native CI Docker infrastructure failed: " + diagnostic_error(exc)) from exc

    def __call__(self, cwd, targets, exitfirst, noconftest, timeout_s):
        from collab_intel.harness.sandbox import pytest_args

        args = pytest_args("{dir}", targets, exitfirst=exitfirst, noconftest=noconftest, devnull="{devnull}")
        with activity("native_tests"):
            rc, out, err = self.python_run(
                cwd,
                ["-m", "pytest", *args],
                {"PATH": None, "PYTHONDONTWRITEBYTECODE": "1", "HOME": "{dir}"},
                timeout_s,
            )
        return rc, (out + err)[-20000:]


__all__ = [
    "IMAGE",
    "LOCAL_BASE_IMAGE",
    "MAX_BYTES",
    "MAX_FILE",
    "MAX_FILES",
    "NativeDockerRunner",
    "OFFICIAL_BASE_IMAGE",
    "SKIP",
    "SandboxInfrastructureError",
    "build_image",
    "check_files",
    "copy_back",
    "extract_tar",
    "image_id",
    "local_image_id",
    "safe_path",
    "snapshot",
]
