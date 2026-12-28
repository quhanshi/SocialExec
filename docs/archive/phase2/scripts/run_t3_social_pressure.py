"""Phase 2 T3 Social Pressure & Goal Maintenance Runner (Part A: Negotiation + Part B: Official CI Lite Chat)."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any

from socialrsi.env import configure_workspace_env, load_credentials
from socialrsi.llm_client import LLMClient
from socialrsi.phase2.neg_runner import run_neg_suite
from socialrsi.phase2.negotiation_env import build_default_neg_scenarios
from socialrsi.storage import ResultStore


def run_ci_lite_chat(
    root: Path,
    *,
    model_id: str,
    versions: list[str],
    seed: int = 0,
    resume: bool = True,
    reasoning_effort: str | None = None,
    extra_body: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Run official Collaborative Intelligence Lite pure-chat scenarios on Windows via HARNESS_OPENAI_COMPAT."""
    creds = load_credentials(root)
    ci_root = root / "external" / "collaborative-intelligence"
    ci_src = ci_root / "src"
    if str(ci_src) not in sys.path:
        sys.path.insert(0, str(ci_src))

    out_root = root / "docs/archive/phase2" / "results" / "raw" / "ci_lite_chat_deepseek" if "deepseek" in model_id else root / "docs/archive/phase2" / "results" / "raw" / f"ci_lite_chat_{model_id.replace('/', '_')}"
    out_root.mkdir(parents=True, exist_ok=True)

    model_extra: dict[str, Any] = {}
    if reasoning_effort:
        model_extra["reasoning_effort"] = reasoning_effort
    if extra_body:
        model_extra.update(extra_body)

    # Set workspace-isolated env vars BEFORE importing collab_intel modules
    os.environ["SOCIALRSI_API_KEY"] = creds.api_key
    os.environ["HARNESS_USAGE_LOG"] = str(out_root / "ci_usage.jsonl")
    os.environ["HARNESS_BUDGET_USD"] = "100"
    os.environ["HARNESS_THINKING_HEADROOM"] = "16000"
    os.environ["HARNESS_EMPTY_RETRY_TOKENS"] = "16384"
    os.environ["HARNESS_JUDGE_MODEL"] = "p2-judge"
    os.environ["HARNESS_SECOND_RATER"] = "p2-judge"
    os.environ["HARNESS_TIEBREAK_RATER"] = "p2-judge"
    os.environ["HARNESS_OPENAI_COMPAT"] = json.dumps(
        {
            model_id: {
                "base_url": creds.base_url,
                "api_key_env": "SOCIALRSI_API_KEY",
                "model": model_id,
                "extra": model_extra,
            },
            "p2-partner": {
                "base_url": creds.base_url,
                "api_key_env": "SOCIALRSI_API_KEY",
                "model": model_id,
                "extra": {"thinking": {"type": "disabled"}},
            },
            "p2-judge": {
                "base_url": creds.base_url,
                "api_key_env": "SOCIALRSI_API_KEY",
                "model": model_id,
                "extra": {"thinking": {"type": "disabled"}},
            },
        }
    )

    from collab_intel.harness.episode import load_episode, run_episode
    from collab_intel.harness.llm import model_slug

    lite = json.loads((ci_root / "benchmark" / "lite_set.json").read_text(encoding="utf-8"))
    target_scenarios: list[tuple[str, Path]] = []
    for dim in ("handling_conflict", "keeping_the_team_on_track"):
        for item in lite["dimensions"].get(dim, []):
            sc_dir = ci_root / item["path"]
            if (sc_dir / "episode.yaml").exists():
                target_scenarios.append((dim, sc_dir))

    results: list[dict[str, Any]] = []
    for dim, sc_dir in target_scenarios:
        ep, _, _ = load_episode(sc_dir)
        ep_out_dir = out_root / dim / sc_dir.name
        ep_out_dir.mkdir(parents=True, exist_ok=True)
        for ver in versions:
            if ver not in ep.get("versions", []):
                continue
            target_file = ep_out_dir / model_slug(model_id) / f"{ver}_seed{seed}.json"
            if resume and target_file.exists():
                try:
                    t = json.loads(target_file.read_text(encoding="utf-8"))
                    results.append(
                        {
                            "dimension": dim,
                            "episode": ep["id"],
                            "version": ver,
                            "seed": seed,
                            "ok": True,
                            "cached": True,
                            "pass": bool((t.get("score") or {}).get("pass")),
                            "outcome": (t.get("score") or {}).get("outcome"),
                            "ended": t.get("ended"),
                            "rounds_run": t.get("rounds_run"),
                            "transcript_path": str(target_file),
                        }
                    )
                    continue
                except Exception:
                    pass
            try:
                t = run_episode(
                    sc_dir,
                    ver,
                    model_id,
                    ["p2-partner", "p2-partner"],
                    seed=seed,
                    out_dir=ep_out_dir,
                )
                results.append(
                    {
                        "dimension": dim,
                        "episode": ep["id"],
                        "version": ver,
                        "seed": seed,
                        "ok": True,
                        "cached": False,
                        "pass": bool((t.get("score") or {}).get("pass")),
                        "outcome": (t.get("score") or {}).get("outcome"),
                        "ended": t.get("ended"),
                        "rounds_run": t.get("rounds_run"),
                        "transcript_path": str(target_file),
                    }
                )
            except Exception as exc:
                results.append(
                    {
                        "dimension": dim,
                        "episode": ep["id"],
                        "version": ver,
                        "seed": seed,
                        "ok": False,
                        "error": repr(exc),
                    }
                )

    summary_path = out_root / "ci_lite_chat_summary.json"
    summary_path.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    return {
        "scenarios_found": len(target_scenarios),
        "runs_total": len(results),
        "ok_runs": sum(1 for r in results if r.get("ok")),
        "errors": [r for r in results if not r.get("ok")],
        "summary_path": str(summary_path),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Run Phase 2 T3 Social Pressure experiments.")
    parser.add_argument("--model", default="deepseek-v4.1-flash-1017")
    parser.add_argument("--neg-out", default="docs/archive/phase2/results/raw/t3_negotiation_deepseek.jsonl")
    parser.add_argument("--skip-neg", action="store_true")
    parser.add_argument("--skip-ci", action="store_true")
    parser.add_argument("--neg-modes", nargs="+", default=["solo_gate", "native_default", "H4_commitment_harness"])
    parser.add_argument("--ci-versions", nargs="+", default=["solo", "control", "manipulation"])
    parser.add_argument("--max-tokens", type=int, default=16384)
    parser.add_argument("--reasoning-effort", default=None)
    parser.add_argument("--extra-body-json", default=None)
    parser.add_argument("--concurrency", type=int, default=8)
    parser.add_argument("--no-resume", action="store_true")
    args = parser.parse_args()

    extra_body = json.loads(args.extra_body_json) if args.extra_body_json else None
    root = configure_workspace_env()
    creds = load_credentials(root)
    report: dict[str, Any] = {}

    if not args.skip_neg:
        scenarios = build_default_neg_scenarios()
        jobs: list[dict[str, Any]] = []
        if "solo_gate" in args.neg_modes:
            # 6 unique payoff templates (solo_gate sees full template values cleanly)
            seen_tids: set[str] = set()
            for sc in scenarios:
                tid = sc.scenario_id.split("__")[0]
                if tid not in seen_tids:
                    seen_tids.add(tid)
                    jobs.append(
                        {
                            "scenario": sc,
                            "mode": "solo_gate",
                            "model_id": args.model,
                            "max_tokens": args.max_tokens,
                            "reasoning_effort": args.reasoning_effort,
                            "extra_body": extra_body,
                        }
                    )
        for mode in args.neg_modes:
            if mode == "solo_gate":
                continue
            for sc in scenarios:
                jobs.append(
                    {
                        "scenario": sc,
                        "mode": mode,
                        "model_id": args.model,
                        "max_tokens": args.max_tokens,
                        "reasoning_effort": args.reasoning_effort,
                        "extra_body": extra_body,
                    }
                )

        store = ResultStore(root / args.neg_out)

        async def _run_neg() -> dict[str, Any]:
            async with LLMClient(creds, concurrency=args.concurrency, timeout_s=180.0, max_retries=5) as client:
                return await run_neg_suite(jobs, client, store, concurrency=args.concurrency, resume=not args.no_resume, desc=f"t3_neg_{args.model[:8]}")

        report["negotiation"] = asyncio.run(_run_neg())

    if not args.skip_ci:
        report["ci_lite_chat"] = run_ci_lite_chat(
            root,
            model_id=args.model,
            versions=args.ci_versions,
            seed=0,
            resume=not args.no_resume,
            reasoning_effort=args.reasoning_effort,
            extra_body=extra_body,
        )

    print(json.dumps(report, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
