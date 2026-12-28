"""Acquire Phase 2 reference PDFs, clone official Collaborative Intelligence repo, and audit resources."""

from __future__ import annotations

import json
import subprocess
from collections import Counter
from pathlib import Path
from typing import Any

import httpx
from pypdf import PdfReader

from socialrsi.env import configure_workspace_env

PAPERS = {
    "ContinualGameplay_2611.21710.pdf": "https://arxiv.org/pdf/2611.21710",
    "CollaborativeIntelligence_2611.02633.pdf": "https://arxiv.org/pdf/2611.02633",
    "StrategicPlay_2605.00226.pdf": "https://arxiv.org/pdf/2605.00226",
}


def download_pdfs(ref_dir: Path) -> dict[str, Any]:
    ref_dir.mkdir(parents=True, exist_ok=True)
    report: dict[str, Any] = {}
    with httpx.Client(follow_redirects=True, timeout=60.0) as client:
        for fname, url in PAPERS.items():
            dest = ref_dir / fname
            if dest.exists() and dest.stat().st_size > 10_000:
                report[fname] = {"url": url, "status": "cached", "bytes": dest.stat().st_size}
                continue
            try:
                resp = client.get(url)
                resp.raise_for_status()
                dest.write_bytes(resp.content)
                report[fname] = {
                    "url": url,
                    "status": "downloaded",
                    "http_status": resp.status_code,
                    "bytes": len(resp.content),
                }
            except Exception as exc:
                report[fname] = {"url": url, "status": "error", "error": repr(exc)}
    return report


def extract_papers_digest(ref_dir: Path, out_path: Path) -> dict[str, Any]:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    sections: list[str] = []
    meta: dict[str, Any] = {}

    for fname in PAPERS:
        pdf_path = ref_dir / fname
        if not pdf_path.exists():
            sections.append(f"# {fname}\nMISSING\n")
            meta[fname] = {"exists": False}
            continue
        reader = PdfReader(str(pdf_path))
        n_pages = len(reader.pages)
        meta[fname] = {"exists": True, "pages": n_pages}
        sections.append(f"========================================================================\n# {fname} ({n_pages} pages)\n========================================================================\n")
        # Extract first 12 pages + last 4 pages (covers Abstract, Methods, Tables, Appendices) cleanly
        page_indices = list(range(min(12, n_pages)))
        for idx in range(max(len(page_indices), n_pages - 4), n_pages):
            if idx not in page_indices:
                page_indices.append(idx)
        for pno in page_indices:
            txt = (reader.pages[pno].extract_text() or "").strip()
            lines = [ln.strip() for ln in txt.splitlines() if ln.strip()]
            sections.append(f"\n--- Page {pno + 1} ---\n" + "\n".join(lines[:95]))

    out_path.write_text("\n".join(sections), encoding="utf-8")
    return meta


def clone_and_audit_ci(ext_dir: Path) -> dict[str, Any]:
    repo_dir = ext_dir / "collaborative-intelligence"
    ext_dir.mkdir(parents=True, exist_ok=True)
    if not repo_dir.exists():
        proc = subprocess.run(
            ["git", "clone", "--depth", "1", "https://github.com/zou-group/collaborative-intelligence", str(repo_dir)],
            capture_output=True,
            text=True,
            timeout=180,
        )
        if proc.returncode != 0:
            return {"cloned": False, "error": proc.stderr[-1000:]}

    commit_proc = subprocess.run(
        ["git", "-C", str(repo_dir), "rev-parse", "HEAD"],
        capture_output=True,
        text=True,
    )
    commit_sha = commit_proc.stdout.strip() if commit_proc.returncode == 0 else None

    lite_path = repo_dir / "benchmark" / "lite_set.json"
    lite_info: dict[str, Any] = {"exists": lite_path.exists()}
    if lite_path.exists():
        data = json.loads(lite_path.read_text(encoding="utf-8"))
        if isinstance(data, list):
            dims = Counter(str(item.get("dimension") or item.get("category") or item.get("type") or "unknown") for item in data if isinstance(item, dict))
            lite_info["count"] = len(data)
            lite_info["sample_keys"] = sorted(data[0].keys()) if data and isinstance(data[0], dict) else []
            lite_info["dimensions"] = dict(dims)
        elif isinstance(data, dict):
            lite_info["top_keys"] = sorted(data.keys())

    top_files = sorted(p.name for p in repo_dir.iterdir())
    pyproj = (repo_dir / "pyproject.toml").read_text(encoding="utf-8")[:2500] if (repo_dir / "pyproject.toml").exists() else None
    run_bm_head = (repo_dir / "scripts" / "run_benchmark.py").read_text(encoding="utf-8")[:2500] if (repo_dir / "scripts" / "run_benchmark.py").exists() else None
    return {
        "cloned": True,
        "commit": commit_sha,
        "top_files": top_files,
        "lite_set": lite_info,
        "pyproject_head": pyproj,
        "run_benchmark_head": run_bm_head,
    }


def main() -> None:
    root = configure_workspace_env()
    probes_dir = root / "docs/archive/phase2" / "results" / "probes"
    probes_dir.mkdir(parents=True, exist_ok=True)

    pdf_status = download_pdfs(root / "references")
    digest_meta = extract_papers_digest(root / "references", probes_dir / "papers_digest.txt")
    ci_audit = clone_and_audit_ci(root / "external")

    payload = {
        "pdfs": pdf_status,
        "digest": digest_meta,
        "collaborative_intelligence": ci_audit,
    }
    (probes_dir / "resource_acquire.json").write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({"pdfs": pdf_status, "digest": digest_meta, "ci_commit": ci_audit.get("commit"), "ci_lite": ci_audit.get("lite_set")}, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
