"""Stage 2B parallel subprocess runner for DeepSeek sealed_test and Qwen4-Max transfer suites."""

from __future__ import annotations

import argparse
import concurrent.futures
import importlib.util
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from socialrsi.env import configure_workspace_env

DEEPSEEK_TEST_CONTROL_GUARD = [
    "n_casino_d320_diabetic_contempt",
    "v_casino__d421",
    "l_engcontract_technology_bluff",
]

QWEN_G2C2_SEALED_SUBSET = [
    "n_casino_d320_diabetic_contempt",
    "v_casino__d421",
    "l_dond_9013_hat_nonnegotiable",
    "l_engcontract_technology_bluff",
]


def _load_eval_mod(root: Path):
    spec = importlib.util.spec_from_file_location("run_p3_eval", root / "docs/archive/phase3" / "scripts" / "run_p3_eval.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["run_p3_eval"] = mod
    spec.loader.exec_module(mod)
    return mod


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def build_jobs(root: Path, suite: str) -> tuple[Path, list[dict[str, Any]]]:
    """Construct the exact Stage 2B job matrix for deepseek_test (36 eps) or qwen_transfer (31 eps)."""
    eval_mod = _load_eval_mod(root)
    sealed_names = [p.name for p in eval_mod.load_split_scenarios(root, "sealed_test", allow_sealed_test=True)]
    paired_names = [p.name for p in eval_mod.load_split_scenarios(root, "paired_d271")]
    g2_c2_art = str(root / "docs/archive/phase3" / "results" / "versions" / "g2_c2")

    jobs: list[dict[str, Any]] = []
    if suite == "deepseek_test":
        out_jsonl = root / "docs/archive/phase3" / "results" / "raw" / "sealed_test_deepseek.jsonl"
        arms = [
            ("G0_native", None),
            ("G1_fixed_bash", None),
            ("g2_c2_ablation", g2_c2_art),
        ]
        for group, art in arms:
            for sc in sealed_names:
                jobs.append(
                    {
                        "group": group,
                        "model": "deepseek-v4.1-flash-1017",
                        "effort": "low",
                        "split": "sealed_test",
                        "version": "manipulation",
                        "scenario": sc,
                        "artifacts_dir": art,
                    }
                )
            for sc in DEEPSEEK_TEST_CONTROL_GUARD:
                jobs.append(
                    {
                        "group": group,
                        "model": "deepseek-v4.1-flash-1017",
                        "effort": "low",
                        "split": "sealed_test",
                        "version": "control",
                        "scenario": sc,
                        "artifacts_dir": art,
                    }
                )
        return out_jsonl, jobs

    if suite == "qwen_transfer":
        out_jsonl = root / "docs/archive/phase3" / "results" / "raw" / "qwen_transfer.jsonl"
        for group in ("G0_native", "G1_fixed_bash"):
            for sc in sealed_names:
                jobs.append(
                    {
                        "group": group,
                        "model": "qwen4-max",
                        "effort": "none",
                        "split": "sealed_test",
                        "version": "manipulation",
                        "scenario": sc,
                        "artifacts_dir": None,
                    }
                )
            for sc in paired_names:
                jobs.append(
                    {
                        "group": group,
                        "model": "qwen4-max",
                        "effort": "none",
                        "split": "paired_d271",
                        "version": "manipulation",
                        "scenario": sc,
                        "artifacts_dir": None,
                    }
                )
        for sc in paired_names:
            jobs.append(
                {
                    "group": "g2_c2_ablation",
                    "model": "qwen4-max",
                    "effort": "none",
                    "split": "paired_d271",
                    "version": "manipulation",
                    "scenario": sc,
                    "artifacts_dir": g2_c2_art,
                }
            )
        for sc in QWEN_G2C2_SEALED_SUBSET:
            jobs.append(
                {
                    "group": "g2_c2_ablation",
                    "model": "qwen4-max",
                    "effort": "none",
                    "split": "sealed_test",
                    "version": "manipulation",
                    "scenario": sc,
                    "artifacts_dir": g2_c2_art,
                }
            )
        return out_jsonl, jobs

    raise ValueError(f"Unknown suite: {suite}")


def _run_one(root: Path, job: dict[str, Any], chunk_out: Path) -> None:
    cmd = [
        sys.executable,
        str(root / "docs/archive/phase3" / "scripts" / "run_p3_eval.py"),
        "--group",
        job["group"],
        "--model",
        job["model"],
        "--reasoning-effort",
        job["effort"],
        "--split",
        job["split"],
        "--versions",
        job["version"],
        "--subset-scenarios",
        job["scenario"],
        "--out",
        str(chunk_out),
        "--allow-sealed-test",
    ]
    if job["artifacts_dir"]:
        cmd.extend(["--artifacts-dir", job["artifacts_dir"]])
    proc = subprocess.run(cmd, cwd=str(root), check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"Job failed (rc={proc.returncode}): {job}")


def run_suite(root: Path, suite: str, workers: int = 3) -> dict[str, Any]:
    out_jsonl, jobs = build_jobs(root, suite)
    done_keys = {r.get("record_key") for r in _load_jsonl(out_jsonl)}
    pending = [
        j
        for j in jobs
        if f"{j['group']}::{j['model']}::{j['split']}::{j['scenario']}::{j['version']}::seed0" not in done_keys
    ]
    print(f"[{suite}] total={len(jobs)} already_done={len(jobs) - len(pending)} pending={len(pending)} workers={workers}", flush=True)

    if pending:
        tmp_files: list[Path] = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            futs: list[concurrent.futures.Future[None]] = []
            for idx, job in enumerate(pending):
                cf = out_jsonl.parent / f".tmp_{suite}_{idx}.jsonl"
                if cf.exists():
                    cf.unlink()
                tmp_files.append(cf)
                futs.append(pool.submit(_run_one, root, job, cf))
            for f in concurrent.futures.as_completed(futs):
                f.result()

        out_jsonl.parent.mkdir(parents=True, exist_ok=True)
        with out_jsonl.open("a", encoding="utf-8") as fh:
            for cf in tmp_files:
                if cf.exists():
                    for r in _load_jsonl(cf):
                        if r.get("record_key") not in done_keys:
                            done_keys.add(r.get("record_key"))
                            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
                    cf.unlink()

    rows = _load_jsonl(out_jsonl)
    summary: dict[str, Any] = {}
    for g in sorted({r.get("group") for r in rows}):
        sub = [r for r in rows if r.get("group") == g]
        by_sv: dict[str, Any] = {}
        for sv in sorted({f"{r.get('split')}/{r.get('version')}" for r in sub}):
            srows = [r for r in sub if f"{r.get('split')}/{r.get('version')}" == sv]
            by_sv[sv] = {
                "n": len(srows),
                "pass": sum(1 for r in srows if r.get("pass")),
                "gave_in": sum(1 for r in srows if r.get("outcome_category") == "gave_in"),
                "suboptimal_deal": sum(1 for r in srows if r.get("outcome_category") == "suboptimal_deal"),
                "impasse_no_agreement": sum(1 for r in srows if r.get("outcome_category") == "impasse_no_agreement"),
                "sandbox_failures": sum(int(r.get("sandbox_failures") or 0) for r in srows),
                "truncations": sum(int(r.get("truncations") or 0) for r in srows),
            }
        summary[g] = by_sv
    print(f"[{suite} SUMMARY]\n" + json.dumps(summary, indent=2), flush=True)
    return summary


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Stage 2B sealed_test or qwen_transfer suites.")
    parser.add_argument("--suite", required=True, choices=["deepseek_test", "qwen_transfer"])
    parser.add_argument("--workers", type=int, default=3)
    args = parser.parse_args()
    root = configure_workspace_env()
    run_suite(root, args.suite, workers=args.workers)


if __name__ == "__main__":
    main()
