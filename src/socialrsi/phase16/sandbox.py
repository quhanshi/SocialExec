"""Ship an allowlisted, immutable library image and bridge successful guest calls."""
from __future__ import annotations

from copy import deepcopy
import hashlib
import json
import posixpath
from pathlib import Path
import subprocess
import tempfile
from typing import Any

from socialrsi.phase13.workspace import (DockerPythonExecutor, DockerSandboxUnavailableError,
                                          Phase13Workspace, WorkspaceValidationError)
from socialrsi.phase14.config import FROZEN_BUDGET
from socialrsi.phase14.counterfactual_sim import CounterfactualSimulator
from socialrsi.phase16.library.session import CONTEXT, JOURNAL, MAX_EVENTS, MAX_JOURNAL_BYTES, export_context

SRC = Path(__file__).resolve().parents[2]
PHASE14 = ("state_ledger.py", "constraint_solver.py", "draft_checker.py", "counterfactual_sim.py")
INLINE = "_p13_inline_run.py"
IMAGE_LABEL = "org.socialexec.phase16.library.sha256"
OPERATIONS = {"state_update", "simulate_branches"} | {"state_query", "solve_options", "check_draft"}


def bundle_files() -> dict[str, bytes]:
    """Use the same actual Phase 14 source files as the native tools, no data or secrets."""
    out = {"socialrsi/__init__.py": b"", "socialrsi/phase14/__init__.py": b""}
    out.update({f"socialrsi/phase14/{f}": (SRC / "socialrsi/phase14" / f).read_bytes() for f in PHASE14})
    folder = SRC / "socialrsi/phase16/library"
    out.update({f"socialexec_library/{f}": (folder / f).read_bytes() for f in ("__init__.py", "session.py")})
    out.update({f: (folder / f).read_bytes() for f in ("README.md", "guide.md")})
    return out


def fingerprint_bundle() -> str:
    entries = {p: hashlib.sha256(b).hexdigest() for p, b in bundle_files().items()}
    return hashlib.sha256(json.dumps(entries, sort_keys=True).encode("utf-8")).hexdigest()


def inspect_image(image: str) -> dict:
    try:
        p = subprocess.run(["docker", "image", "inspect", image], capture_output=True, text=True,
                           check=True, timeout=20)
        return json.loads(p.stdout)[0]
    except (OSError, subprocess.SubprocessError, ValueError, IndexError) as exc:
        raise DockerSandboxUnavailableError(f"Required local image {image!r} unavailable: {exc}") from exc


def image_name() -> str:
    return "socialexec-phase16:" + fingerprint_bundle()[:20]


def build_library_image() -> str:
    # Pin a locally available base, and build from an allowlisted temporary context.
    base = inspect_image(FROZEN_BUDGET.docker_image)
    base_id = base["Id"]
    if not base_id.startswith("sha256:"):
        raise ValueError("Docker did not return an immutable base ID")
    with tempfile.TemporaryDirectory(prefix="phase16-build-") as d:
        folder = Path(d)
        for rel, data in bundle_files().items():
            dest = folder / "library" / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
        # Use the same local base tag as the legacy sandbox, then verify it did not move.
        (folder / "Dockerfile").write_text(
            f"FROM {FROZEN_BUDGET.docker_image}\n"
            f'LABEL {IMAGE_LABEL}="{fingerprint_bundle()}"\n'
            "COPY library/ /opt/socialexec/library/\n", encoding="utf-8")
        subprocess.run(["docker", "build", "--pull=false", "--network=none", "-t", image_name(), str(folder)],
                       check=True, timeout=180)
    if inspect_image(FROZEN_BUDGET.docker_image)["Id"] != base_id:
        raise DockerSandboxUnavailableError("Base tag changed during build; rerun before using this image")
    return image_name()


def require_library_image() -> str:
    info = inspect_image(image_name())
    if (info.get("Config", {}).get("Labels") or {}).get(IMAGE_LABEL) != fingerprint_bundle():
        raise DockerSandboxUnavailableError("Phase 16 library image does not match the checkout; run build-image")
    return info["Id"]


def _reserved(path: str) -> bool:
    first = posixpath.normpath(path.strip().replace("\\", "/")).lstrip("/").split("/", 1)[0]
    return first.startswith("_phase16_") or first == INLINE


class Phase16DockerExecutor(DockerPythonExecutor):
    def _check_ready(self):
        try:
            inspect_image(self.budget.docker_image)
        except DockerSandboxUnavailableError as exc:
            return {"ready": False, "reason": str(exc)}
        return {"ready": True}

    def _extraction_policy(self, path):
        if path == JOURNAL:
            return "auxiliary"
        return "skip" if _reserved(path) else "workspace"


class LibraryExecutor:
    """No guest bytes are executed on the host; the journal carries bounded, validated data only."""
    def __init__(self, docker: DockerPythonExecutor, driver: Any, *, with_library: bool):
        self.docker = docker
        self.driver = driver
        self.with_library = with_library

    def _commit(self, blob: bytes) -> dict:
        if len(blob) > MAX_JOURNAL_BYTES:
            raise ValueError("oversized library journal")
        journal = json.loads(blob, parse_constant=lambda x: (_ for _ in ()).throw(ValueError(x)))
        events = journal["events"]
        cache = journal["cache"]
        if not isinstance(cache, dict) or not isinstance(events, list) or len(events) > MAX_EVENTS:
            raise ValueError("invalid library journal")
        # Replay state and hypothesis edits against the true visible ledger. Never accept a
        # guest-provided replacement ledger, message, role, turn count, or raw scenario.
        ledger, simulator = deepcopy(self.driver.ledger), deepcopy(self.driver.simulator)
        counts: dict[str, int] = {}
        replayed: dict[str, int] = {}
        for e in events:
            name = e["name"]
            if name not in OPERATIONS or not isinstance(e["ok"], bool):
                raise ValueError("invalid library operation")
            counts[name] = counts.get(name, 0) + 1
            if name == "state_update":
                updates = e["updates"]
                if not isinstance(updates, list) or len(updates) > 50 or not all(isinstance(x, dict) for x in updates):
                    raise ValueError("invalid state updates")
                ledger.batch_update(updates)
                replayed[name] = replayed.get(name, 0) + 1
            if name == "simulate_branches" and e["hypotheses"] is not None:
                hypotheses = e["hypotheses"]
                if not isinstance(hypotheses, list) or len(hypotheses) > 50 or not all(isinstance(x, dict) for x in hypotheses):
                    raise ValueError("invalid hypotheses")
                simulator.register_hypotheses(hypotheses, ledger_snapshot=ledger.snapshot())
                replayed[name] = replayed.get(name, 0) + 1
        self.driver.ledger, self.driver.simulator = ledger, simulator
        # Constraint input is model-authored already in the native interface. No solver is
        # launched on the host from this journal. Cache is bounded by the guest file limit.
        if counts.get("solve_options"):
            self.driver.solver.cached_inputs = cache
        return {"guest_reported_calls": counts,
                "guest_reported_successful_calls": sum(e["ok"] for e in events),
                "host_replayed_edits": replayed}

    def execute(self, *, files, code=None, script_path=None, timeout_s=None):
        if any(_reserved(p) for p in files) or (script_path and _reserved(script_path)):
            raise WorkspaceValidationError("Reserved infrastructure file name")
        visible = dict(files)
        if self.with_library:
            d = self.driver
            visible[CONTEXT] = json.dumps(
                export_context(d.ledger, d.solver, d.simulator), ensure_ascii=False, allow_nan=False,
            ).encode("utf-8")
        res = self.docker.execute(files=visible, code=code, script_path=script_path, timeout_s=timeout_s)
        updated = res.get("updated_files") or {}
        blob = updated.pop(JOURNAL, None)
        res["updated_files"] = {p: v for p, v in updated.items() if not _reserved(p)}
        if res.get("ok") and self.with_library and blob:
            try:
                res["library"] = self._commit(blob)
            except (ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError) as exc:
                res["library"] = {"journal_rejected": type(exc).__name__}
        res["workspace_changes"] = {
            "created": sorted(res["updated_files"].keys() - files.keys()),
            "modified": sorted(p for p in res["updated_files"].keys() & files.keys()
                               if res["updated_files"][p] != files[p]),
            "deleted": sorted(files.keys() - res["updated_files"].keys()),
        }
        return res


class Phase16Workspace(Phase13Workspace):
    def run_python(self, *, code=None, script_path=None, timeout_s=None):
        old_reuses = self.stats.reused_files_across_turns
        result = super().run_python(code=code, script_path=script_path, timeout_s=timeout_s)
        result["reused_from_earlier_round"] = self.stats.reused_files_across_turns > old_reuses
        return result

    def write_file(self, path, content):
        if _reserved(path):
            return {"ok": False, "error": "Reserved infrastructure file name"}
        return super().write_file(path, content)
