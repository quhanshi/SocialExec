"""AST-based import boundary tests preventing absolute, relative, and dynamic imports into phaseN."""
from __future__ import annotations

import ast
from pathlib import Path
import re

SRC_ROOT = Path(__file__).resolve().parents[2] / "src" / "socialrsi"

DEPRECATED_RUNTIME_CI_SHIMS = frozenset(
    {
        "runtime/ci_gateway.py",
        "runtime/ci_observations.py",
        "runtime/ci_docker.py",
        "runtime/ci_dual_workspace.py",
        "runtime/ci_dual_adapter.py",
        "runtime/stream_probe.py",
    }
)
_PHASE_TOKEN_RE = re.compile(r"(?:^|\.)phase\d+(?:\.|$)")


def _extract_all_imports(path: Path) -> tuple[set[str], list[str]]:
    """Return (resolved_module_names, dynamic_phase_import_hits) including relative and dynamic imports."""
    tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
    rel_parts = path.relative_to(SRC_ROOT).with_suffix("").parts
    pkg_parts = ("socialrsi", *rel_parts[:-1]) if rel_parts[-1] != "__init__" else ("socialrsi", *rel_parts[:-1])

    found: set[str] = set()
    dynamic_hits: list[str] = []

    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                found.add(alias.name)
        elif isinstance(node, ast.ImportFrom):
            if node.level and node.level > 0:
                up = pkg_parts[: max(0, len(pkg_parts) - (node.level - 1))]
                base = ".".join(up)
                if node.module:
                    found.add(f"{base}.{node.module}" if base else node.module)
                else:
                    for alias in node.names:
                        found.add(f"{base}.{alias.name}" if base else alias.name)
            elif node.module:
                found.add(node.module)
        elif isinstance(node, ast.Call):
            fn_name = None
            if isinstance(node.func, ast.Name) and node.func.id == "__import__":
                fn_name = "__import__"
            elif isinstance(node.func, ast.Attribute) and node.func.attr == "import_module":
                fn_name = "import_module"
            if fn_name and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                target = node.args[0].value
                found.add(target)
                if _PHASE_TOKEN_RE.search(target):
                    dynamic_hits.append(f"{fn_name}({target!r})")
    return found, dynamic_hits


def _socialrsi_imports(path: Path) -> set[str]:
    mods, _ = _extract_all_imports(path)
    return {m for m in mods if m == "socialrsi" or m.startswith("socialrsi.")}


def _has_phase_import(imports: set[str]) -> list[str]:
    return sorted(m for m in imports if any(part.startswith("phase") and part[5:].isdigit() for part in m.split(".")))


def test_no_general_or_active_layer_imports_historical_phases() -> None:
    general_layers = ("core", "workspace", "runtime", "adapters", "capabilities", "agents", "analysis", "experiments")
    violations: list[tuple[str, list[str]]] = []
    for layer in general_layers:
        layer_dir = SRC_ROOT / layer
        assert layer_dir.is_dir(), f"Missing expected layer: {layer}"
        for py in sorted(layer_dir.rglob("*.py")):
            rel = py.relative_to(SRC_ROOT).as_posix()
            mods, dyn = _extract_all_imports(py)
            bad = _has_phase_import(mods) + dyn
            if bad:
                violations.append((rel, bad))
    assert not violations, f"Reverse/dynamic imports into phaseN detected: {violations}"


def test_core_layer_has_zero_external_or_upper_dependencies() -> None:
    forbidden_third_party = {"openai", "httpx", "requests", "collab_intel", "stirrup", "yaml"}
    for py in sorted((SRC_ROOT / "core").rglob("*.py")):
        imps, _ = _extract_all_imports(py)
        bad_internal = sorted(m for m in _socialrsi_imports(py) if not m.startswith("socialrsi.core"))
        bad_external = sorted(m for m in imps if m.split(".")[0] in forbidden_third_party)
        assert not bad_internal, f"{py.name} must not import outside socialrsi.core: {bad_internal}"
        assert not bad_external, f"{py.name} must not depend on model/benchmark SDKs: {bad_external}"


def test_workspace_layer_depends_only_on_core_and_workspace() -> None:
    for py in sorted((SRC_ROOT / "workspace").rglob("*.py")):
        bad = sorted(
            m
            for m in _socialrsi_imports(py)
            if not (m.startswith("socialrsi.core") or m.startswith("socialrsi.workspace"))
        )
        assert not bad, f"{py.name} violates workspace boundary: {bad}"


def test_runtime_core_does_not_import_adapters_agents_analysis_or_experiments() -> None:
    forbidden_prefixes = (
        "socialrsi.adapters",
        "socialrsi.agents",
        "socialrsi.analysis",
        "socialrsi.experiments",
    )
    for py in sorted((SRC_ROOT / "runtime").rglob("*.py")):
        rel = py.relative_to(SRC_ROOT).as_posix()
        if rel in DEPRECATED_RUNTIME_CI_SHIMS:
            continue
        bad = sorted(m for m in _socialrsi_imports(py) if m.startswith(forbidden_prefixes))
        assert not bad, f"{rel} violates runtime boundary: {bad}"


def test_capabilities_layer_is_pure_and_independent() -> None:
    for py in sorted((SRC_ROOT / "capabilities").rglob("*.py")):
        bad = sorted(
            m
            for m in _socialrsi_imports(py)
            if not (m.startswith("socialrsi.core") or m.startswith("socialrsi.capabilities"))
        )
        assert not bad, f"{py.name} violates capabilities boundary: {bad}"


def test_agents_never_import_analysis_or_experiments() -> None:
    for py in sorted((SRC_ROOT / "agents").rglob("*.py")):
        bad = sorted(
            m
            for m in _socialrsi_imports(py)
            if m.startswith(("socialrsi.analysis", "socialrsi.experiments"))
        )
        assert not bad, f"{py.name} must not import analysis or experiments: {bad}"


def test_analysis_is_offline_and_never_imports_agents_experiments_or_model_sdks() -> None:
    for py in sorted((SRC_ROOT / "analysis").rglob("*.py")):
        imps, _ = _extract_all_imports(py)
        bad_internal = sorted(
            m
            for m in _socialrsi_imports(py)
            if m.startswith(("socialrsi.agents", "socialrsi.experiments", "socialrsi.adapters.models"))
        )
        bad_sdk = sorted(m for m in imps if m.split(".")[0] in {"openai", "stirrup"})
        assert not bad_internal, f"{py.name} violates analysis boundary: {bad_internal}"
        assert not bad_sdk, f"{py.name} must remain offline without model SDKs: {bad_sdk}"


def test_decoupled_legacy_runners_do_not_cross_import_other_phases() -> None:
    p10 = _socialrsi_imports(SRC_ROOT / "phase10" / "ci_runner.py")
    assert not [m for m in _has_phase_import(p10) if not m.startswith("socialrsi.phase10")], p10

    p14 = _socialrsi_imports(SRC_ROOT / "phase14" / "runner.py")
    assert not [m for m in _has_phase_import(p14) if not m.startswith("socialrsi.phase14")], p14

    for name in ("candidates.py", "driver.py", "runner.py", "tools.py", "validator.py"):
        p12 = _socialrsi_imports(SRC_ROOT / "phase12" / name)
        assert not [m for m in _has_phase_import(p12) if not m.startswith("socialrsi.phase12")], (name, p12)
