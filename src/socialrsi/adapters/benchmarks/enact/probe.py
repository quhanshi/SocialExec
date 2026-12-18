"""Level 1 WSL & Habitat dependency probe for EnactToM (read-only, no API keys sent to WSL)."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
from typing import Any

from socialrsi.experiments.resources import ROOT

UPSTREAM_CODE_DIR = ROOT / "external" / "EnactTom"
DATASET_DIR = ROOT / "external" / "enact_tom_300_public"
ASSETS_DIR = ROOT / "external" / "enact_tom_assets"
UPSTREAM_CODE_COMMIT = "093c4a11b622c8f0b50070e51ae9461b2b1db2f8"
DATASET_COMMIT = "d3c61ab96cfa6e2fd88ed9b3da34b9c3a2c36"
DEFAULT_WSL_DISTRO = "Ubuntu-22.04"
DEFAULT_CONDA_ENV = "enacttom-habitat"


def windows_to_wsl_path(path: Path) -> str:
    """Convert a Windows Path (e.g. D:\\Work\\5\\SocialRSI) to WSL /mnt/d/... format."""
    resolved = str(path.resolve())
    if len(resolved) >= 2 and resolved[1] == ":":
        drive = resolved[0].lower()
        rest = resolved[2:].replace("\\", "/").lstrip("/")
        return f"/mnt/{drive}/{rest}"
    return resolved.replace("\\", "/")


def wsl_setup_command(distro: str = DEFAULT_WSL_DISTRO, conda_env: str = DEFAULT_CONDA_ENV) -> str:
    """Return a single copy-pasteable WSL Ubuntu command to install Habitat-Sim 0.3.3 + assets."""
    repo_wsl = windows_to_wsl_path(UPSTREAM_CODE_DIR)
    assets_wsl = windows_to_wsl_path(ASSETS_DIR)
    return (
        f'wsl -d {distro} -- bash -lc "'
        f'set -e; '
        f'mkdir -p {assets_wsl}/data && '
        f'([ -d $HOME/miniforge3 ] || (curl -fsSL https://github.com/conda-forge/miniforge/releases/latest/download/Miniforge3-Linux-x86_64.sh -o /tmp/miniforge.sh && bash /tmp/miniforge.sh -b -p $HOME/miniforge3)); '
        f'source $HOME/miniforge3/etc/profile.d/conda.sh; '
        f'(conda env list | grep -q {conda_env} || conda create -n {conda_env} python=3.9.2 cmake=3.14.0 -y); '
        f'conda activate {conda_env}; '
        f'conda install pytorch==2.4.1 torchvision==0.19.1 torchaudio==2.4.1 pytorch-cuda=12.4 \\"mkl<2025\\" \\"intel-openmp<2025\\" -c pytorch -c nvidia -y; '
        f'conda install habitat-sim=0.3.3 withbullet headless -c conda-forge -c aihabitat -y; '
        f'HABITAT_LAB_COMMIT=094d6be2f9d057e4781a68ae792132895fd4d3d0; '
        f'python -m pip install \\"git+https://github.com/facebookresearch/habitat-lab.git@${{HABITAT_LAB_COMMIT}}#subdirectory=habitat-lab\\"; '
        f'python -m pip install \\"git+https://github.com/facebookresearch/habitat-lab.git@${{HABITAT_LAB_COMMIT}}#subdirectory=habitat-baselines\\"; '
        f'python -m pip install pillow==10.4.0 numpy-quaternion==2023.0.4 matplotlib==3.6.3 opencv-python==4.10.0.82 openai==2.24.0 pandas pytest unified-planning==1.3.0 up-fast-downward==0.5.2; '
        f'python -m pip install -e {repo_wsl} --no-deps; '
        f'ln -sfn {assets_wsl}/data {repo_wsl}/data; '
        f'python -m habitat_sim.utils.datasets_download --uids rearrange_task_assets hab_spot_arm hab3-episodes --data-path {assets_wsl}/data --no-replace --no-prune; '
        f'git lfs install; '
        f'([ -d {assets_wsl}/data/objects_ovmm ] || git clone https://huggingface.co/datasets/ai-habitat/OVMM_objects {assets_wsl}/data/objects_ovmm --recursive); '
        f'git -C {assets_wsl}/data/objects_ovmm lfs pull; '
        f'mkdir -p {assets_wsl}/data/versioned_data; '
        f'([ -d {assets_wsl}/data/versioned_data/hssd-hab ] || git clone -b partnr https://huggingface.co/datasets/hssd/hssd-hab {assets_wsl}/data/versioned_data/hssd-hab); '
        f'git -C {assets_wsl}/data/versioned_data/hssd-hab lfs pull; '
        f'ln -sfn versioned_data/hssd-hab {assets_wsl}/data/hssd-hab; '
        f'mkdir -p {assets_wsl}/data/datasets/enacttom_episodes/v0_0; '
        f'curl -fsSL -o {assets_wsl}/data/datasets/enacttom_episodes/v0_0/train_2k.json.gz https://huggingface.co/datasets/ai-habitat/partnr_episodes/resolve/main/v0_0/train_2k.json.gz"'
    )


def _sanitized_win_env() -> dict[str, str]:
    """Strip any model/provider API keys before invoking WSL."""
    blocked_tokens = ("KEY", "SECRET", "TOKEN", "PASSWORD", "CREDENTIAL", "AUTH")
    clean: dict[str, str] = {"WSL_UTF8": "1"}
    for k, v in os.environ.items():
        ku = k.upper()
        if any(tok in ku for tok in blocked_tokens):
            continue
        clean[k] = v
    return clean


def probe_enact_environment(
    *,
    distro: str = DEFAULT_WSL_DISTRO,
    conda_env: str = DEFAULT_CONDA_ENV,
    timeout_s: float = 20.0,
) -> dict[str, Any]:
    """Probe Windows host checkouts + WSL Habitat runtime and assets cleanly."""
    code_ok = (UPSTREAM_CODE_DIR / "enacttom" / "__init__.py").is_file()
    dataset_manifest = DATASET_DIR / "manifest.json"
    dataset_std = DATASET_DIR / "standard.jsonl"
    dataset_ok = dataset_manifest.is_file() and dataset_std.is_file()

    asset_roots = [ASSETS_DIR / "data", UPSTREAM_CODE_DIR / "data"]
    asset_checks = {
        "hssd_scene_config": any((r / "hssd-hab" / "hssd-hab-partnr.scene_dataset_config.json").is_file() for r in asset_roots),
        "objects_ovmm": any((r / "objects_ovmm" / "train_val" / "hssd" / "configs" / "objects").is_dir() for r in asset_roots),
        "spot_urdf": any((r / "robots" / "hab_spot_arm" / "urdf" / "hab_spot_arm.urdf").is_file() for r in asset_roots),
        "partnr_episodes": any((r / "datasets" / "enacttom_episodes" / "v0_0" / "train_2k.json.gz").is_file() for r in asset_roots),
    }

    wsl_probe: dict[str, Any] = {
        "wsl_reachable": False,
        "distro": distro,
        "python3": None,
        "conda_bin": None,
        "conda_env_exists": False,
        "env_python": None,
        "habitat_sim": None,
        "habitat_llm": None,
        "gpu": None,
        "error": None,
    }

    probe_py = r"""
import json, os, shutil, subprocess
out = {
    "python3": shutil.which("python3"),
    "git_lfs": bool(shutil.which("git-lfs")),
    "conda_bin": None,
    "conda_env_exists": False,
    "env_python": None,
    "habitat_sim": None,
    "habitat_llm": None,
    "gpu": None,
}
for cand in [
    shutil.which("mamba"),
    shutil.which("conda"),
    os.path.expanduser("~/miniforge3/bin/conda"),
    os.path.expanduser("~/miniconda3/bin/conda"),
    "/opt/conda/bin/conda",
]:
    if cand and os.path.exists(cand):
        out["conda_bin"] = cand
        break
env_py_cands = [
    os.path.expanduser(f"~/miniforge3/envs/__ENV__/bin/python"),
    os.path.expanduser(f"~/miniconda3/envs/__ENV__/bin/python"),
    f"/opt/conda/envs/__ENV__/bin/python",
]
for ep in env_py_cands:
    if os.path.exists(ep):
        out["conda_env_exists"] = True
        out["env_python"] = ep
        break
target_py = out["env_python"] or "python3"
for mod_key in ("habitat_sim", "habitat_llm"):
    try:
        r = subprocess.run([target_py, "-c", f"import {mod_key}; print(getattr({mod_key}, '__version__', 'installed'))"], capture_output=True, text=True, timeout=8)
        if r.returncode == 0:
            out[mod_key] = r.stdout.strip() or "installed"
    except Exception:
        pass
try:
    g = subprocess.run(["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader"], capture_output=True, text=True, timeout=5)
    if g.returncode == 0 and g.stdout.strip():
        out["gpu"] = g.stdout.strip().splitlines()[0]
except Exception:
    pass
print(json.dumps(out))
""".replace("__ENV__", conda_env)

    try:
        res = subprocess.run(
            ["wsl", "-d", distro, "--", "python3", "-c", probe_py],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=_sanitized_win_env(),
            timeout=timeout_s,
        )
        if res.returncode == 0 and res.stdout.strip():
            parsed = json.loads(res.stdout.strip().splitlines()[-1])
            wsl_probe.update(parsed)
            wsl_probe["wsl_reachable"] = True
        else:
            wsl_probe["error"] = (res.stderr or res.stdout or f"wsl exit {res.returncode}").strip()
    except Exception as exc:
        wsl_probe["error"] = str(exc)

    missing_items: list[str] = []
    if not code_ok:
        missing_items.append(f"upstream code missing at {UPSTREAM_CODE_DIR}")
    if not dataset_ok:
        missing_items.append(f"dataset missing at {DATASET_DIR}")
    if not wsl_probe["wsl_reachable"]:
        missing_items.append(f"WSL distro {distro!r} unreachable: {wsl_probe.get('error')}")
    else:
        if not wsl_probe.get("conda_bin"):
            missing_items.append("conda/mamba inside WSL")
        if not wsl_probe.get("conda_env_exists"):
            missing_items.append(f"conda env {conda_env!r} (Python 3.9.2) inside WSL")
        if not wsl_probe.get("habitat_sim"):
            missing_items.append("habitat-sim==0.3.3 (headless) inside WSL")
        if not wsl_probe.get("habitat_llm"):
            missing_items.append("habitat-lab / habitat-llm (commit 094d6be) inside WSL")
    for asset_key, present in asset_checks.items():
        if not present:
            missing_items.append(f"asset:{asset_key}")

    level1_ready = bool(code_ok and dataset_ok)
    level2_ready = bool(
        level1_ready
        and wsl_probe["wsl_reachable"]
        and wsl_probe.get("conda_env_exists")
        and wsl_probe.get("habitat_sim")
        and wsl_probe.get("habitat_llm")
        and all(asset_checks.values())
    )
    return {
        "benchmark": "enact",
        "level1_ready": level1_ready,
        "level2_ready": level2_ready,
        "upstream_code_commit": UPSTREAM_CODE_COMMIT,
        "dataset_commit": DATASET_COMMIT,
        "code_present": code_ok,
        "dataset_present": dataset_ok,
        "wsl": wsl_probe,
        "assets": asset_checks,
        "missing_items": missing_items,
        "recovery_command_wsl": wsl_setup_command(distro=distro, conda_env=conda_env),
    }


__all__ = [
    "ASSETS_DIR",
    "DATASET_COMMIT",
    "DATASET_DIR",
    "DEFAULT_CONDA_ENV",
    "DEFAULT_WSL_DISTRO",
    "UPSTREAM_CODE_COMMIT",
    "UPSTREAM_CODE_DIR",
    "probe_enact_environment",
    "windows_to_wsl_path",
    "wsl_setup_command",
]
