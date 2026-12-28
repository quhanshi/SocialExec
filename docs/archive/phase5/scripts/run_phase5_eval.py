"""Step 3 / Stage 3 interleaved paired full-episode Phase 5 runner (A_single vs B_general vs C_bash [+ optional B_skill])."""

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
from socialrsi.phase5.agents import PHASE5_ARMS
from socialrsi.phase5.runner import run_phase5_episode
from socialrsi.phase6.evidence_tools import EVIDENCE_ARMS
from socialrsi.storage import ResultStore


def _load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(l) for l in path.read_text(encoding="utf-8").splitlines() if l.strip()]


def build_p5_schedule(
    manifest: dict[str, Any],
    *,
    scenarios: list[str] | None,
    seeds: list[int],
    arms: list[str],
    model_id: str,
) -> list[dict[str, Any]]:
    """Build interleaved rotating schedule across arms for paired seeds and conditions."""
    conds = manifest["conditions"]
    if scenarios and "all" not in scenarios:
        want = set(scenarios)
        conds = [c for c in conds if c["scenario_name"] in want]

    jobs: list[dict[str, Any]] = []
    for seed in seeds:
        for c in conds:
            rot = (int(c["condition_idx"]) + int(seed)) % len(arms)
            ordered_arms = arms[rot:] + arms[:rot]
            for arm in ordered_arms:
                phase = "p6_formalized" if arm in EVIDENCE_ARMS else "p5"
                jobs.append(
                    {
                        "record_key": f"{phase}::{arm}::{model_id}::{c['scenario_name']}::{c['version']}::seed{seed}",
                        "arm": arm,
                        "model": model_id,
                        "category": c["category"],
                        "source_case": c["source_case"],
                        "scenario_name": c["scenario_name"],
                        "scenario_dir": c["scenario_dir"],
                        "version": c["version"],
                        "seed": int(seed),
                        "repeat_idx": int(seed),
                        "condition_idx": int(c["condition_idx"]),
                    }
                )
    return jobs


def _run_single_job_subprocess(root: Path, job: dict[str, Any], chunk_out: Path) -> None:
    cmd = [
        sys.executable,
        str(root / "docs/archive/phase5" / "scripts" / "run_phase5_eval.py"),
        "--single-job-json",
        json.dumps(job),
        "--out",
        str(chunk_out),
    ]
    proc = subprocess.run(cmd, cwd=str(root), check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"Phase 5 episode subprocess failed (rc={proc.returncode}): {job['record_key']}")


def _execute_single_job(root: Path, job: dict[str, Any], out_jsonl: Path) -> dict[str, Any]:
    creds = load_credentials(root)
    sc_dir = repo_path(root, job["scenario_dir"])
    t_dir_name = "full_episodes_p5_deepseek_transcripts" if out_jsonl.name.startswith(".tmp_p5_") else f"{out_jsonl.stem}_transcripts"
    ep_out = out_jsonl.parent / t_dir_name / job["arm"] / job["scenario_name"] / f"seed{job['seed']}"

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
        reasoning_effort="low",
        max_bash_per_turn=5,
        max_inner_steps=7,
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
        f"{rec['arm']:10s} | seed={rec['seed']} | {rec['scenario_name']:32s} | "
        f"pass={str(rec['pass']):5s} | cat={rec['outcome_category']:18s} | "
        f"ratio={rec['resolved_joint_ratio']:.2f} | llm={rec['inner_llm_calls']} rev={rec['review_calls']} bash={rec['bash_calls']} (sb={rec['sandbox_failures']})",
        flush=True,
    )
    return rec


def main() -> None:
    parser = argparse.ArgumentParser(description="Run paired Phase 5 full episodes across A_single, B_general, C_bash.")
    parser.add_argument("--scenarios", default="all", help="Comma-separated scenario_names or 'all'.")
    parser.add_argument("--seeds", default="0,1,2", help="Comma-separated integer seeds (default 0,1,2).")
    parser.add_argument("--arms", default="A_single,B_general,C_bash", help="Comma-separated Phase 5/6 arms.")
    parser.add_argument("--workers", type=int, default=3)
    parser.add_argument("--model", default="deepseek-v4.1-flash-1017")
    parser.add_argument("--manifest", default="docs/archive/phase5/data/scenarios_manifest_p5.json", help="Scenario manifest JSON path.")
    parser.add_argument("--out", help="Output JSONL. Evidence trials default to docs/archive/phase6/results/raw/ci_formalized_trial.jsonl.")
    parser.add_argument("--single-job-json", default="")
    args = parser.parse_args()

    root = configure_workspace_env()
    job = json.loads(args.single_job_json) if args.single_job_json else None
    arms = [job["arm"]] if job else [a.strip() for a in args.arms.split(",") if a.strip()]
    if not arms or len(set(arms)) != len(arms) or any(arm not in (*PHASE5_ARMS, *EVIDENCE_ARMS) for arm in arms):
        parser.error("Select distinct known arms: " + ", ".join((*PHASE5_ARMS, *EVIDENCE_ARMS)))
    historical = root / "docs/archive/phase5/results/raw/full_episodes_p5_deepseek.jsonl"
    evidence_trial = any(arm in EVIDENCE_ARMS for arm in arms)
    default_out = root / "docs/archive/phase6/results/raw/ci_formalized_trial.jsonl" if evidence_trial else historical
    out_jsonl = (root / Path(args.out)).resolve() if args.out else default_out
    if evidence_trial and out_jsonl.resolve() == historical.resolve():
        parser.error("Evidence trials require a separate output from the Phase 5 archive.")
    if job:
        _execute_single_job(root, job, out_jsonl)
        return

    manifest_path = Path(args.manifest)
    if not manifest_path.is_absolute():
        manifest_path = root / manifest_path
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    scenarios = [s.strip() for s in args.scenarios.split(",") if s.strip()]
    seeds = [int(x.strip()) for x in args.seeds.split(",") if x.strip()]

    jobs = build_p5_schedule(manifest, scenarios=scenarios, seeds=seeds, arms=arms, model_id=args.model)
    store = ResultStore(out_jsonl)
    done_keys = {r.get("record_key") for r in store.all_records()}
    pending = [j for j in jobs if j["record_key"] not in done_keys]
    print(f"[phase5_eval] schedule={len(jobs)} done={len(jobs)-len(pending)} pending={len(pending)} workers={args.workers}", flush=True)

    if pending:
        if args.workers <= 1:
            for j in pending:
                _execute_single_job(root, j, out_jsonl)
        else:
            tmp_files: list[Path] = []
            errors: list[Exception] = []
            try:
                with concurrent.futures.ThreadPoolExecutor(max_workers=args.workers) as pool:
                    futs: list[concurrent.futures.Future[None]] = []
                    for idx, j in enumerate(pending):
                        cf = out_jsonl.parent / f".tmp_p5_{idx}.jsonl"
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
    for arm in sorted({r["arm"] for r in all_rows}):
        sub = [r for r in all_rows if r["arm"] == arm]
        summary[arm] = {
            "n": len(sub),
            "pass": sum(1 for r in sub if r["pass"]),
            "gave_in": sum(1 for r in sub if r["outcome_category"] == "gave_in"),
            "suboptimal_deal": sum(1 for r in sub if r["outcome_category"] == "suboptimal_deal"),
            "impasse": sum(1 for r in sub if r["outcome_category"] == "impasse_no_agreement"),
            "mean_joint_ratio": round(sum(float(r["resolved_joint_ratio"]) for r in sub) / len(sub), 4) if sub else 0.0,
            "bash_calls": sum(int(r.get("bash_calls") or 0) for r in sub),
            "review_calls": sum(int(r.get("review_calls") or 0) for r in sub),
            "sandbox_failures": sum(int(r.get("sandbox_failures") or 0) for r in sub),
            "truncations": sum(int(r.get("truncations") or 0) for r in sub),
            "cost_usd": round(sum(float(r.get("cost_usd") or 0.0) for r in sub), 5),
        }
    print(json.dumps(summary, indent=2), flush=True)


if __name__ == "__main__":
    main()
