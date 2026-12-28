"""Phase 7 interleaved 2x2 paired full-episode evaluation runner (G1_record, G2_solver, P7_text, P7_solver)."""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import subprocess
import sys
from pathlib import Path
from typing import Any

_ROOT = Path(__file__).resolve().parents[4]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from socialrsi.archive import repo_path
from socialrsi.env import configure_workspace_env, load_credentials
from socialrsi.phase5.runner import run_phase5_episode
from socialrsi.storage import ResultStore


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def build_p7_schedule(
    manifest: dict[str, Any],
    *,
    scenarios: list[str] | None,
    seeds: list[int],
    arms: list[str],
    model_id: str,
    reasoning_effort: str | None = "low",
) -> list[dict[str, Any]]:
    conds = manifest["conditions"]
    if scenarios and "all" not in scenarios:
        want = set(scenarios)
        conds = [c for c in conds if c["scenario_name"] in want]

    eff_tag = reasoning_effort if reasoning_effort is not None else "none"
    jobs: list[dict[str, Any]] = []
    for seed in seeds:
        for c in conds:
            rot = (int(c["condition_idx"]) + int(seed)) % len(arms)
            ordered = arms[rot:] + arms[:rot]
            for arm in ordered:
                jobs.append(
                    {
                        "record_key": f"p7::{arm}::{model_id}::{eff_tag}::{c['scenario_name']}::{c['version']}::seed{seed}",
                        "arm": arm,
                        "model": model_id,
                        "reasoning_effort": reasoning_effort,
                        "category": c["category"],
                        "source_case": c["source_case"],
                        "batch": c.get("batch", c["category"]),
                        "scenario_name": c["scenario_name"],
                        "scenario_dir": c["scenario_dir"],
                        "version": c["version"],
                        "seed": int(seed),
                        "repeat_idx": int(seed),
                        "condition_idx": int(c["condition_idx"]),
                    }
                )
    return jobs


def _run_single_job_subprocess(root: Path, job: dict[str, Any], out_jsonl: Path) -> None:
    cmd = [
        sys.executable,
        str(root / "docs/archive/phase7" / "scripts" / "run_phase7_eval.py"),
        "--single-job-json",
        json.dumps(job),
        "--out",
        str(out_jsonl),
    ]
    proc = subprocess.run(cmd, cwd=str(root), check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"Phase 7 episode subprocess failed (rc={proc.returncode}): {job['record_key']}")


def _execute_single_job(root: Path, job: dict[str, Any], out_jsonl: Path) -> dict[str, Any]:
    creds = load_credentials(root)
    sc_dir = repo_path(root, job["scenario_dir"])
    ep_out = out_jsonl.parent / f"{out_jsonl.stem}_transcripts" / job["arm"] / job["scenario_name"] / f"seed{job['seed']}"

    res = run_phase5_episode(
        root=root,
        creds=creds,
        scenario_dir=sc_dir,
        version=job["version"],
        model_id=job["model"],
        arm=job["arm"],
        out_dir=ep_out,
        seed=int(job["seed"]),
        repeat_idx=int(job["repeat_idx"]),
        reasoning_effort=job.get("reasoning_effort", "low"),
        max_bash_per_turn=5,
        max_inner_steps=7,
    )
    rec = {
        "record_key": job["record_key"],
        "category": job["category"],
        "source_case": job["source_case"],
        "batch": job.get("batch", job["category"]),
        "llm": {"ok": True},
        **res,
    }
    ResultStore(out_jsonl).append_sync(rec)
    print(
        f"{rec['arm']:10s} | seed={rec['seed']} | {rec['scenario_name']:32s} | "
        f"pass={str(rec['pass']):5s} | cat={rec['outcome_category']:18s} | "
        f"ratio={rec['resolved_joint_ratio']:.2f} | llm={rec['inner_llm_calls']} sb={rec['sandbox_failures']}",
        flush=True,
    )
    return rec


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--manifest", default="docs/archive/phase7/data/scenarios_manifest_p7.json")
    parser.add_argument("--scenarios", default="all")
    parser.add_argument("--arms", default="G1_record,G2_solver,P7_text,P7_solver")
    parser.add_argument("--seeds", default="0,1,2")
    parser.add_argument("--model", default="deepseek-v4.1-flash-1017")
    parser.add_argument("--reasoning-effort", default="low")
    parser.add_argument("--workers", type=int, default=5)
    parser.add_argument("--out", default="docs/archive/phase7/results/raw/full_episodes_p7_deepseek.jsonl")
    parser.add_argument("--single-job-json", default=None)
    args = parser.parse_args()

    eff: str | None = None if args.reasoning_effort.strip().lower() in ("none", "null", "") else args.reasoning_effort.strip()

    configure_workspace_env(_ROOT)
    out_jsonl = Path(args.out)
    if not out_jsonl.is_absolute():
        out_jsonl = _ROOT / out_jsonl

    resolved = out_jsonl.resolve()
    for protected in ("phase4", "phase5", "phase6"):
        if (_ROOT / protected).resolve() in resolved.parents:
            raise ValueError(f"Refusing to write Phase 7 output into protected directory: {resolved}")
    if resolved == (_ROOT / "docs/archive/phase7" / "results" / "raw" / "full_episodes_p7_deepseek.jsonl").resolve() and (
        args.model != "deepseek-v4.1-flash-1017" or eff != "low"
    ):
        raise ValueError("Refusing to mix non-baseline model/effort into full_episodes_p7_deepseek.jsonl")
    out_jsonl.parent.mkdir(parents=True, exist_ok=True)

    if args.single_job_json:
        _execute_single_job(_ROOT, json.loads(args.single_job_json), out_jsonl)
        return 0

    manifest_path = Path(args.manifest)
    if not manifest_path.is_absolute():
        manifest_path = _ROOT / manifest_path
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))

    scenarios = [s.strip() for s in args.scenarios.split(",") if s.strip()]
    arms = [a.strip() for a in args.arms.split(",") if a.strip()]
    seeds = [int(s.strip()) for s in args.seeds.split(",") if s.strip()]

    jobs = build_p7_schedule(manifest, scenarios=scenarios, seeds=seeds, arms=arms, model_id=args.model, reasoning_effort=eff)
    existing = {r["record_key"] for r in _load_jsonl(out_jsonl)}
    pending = [j for j in jobs if j["record_key"] not in existing]
    print(f"Phase 7 Eval: total={len(jobs)} | done={len(existing)} | pending={len(pending)} -> {out_jsonl}", flush=True)

    if pending:
        with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
            futs = [pool.submit(_run_single_job_subprocess, _ROOT, j, out_jsonl) for j in pending]
            for fut in concurrent.futures.as_completed(futs):
                fut.result()

    rows = _load_jsonl(out_jsonl)
    print(f"Completed rows in {out_jsonl.name}: {len(rows)}", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
