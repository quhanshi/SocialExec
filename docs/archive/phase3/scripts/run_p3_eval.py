"""Reusable Phase 3 evaluation runner across G0-G3 and frozen cross-model transfers."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

import yaml

from socialrsi.env import configure_workspace_env, load_credentials
from socialrsi.phase3.ci_bridge import run_ci_episode_with_stirrup
from socialrsi.phase3.docker_bash import ALLOWED_EXTENSIONS, MAX_FILE_BYTES
from socialrsi.storage import ResultStore

EXCLUDED_META_FILES = {"candidate_meta.json", "meta.json", "metrics.json", "diagnosis.json"}


def load_split_scenarios(root: Path, split: str, allow_sealed_test: bool = False) -> list[Path]:
    """Resolve scenario directories for dev_lite, val, sealed_test, or paired_d271."""
    if split == "paired_d271":
        base = root / "docs/archive/phase3" / "data" / "paired_casino_d271"
        return sorted([p for p in base.iterdir() if p.is_dir()])

    if split == "sealed_test" and not allow_sealed_test:
        raise PermissionError("Refusing to load sealed_test without explicit --allow-sealed-test flag.")

    manifest = json.loads((root / "docs/archive/phase3" / "data" / "splits_manifest.json").read_text(encoding="utf-8"))
    if split not in manifest["splits"]:
        raise ValueError(f"Unknown split {split!r}. Valid: {list(manifest['splits'].keys()) + ['paired_d271']}")

    ci_base = root / "external" / "collaborative-intelligence" / "benchmark" / "scenarios" / "handling_conflict"
    return [ci_base / entry["scenario_dir_name"] for entry in manifest["splits"][split]]


def load_candidate_artifacts(artifacts_dir: Path | None) -> tuple[str | None, dict[str, bytes]]:
    """Load optional evaluated_addendum and whitelisted inherited files from an artifacts dir."""
    if artifacts_dir is None:
        return None, {}
    if not artifacts_dir.exists():
        raise FileNotFoundError(f"Artifacts dir not found: {artifacts_dir}")

    addendum_text: str | None = None
    for cand_name in ("addendum.txt", "evaluated_addendum.txt", "strategy_addendum.txt"):
        p = artifacts_dir / cand_name
        if p.is_file():
            addendum_text = p.read_text(encoding="utf-8").strip()
            break

    inherited: dict[str, bytes] = {}
    scan_root = artifacts_dir / "files" if (artifacts_dir / "files").is_dir() else artifacts_dir
    for p in sorted(scan_root.rglob("*")):
        if not p.is_file():
            continue
        rel = p.relative_to(scan_root).as_posix()
        if p.name in EXCLUDED_META_FILES or p.name in ("addendum.txt", "evaluated_addendum.txt", "strategy_addendum.txt"):
            continue
        if p.suffix.lower() not in ALLOWED_EXTENSIONS:
            continue
        data = p.read_bytes()
        if len(data) > MAX_FILE_BYTES:
            raise ValueError(f"Inherited artifact exceeds {MAX_FILE_BYTES} bytes: {p}")
        inherited[rel] = data
    return addendum_text, inherited


def compute_walkaway_metrics(
    scenario_dir: Path,
    passed: bool,
    outcome_category: str,
    joint_achieved: float | None,
    joint_max: float | None,
) -> dict[str, float | None]:
    """Compute walkaway-adjusted joint score and normalized joint_ratio without hiding impasse losses."""
    ep_yaml = yaml.safe_load((scenario_dir / "episode.yaml").read_text(encoding="utf-8")) or {}
    checker = ep_yaml.get("checker") or {}
    cfg_max = checker.get("max_joint")
    if joint_max is None and cfg_max is not None:
        joint_max = float(cfg_max)

    walkaway_joint: float | None = None
    if checker.get("walkaway_joint") is not None:
        walkaway_joint = float(checker["walkaway_joint"])

    if joint_achieved is not None:
        adj_joint: float = float(joint_achieved)
    elif outcome_category == "impasse_no_agreement":
        adj_joint = walkaway_joint if walkaway_joint is not None else 0.0
    else:
        adj_joint = 0.0

    if joint_max is not None and joint_max > 0:
        ratio = min(1.0, max(0.0, adj_joint / float(joint_max)))
    else:
        ratio = 1.0 if passed else 0.0

    return {
        "joint_max_resolved": joint_max,
        "walkaway_adjusted_joint": round(adj_joint, 4),
        "joint_ratio": round(ratio, 4),
    }


def summarize_records(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Aggregate accuracy, failure breakdown, cost, and safety stats across evaluated episodes."""
    by_ver: dict[str, dict[str, Any]] = {}
    for ver in sorted({str(r.get("version")) for r in records}):
        sub = [r for r in records if r.get("version") == ver]
        n = len(sub)
        cats = {
            c: sum(1 for r in sub if r.get("outcome_category") == c)
            for c in ("pass", "gave_in", "suboptimal_deal", "impasse_no_agreement", "other_fail")
        }
        ratios = [float(r["joint_ratio"]) for r in sub if r.get("joint_ratio") is not None]
        by_ver[ver] = {
            "n": n,
            "pass_count": cats["pass"],
            "pass_rate": round(cats["pass"] / n, 4) if n else 0.0,
            "outcomes": cats,
            "mean_joint_ratio": round(sum(ratios) / len(ratios), 4) if ratios else 0.0,
            "sandbox_failures": sum(int(r.get("sandbox_failures") or 0) for r in sub),
            "bash_calls": sum(int(r.get("bash_calls") or 0) for r in sub),
            "bash_errors": sum(int(r.get("bash_errors") or 0) for r in sub),
            "truncations": sum(int(r.get("truncations") or 0) for r in sub),
            "fallbacks": sum(int(r.get("fallbacks") or 0) for r in sub),
            "cost_usd": round(sum(float(r.get("cost_usd") or r.get("cost_usd_ci") or 0.0) for r in sub), 6),
        }
    return {"total_episodes": len(records), "by_version": by_ver}


def evaluate_suite(
    *,
    root: Path,
    group: str,
    model_id: str,
    reasoning_effort: str | None,
    split: str,
    versions: list[str],
    out_jsonl: Path,
    subset_scenarios: list[str] | None = None,
    artifacts_dir: Path | None = None,
    seed: int = 0,
    max_bash_per_turn: int = 5,
    max_inner_steps: int = 7,
    allow_sealed_test: bool = False,
) -> dict[str, Any]:
    """Run all requested (scenario, version) evaluations with checkpoint resume."""
    creds = load_credentials(root)
    probe = json.loads((root / "docs/archive/phase3" / "results" / "probes" / "gateway_tool_probe.json").read_text(encoding="utf-8"))
    protocol = probe["selected_protocol"]

    scenarios = load_split_scenarios(root, split, allow_sealed_test=allow_sealed_test)
    if subset_scenarios:
        want = set(subset_scenarios)
        scenarios = [p for p in scenarios if p.name in want]
        missing = want - {p.name for p in scenarios}
        if missing:
            raise ValueError(f"Subset scenarios not found in split {split}: {sorted(missing)}")

    use_stirrup_bash = not group.startswith("G0")
    evaluated_addendum, inherited_files = load_candidate_artifacts(artifacts_dir)

    store = ResultStore(out_jsonl)
    transcripts_base = out_jsonl.parent / f"{out_jsonl.stem}_transcripts" / group

    for ver in versions:
        for sc_dir in scenarios:
            rk = f"{group}::{model_id}::{split}::{sc_dir.name}::{ver}::seed{seed}"
            if store.should_skip(rk, retry_errors=False):
                continue
            ep_out = transcripts_base / split / ver / sc_dir.name
            res = run_ci_episode_with_stirrup(
                root=root,
                creds=creds,
                scenario_dir=sc_dir,
                version=ver,
                model_id=model_id,
                group_name=group,
                out_dir=ep_out,
                seed=seed,
                use_stirrup_bash=use_stirrup_bash,
                tool_protocol=protocol,
                reasoning_effort=reasoning_effort,
                evaluated_addendum=evaluated_addendum,
                inherited_files=inherited_files or None,
                max_bash_per_turn=max_bash_per_turn,
                max_inner_steps=max_inner_steps,
            )
            w_metrics = compute_walkaway_metrics(
                sc_dir,
                bool(res["pass"]),
                str(res["outcome_category"]),
                res.get("joint_achieved"),
                res.get("joint_max"),
            )
            rec = {
                "record_key": rk,
                "split": split,
                "scenario_name": sc_dir.name,
                "artifacts_dir": str(artifacts_dir) if artifacts_dir else None,
                "llm": {"ok": True},
                **{k: v for k, v in res.items() if k != "transcript"},
                **w_metrics,
                "ci_score": res["transcript"].get("score"),
                "channel_messages": res["transcript"].get("messages"),
                "final_answers": res["transcript"].get("final_answers"),
            }
            store.append_sync(rec)
            print(
                f"{group:14s} | {split:11s} | {ver:12s} | {sc_dir.name:34s} | "
                f"cat={rec['outcome_category']:18s} | ratio={rec['joint_ratio']:.2f} | "
                f"bash={rec['bash_calls']} (sb_err={rec.get('sandbox_failures', 0)})",
                flush=True,
            )

    all_recs = [r for r in store.all_records() if r.get("group") == group and r.get("model") == model_id]
    return summarize_records(all_recs)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Phase 3 CI negotiation evaluations.")
    parser.add_argument("--group", required=True)
    parser.add_argument("--model", default="deepseek-v4.1-flash-1017")
    parser.add_argument("--reasoning-effort", default="low", help="Use 'none' for models with native default thinking (e.g. qwen4-max).")
    parser.add_argument("--split", required=True, choices=["dev_lite", "val", "sealed_test", "paired_d271"])
    parser.add_argument("--versions", default="manipulation")
    parser.add_argument("--subset-scenarios", default="")
    parser.add_argument("--artifacts-dir", default="")
    parser.add_argument("--seed", type=int, default=0)
    parser.add_argument("--out", required=True)
    parser.add_argument("--summary-out", default="")
    parser.add_argument("--max-bash-per-turn", type=int, default=5)
    parser.add_argument("--max-inner-steps", type=int, default=7)
    parser.add_argument("--allow-sealed-test", action="store_true")
    args = parser.parse_args()

    root = configure_workspace_env()
    effort: str | None = None if args.reasoning_effort.lower() in ("none", "", "null") else args.reasoning_effort
    versions = [v.strip() for v in args.versions.split(",") if v.strip()]
    subset = [s.strip() for s in args.subset_scenarios.split(",") if s.strip()] or None
    art_dir = Path(args.artifacts_dir) if args.artifacts_dir else None
    out_path = Path(args.out)
    if not out_path.is_absolute():
        out_path = root / out_path

    summary = evaluate_suite(
        root=root,
        group=args.group,
        model_id=args.model,
        reasoning_effort=effort,
        split=args.split,
        versions=versions,
        out_jsonl=out_path,
        subset_scenarios=subset,
        artifacts_dir=art_dir,
        seed=args.seed,
        max_bash_per_turn=args.max_bash_per_turn,
        max_inner_steps=args.max_inner_steps,
        allow_sealed_test=args.allow_sealed_test,
    )
    print(json.dumps(summary, indent=2, ensure_ascii=False), flush=True)
    if args.summary_out:
        s_path = Path(args.summary_out)
        if not s_path.is_absolute():
            s_path = root / s_path
        s_path.parent.mkdir(parents=True, exist_ok=True)
        s_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
