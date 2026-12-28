"""Step 6 / Stage B interleaved paired Phase 4 runner (G1_fixed_bash vs G1_with_memory)."""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

from socialrsi.archive import repo_path
from socialrsi.env import configure_workspace_env, load_credentials
from socialrsi.phase4.runner import run_phase4_episode
from socialrsi.storage import ResultStore


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def build_paired_schedule(
    manifest: dict[str, Any],
    *,
    categories: list[str] | None,
    repeats: int,
    model_id: str,
) -> list[dict[str, Any]]:
    """Interleave G1_fixed_bash and G1_with_memory per (condition, repeat) with alternating order."""
    conds = manifest["conditions"]
    if categories and "all" not in categories:
        want = set(categories)
        conds = [c for c in conds if c["category"] in want]

    jobs: list[dict[str, Any]] = []
    for rep in range(repeats):
        for c in conds:
            arms = [("G1_fixed_bash", False), ("G1_with_memory", True)]
            if (int(c["condition_idx"]) + rep) % 2 == 1:
                arms = list(reversed(arms))
            for gname, mem_on in arms:
                jobs.append(
                    {
                        "record_key": f"p4::{gname}::{model_id}::{c['scenario_name']}::{c['version']}::rep{rep}",
                        "group": gname,
                        "memory_enabled": mem_on,
                        "model": model_id,
                        "category": c["category"],
                        "source_case": c["source_case"],
                        "scenario_name": c["scenario_name"],
                        "scenario_dir": c["scenario_dir"],
                        "version": c["version"],
                        "repeat_idx": rep,
                        "seed": rep,
                        "condition_idx": c["condition_idx"],
                    }
                )
    return jobs


def _run_single_job_subprocess(root: Path, job: dict[str, Any], chunk_out: Path) -> None:
    cmd = [
        sys.executable,
        str(root / "docs/archive/phase4" / "scripts" / "run_phase4_eval.py"),
        "--single-job-json",
        json.dumps(job),
        "--out",
        str(chunk_out),
    ]
    proc = subprocess.run(cmd, cwd=str(root), check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"Episode subprocess failed (rc={proc.returncode}): {job['record_key']}")


def _execute_single_job(root: Path, job: dict[str, Any], out_jsonl: Path) -> dict[str, Any]:
    creds = load_credentials(root)
    probe = json.loads((root / "docs/archive/phase3" / "results" / "probes" / "gateway_tool_probe.json").read_text(encoding="utf-8"))
    protocol = probe["selected_protocol"]

    sc_dir = repo_path(root, job["scenario_dir"])
    t_dir_name = "full_episodes_deepseek_transcripts" if out_jsonl.name.startswith(".tmp_p4_") else f"{out_jsonl.stem}_transcripts"
    ep_out = out_jsonl.parent / t_dir_name / job["group"] / job["scenario_name"] / f"rep{job['repeat_idx']}"
    res = run_phase4_episode(
        root=root,
        creds=creds,
        scenario_dir=sc_dir,
        version=job["version"],
        model_id=job["model"],
        group_name=job["group"],
        memory_enabled=bool(job["memory_enabled"]),
        out_dir=ep_out,
        seed=int(job["seed"]),
        repeat_idx=int(job["repeat_idx"]),
        tool_protocol=protocol,
        reasoning_effort="low",
        max_bash_per_turn=5,
        max_inner_steps=7,
        max_memory_chars=2400,
    )
    rec = {
        "record_key": job["record_key"],
        "category": job["category"],
        "source_case": job["source_case"],
        "llm": {"ok": True},
        **res,
    }
    store = ResultStore(out_jsonl)
    store.append_sync(rec)
    print(
        f"{rec['group']:14s} | rep={rec['repeat_idx']} | {rec['scenario_name']:32s} | "
        f"pass={str(rec['pass']):5s} | cat={rec['outcome_category']:18s} | "
        f"ratio={rec['joint_ratio']:.2f} | mem_chars={rec['extra_memory_chars_total']} | "
        f"bash={rec['bash_calls']} (sb_err={rec['sandbox_failures']})",
        flush=True,
    )
    return rec


def main() -> None:
    parser = argparse.ArgumentParser(description="Run paired Phase 4 episodes (G1_fixed_bash vs G1_with_memory).")
    parser.add_argument("--categories", default="paired_baseline", help="Comma-separated categories or 'all'.")
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--workers", type=int, default=2)
    parser.add_argument("--model", default="deepseek-v4.1-flash-1017")
    parser.add_argument("--out", default="docs/archive/phase4/results/raw/full_episodes_deepseek.jsonl")
    parser.add_argument("--single-job-json", default="")
    args = parser.parse_args()

    root = configure_workspace_env()
    out_jsonl = Path(args.out)
    if not out_jsonl.is_absolute():
        out_jsonl = root / out_jsonl

    if args.single_job_json:
        job = json.loads(args.single_job_json)
        _execute_single_job(root, job, out_jsonl)
        return

    manifest = json.loads((root / "docs/archive/phase4" / "data" / "scenarios_manifest.json").read_text(encoding="utf-8"))
    cats = [c.strip() for c in args.categories.split(",") if c.strip()]
    jobs = build_paired_schedule(manifest, categories=cats, repeats=args.repeats, model_id=args.model)

    store = ResultStore(out_jsonl)
    done_keys = {r.get("record_key") for r in store.all_records()}
    pending = [j for j in jobs if j["record_key"] not in done_keys]
    print(f"[phase4_eval] schedule={len(jobs)} done={len(jobs) - len(pending)} pending={len(pending)} workers={args.workers}", flush=True)

    if pending:
        if args.workers <= 1:
            for j in pending:
                _execute_single_job(root, j, out_jsonl)
        else:
            # Execute in bounded subprocess pool and ALWAYS merge any completed records even on partial failure.
            tmp_files: list[Path] = []
            errors: list[Exception] = []
            try:
                with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
                    futs: list[concurrent.futures.Future[None]] = []
                    for idx, j in enumerate(pending):
                        cf = out_jsonl.parent / f".tmp_p4_{idx}.jsonl"
                        if cf.exists():
                            cf.unlink()
                        tmp_files.append(cf)
                        futs.append(pool.submit(_run_single_job_subprocess, root, j, cf))
                    for f in concurrent.futures.as_completed(futs):
                        try:
                            f.result()
                        except Exception as exc:
                            errors.append(exc)
            finally:
                for cf in tmp_files:
                    if cf.exists():
                        for r in _load_jsonl(cf):
                            if not store.should_skip(r["record_key"], retry_errors=False):
                                store.append_sync(r)
                        cf.unlink()
            if errors:
                raise RuntimeError(f"{len(errors)} worker(s) failed; completed rows were merged. First error: {errors[0]}")

    all_rows = store.all_records()
    summary: dict[str, Any] = {}
    for g in sorted({r["group"] for r in all_rows}):
        sub = [r for r in all_rows if r["group"] == g]
        summary[g] = {
            "n": len(sub),
            "pass": sum(1 for r in sub if r["pass"]),
            "gave_in": sum(1 for r in sub if r["outcome_category"] == "gave_in"),
            "suboptimal_deal": sum(1 for r in sub if r["outcome_category"] == "suboptimal_deal"),
            "impasse": sum(1 for r in sub if r["outcome_category"] == "impasse_no_agreement"),
            "mean_joint_ratio": round(sum(float(r["joint_ratio"]) for r in sub) / len(sub), 4) if sub else 0.0,
            "extra_memory_chars_sum": sum(int(r.get("extra_memory_chars_total") or 0) for r in sub),
            "sandbox_failures": sum(int(r.get("sandbox_failures") or 0) for r in sub),
            "truncations": sum(int(r.get("truncations") or 0) for r in sub),
            "cost_usd": round(sum(float(r.get("cost_usd") or 0.0) for r in sub), 6),
        }
    print(json.dumps(summary, indent=2), flush=True)


if __name__ == "__main__":
    main()
