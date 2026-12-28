"""Create and verify a self-contained Phase 15 source and results ZIP."""

from __future__ import annotations

import argparse
import ast
import hashlib
from importlib.util import resolve_name
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT / "src"))
from socialrsi.archive import repo_path

CI = Path("external/collaborative-intelligence")
P13 = Path("docs/archive/phase13/runs/p13_r1")
P14 = Path("docs/archive/phase14/runs/p14_r3")
SOURCE_CATEGORIES = ("audit", "data", "scripts", "verification/engine_traces", "verification/pilot")
RUN_FIELDS = ("freeze.json", "adjudication.json", "request_owners.json", "summary.json", "summary_recomputed.json", "preview.json")
RUN_CATEGORIES = ("rendered", "requests", "telemetry", "units")
PHASE_FILES = {".json", ".jsonl", ".md", ".py", ".tex", ".pdf", ".txt", ".yaml", ".yml", ".csv", ".toml"}
SCENARIO_FILES = {".json", ".yaml", ".yml", ".md", ".txt", ".csv", ".py", ".sh", ".toml"}
EXCLUDED_PARTS = {".git", ".agents", ".codex", ".aws", ".venv", ".cache", ".pytest_cache", "__pycache__"}
KEY_VALUE = re.compile(rb'(?i)"(?:api_key|access_token|client_secret|authorization|password)"\s*:\s*"(?:Bearer\s+)?[A-Za-z0-9_.-]{16,}"')
PEM_KEY = re.compile(rb"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----")


def read_json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def package_files(root: Path, extra_runs: tuple[str, ...]) -> dict[str, Path]:
    files = {}

    def add(relative: Path | str, *, required: bool = True) -> None:
        supplied = Path(relative)
        full = repo_path(root, supplied).resolve()
        if not full.is_relative_to(root) or supplied.is_absolute():
            raise ValueError(f"Package path must stay in the workspace: {relative}")
        if any(part.lower() in EXCLUDED_PARTS or part.startswith(".") for part in supplied.parts):
            raise ValueError(f"Package path outside file allowlist: {relative}")
        if full.is_file():
            files[full.relative_to(root).as_posix()] = full
        elif required:
            raise FileNotFoundError(full)

    def add_type(directory: Path, suffixes: set[str], names: tuple[str, ...] = ()) -> None:
        for file in (root / directory).rglob("*"):
            relative = file.relative_to(root)
            if any(part.startswith(".") or part in EXCLUDED_PARTS for part in relative.parts):
                continue
            if file.is_symlink():
                continue
            if file.is_file() and (file.suffix in suffixes or file.name in names):
                add(relative)

    for base in ("README.md", "pyproject.toml", "uv.lock"):
        add(base)
    for category in SOURCE_CATEGORIES:
        add_type(Path("docs/archive/phase15") / category, PHASE_FILES)
    for path in (root / "docs/archive/phase15/verification").glob("*"):
        if path.is_file() and path.suffix in PHASE_FILES:
            add(path.relative_to(root))
    add_type(Path("tests/phase15"), {".py"})
    for path in (root / "docs/archive/phase15").glob("*"):
        if path.is_file() and path.suffix in PHASE_FILES:
            add(path.relative_to(root))
    for run in ("offline_preview", "offline_mock_verified", "development_diagnostic_v1", "development_diagnostic_rescore_v1", "fixed_replay_v1",
                "conditional_pilot_v1", *extra_runs):
        if not re.fullmatch(r"[A-Za-z0-9_-]+", run):
            raise ValueError(f"Run name is invalid: {run}")
        location = Path("docs/archive/phase15/runs") / run
        for filename in RUN_FIELDS:
            add(location / filename, required=False)
        for category in RUN_CATEGORIES:
            add_type(location / category, {".json", ".jsonl"})

    for run in (P13, P14):
        for name in ("frozen_manifest.json", "episodes.jsonl", "run_meta.json"):
            add(run / name)
        manifest = read_json(root / run / "frozen_manifest.json")
        for entry in manifest["conditions"]:
            scenario = repo_path(root, entry["rel_path"]).relative_to(root)
            if (root / scenario).is_dir():
                add(scenario / "episode.yaml")
                add_type(scenario, SCENARIO_FILES, ("LICENSE", "Dockerfile"))
            else:
                add(scenario)
        if "skills" in manifest:
            for metadata in manifest["skills"].values():
                add(metadata["path"])
        else:
            add(manifest["skill_path"])
    for name in ("replay_ablation.json", "phase14_analysis.json", "PHASE14_FINAL_REPORT.md", "scheduler_telemetry_all88.json"):
        add(P14 / name)
    add_type(P14 / "usage", {".jsonl"})
    for run in ("p14_r1", "p14_r2"):
        add(Path("docs/archive/phase14/runs") / run / "episodes.jsonl", required=False)

    replay_sources = read_json(root / "docs/archive/phase15/data/snapshots.json")["snapshots"]
    for snapshot in replay_sources:
        add(snapshot["source_path"])
    for line in (root / P14 / "episodes.jsonl").read_text(encoding="utf-8-sig").splitlines():
        row = json.loads(line)
        if row["run_id"] == "p14_r3":
            add(row["transcript_path"])
    preflight = root / "docs/archive/phase15/verification/pilot_primary_preflight.json"
    if preflight.is_file():
        scenario_ids = {
            name for row in read_json(preflight)["rows"] for name in [row["candidate"], *row["declared_source_family"]]
        }
        for scenario in (root / CI / "benchmark/scenarios").glob("*/*"):
            if scenario.name in scenario_ids:
                add_type(scenario.relative_to(root), SCENARIO_FILES, ("LICENSE", "Dockerfile"))
    for name in ("LICENSE", "LICENSE-DATA", "README.md", "pyproject.toml"):
        add(CI / name)
    add_type(CI / "src", {".py", ".yml", ".yaml"}, ("Dockerfile",))

    sources = Path("src/socialrsi")
    add_type(sources / "phase15", {".py"})
    meta = read_json(root / P14 / "run_meta.json")
    for relative in meta["fingerprints"]:
        add(relative, required=False)
    _local_import_closure(root, files, add)
    return files


def _local_import_closure(root: Path, files: dict, add) -> None:
    pending = [name for name in files if name.startswith("src/socialrsi/") and name.endswith(".py")]
    scanned = set()
    while pending:
        name = pending.pop()
        if name in scanned:
            continue
        scanned.add(name)
        parent = ".".join(Path(name).parts[1:-1])
        candidates = {parent}
        for node in ast.walk(ast.parse(files[name].read_text(encoding="utf-8-sig"))):
            if isinstance(node, ast.Import):
                candidates.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                module = node.module or ""
                if node.level:
                    module = resolve_name("." * node.level + module, parent)
                candidates.add(module)
                candidates.update(f"{module}.{alias.name}" for alias in node.names)
        for module in candidates:
            parts = module.split(".")
            if parts[0] != "socialrsi":
                continue
            leaf = Path("src", *parts)
            candidates = [leaf.with_suffix(".py"), *(Path("src", *parts[:index], "__init__.py") for index in range(1, len(parts) + 1))]
            for path in candidates:
                relative = path.as_posix()
                if (root / path).is_file() and relative not in files:
                    add(path)
                    pending.append(relative)


def _put(archive: ZipFile, name: str, data: bytes) -> None:
    entry = ZipInfo(name, date_time=(2026, 12, 9, 0, 0, 0))
    entry.compress_type = ZIP_DEFLATED
    archive.writestr(entry, data, compresslevel=6)


def build(root: Path, output: Path, extra_runs: tuple[str, ...] = ()) -> dict:
    files = package_files(root, extra_runs)
    checksums = {}
    output.parent.mkdir(parents=True, exist_ok=True)
    for name, source in files.items():
        if source.suffix in {".json", ".jsonl", ".md", ".txt", ".yaml", ".yml", ".csv"}:
            data = source.read_bytes()
            if KEY_VALUE.search(data) or PEM_KEY.search(data):
                raise ValueError(f"Credential-shaped field found in selected artifact: {name}")
    with ZipFile(output, "w") as archive:
        for name, source in sorted(files.items()):
            data = source.read_bytes()
            _put(archive, name, data)
            checksums[name] = hashlib.sha256(data).hexdigest()
        _put(archive, "PACKAGE_SHA256.json", (json.dumps(checksums, indent=2, ensure_ascii=False) + "\n").encode())
    return {"zip": str(output), "files": len(files) + 1, "sha256": hashlib.sha256(output.read_bytes()).hexdigest()}


def verify(output: Path) -> dict:
    """Extract into a fresh directory and use the current Python dependency environment."""
    with tempfile.TemporaryDirectory(prefix="socialrsi_p15_") as temporary, ZipFile(output) as archive:
        root = Path(temporary)
        checksums = json.loads(archive.read("PACKAGE_SHA256.json"))
        for name, fingerprint in checksums.items():
            if hashlib.sha256(archive.read(name)).hexdigest() != fingerprint:
                raise ValueError(f"Invalid packaged hash: {name}")
        archive.extractall(root)
        env = {
            key: value for key, value in os.environ.items()
            if not re.search(r"API_KEY|TOKEN|SECRET|PASSWORD|^PYTHON", key, re.I)
        }
        env.update(PYTHONPATH=str(root / "src"), PYTHONUTF8="1", PYTHONDONTWRITEBYTECODE="1")
        checks = (
            ("audit", "-m", "socialrsi.phase15.audit", "--root", str(root)),
            ("snapshots", "-m", "socialrsi.phase15.sources", "--root", str(root)),
            ("preview", "docs/archive/phase15/scripts/run_replay.py", "preview", "--output", str(root / "_clean_preview")),
            ("pilot_preview", "docs/archive/phase15/scripts/run_pilot.py", "preview", "--output", str(root / "_clean_pilot")),
            ("tests", "-m", "pytest", "-p", "no:cacheprovider", "--basetemp", str(root / "_test_tmp"),
             "-q", "tests/phase15"),
        )
        outputs = {}
        for key, *command in checks:
            completed = subprocess.run(
                [sys.executable, *command], cwd=root, env=env, capture_output=True, encoding="utf-8",
                check=False,
            )
            if completed.returncode:
                raise RuntimeError(f"{key}: {completed.stdout}\n{completed.stderr}")
            outputs[key] = completed.stdout.strip()
        previews = sorted((root / "_clean_preview" / "rendered").glob("*.json"))
        if len(previews) != 20:
            raise ValueError(f"Expected 20 re-rendered snapshots, got {len(previews)}")
        outputs["preview_count"] = len(previews)
        pilot = read_json(root / "_clean_pilot/preview.json")
        if pilot["planned"] != len(pilot["plan"]["tasks"]) or pilot["planned"] > 45:
            raise ValueError("Invalid conditional pilot preview task count")
        outputs["pilot_preview_count"] = pilot["planned"]
        feedback_path = root / "docs/archive/phase15/audit/live_feedback_audit.json"
        if feedback_path.is_file():
            fresh_feedback = root / "_clean_feedback_audit.json"
            audit_check = subprocess.run(
                [sys.executable, "-m", "socialrsi.phase15.feedback_audit", "--output", str(fresh_feedback)],
                cwd=root, env=env, capture_output=True, encoding="utf-8", check=False,
            )
            if audit_check.returncode or read_json(fresh_feedback) != read_json(feedback_path):
                raise RuntimeError(f"Independent feedback audit differs: {audit_check.stderr}")
            outputs["live_feedback_audit"] = read_json(fresh_feedback)["summary"]
        outputs["recomputed_runs"] = []
        for name in ("offline_mock_verified", "development_diagnostic_v1", "development_diagnostic_rescore_v1"):
            run = root / "docs/archive/phase15/runs" / name
            report_path = run / "summary_recomputed.json"
            if not report_path.is_file():
                continue
            expected = read_json(report_path)
            replay_check = subprocess.run(
                [sys.executable, "-m", "socialrsi.phase15.analysis_pairs", "--run", str(run)],
                cwd=root, env=env, capture_output=True, encoding="utf-8", check=False,
            )
            if replay_check.returncode or read_json(report_path) != expected:
                raise RuntimeError(f"{name} independent paired recomputation differs: {replay_check.stderr}")
            outputs["recomputed_runs"].append(name)
        outputs["python_version"] = sys.version.split()[0]
        return outputs


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--output", type=Path, default=ROOT / "deliverables/SocialRSI_Phase15.zip")
    parser.add_argument("--include-run", action="append", default=[])
    parser.add_argument("--verify", action="store_true")
    args = parser.parse_args()
    result = build(args.root.resolve(), args.output, tuple(args.include_run))
    if args.verify:
        result["clean_directory"] = verify(args.output)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
