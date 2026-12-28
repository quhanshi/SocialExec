#!/usr/bin/env python3
"""Run an AgentWorld baseline smoke task using SocialRSI credentials without touching upstream files."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List

import yaml

ROOT = Path(__file__).resolve().parents[4]
AW_ROOT = ROOT / "external" / "agentworld"
AW_PYTHON = AW_ROOT / ".venv" / "Scripts" / "python.exe"
SRC_DIR = ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from socialrsi.env import load_credentials  # noqa: E402


def build_agent_yaml(
    *,
    model_name: str,
    reasoning_effort: str | None,
    out_path: Path,
) -> None:
    cfg: Dict[str, Any] = {
        "agent": {
            "name": f"SocialRSI-{model_name}",
            "provider": "custom",
            "llm": {
                "agent_class": "aw_smoke_agent:InstrumentedOpenAIAgent",
                "model": "${MODEL_NAME}",
                "api_key": "${MODEL_API_KEY}",
                "base_url": "${MODEL_BASE_URL}",
                "auth_header": "Authorization",
                **({"reasoning_effort": reasoning_effort} if reasoning_effort else {}),
            },
            "game": {
                "host": "${AGENTWORLD_BASE_URL}",
            },
        }
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(yaml.safe_dump(cfg, sort_keys=False), encoding="utf-8")


def summarize_usage(usage_jsonl: Path) -> Dict[str, Any]:
    if not usage_jsonl.exists():
        return {"calls": 0, "ok_calls": 0, "errors": 0}
    rows: List[Dict[str, Any]] = [
        json.loads(line)
        for line in usage_jsonl.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    ok_rows = [r for r in rows if r.get("ok")]
    err_rows = [r for r in rows if not r.get("ok")]
    by_user: Dict[str, Dict[str, Any]] = {}
    for r in ok_rows:
        u = str(r.get("username") or "unknown")
        b = by_user.setdefault(
            u,
            {
                "calls": 0,
                "prompt_tokens": 0,
                "completion_tokens": 0,
                "reasoning_tokens": 0,
                "cost_usd": 0.0,
            },
        )
        b["calls"] += 1
        b["prompt_tokens"] += int(r.get("prompt_tokens") or 0)
        b["completion_tokens"] += int(r.get("completion_tokens") or 0)
        b["reasoning_tokens"] += int(r.get("reasoning_tokens") or 0)
        b["cost_usd"] += float(r.get("cost_usd") or 0.0)
    return {
        "calls": len(rows),
        "ok_calls": len(ok_rows),
        "errors": len(err_rows),
        "returned_models": sorted({str(r.get("returned_model")) for r in ok_rows if r.get("returned_model")}),
        "prompt_tokens": sum(int(r.get("prompt_tokens") or 0) for r in ok_rows),
        "completion_tokens": sum(int(r.get("completion_tokens") or 0) for r in ok_rows),
        "reasoning_tokens": sum(int(r.get("reasoning_tokens") or 0) for r in ok_rows),
        "total_tokens": sum(int(r.get("total_tokens") or 0) for r in ok_rows),
        "cost_usd": round(sum(float(r.get("cost_usd") or 0.0) for r in ok_rows), 6),
        "mean_llm_latency_s": round(
            sum(float(r.get("latency_s") or 0.0) for r in ok_rows) / max(1, len(ok_rows)),
            4,
        ),
        "by_username": by_user,
        "error_samples": err_rows[:5],
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--task", required=True, help="Relative or absolute path to AgentWorld task YAML")
    parser.add_argument("--output", required=True, help="Output directory for trajectory and logs")
    parser.add_argument("--model", default="deepseek-v4.1-flash-1017")
    parser.add_argument("--reasoning-effort", default="low")
    parser.add_argument("--max-rounds", type=int, default=None)
    parser.add_argument("--game-url", default="http://localhost:7031")
    args = parser.parse_args()

    task_path = Path(args.task)
    if not task_path.is_absolute():
        cand = AW_ROOT / args.task
        task_path = cand if cand.exists() else (ROOT / args.task)
    if not task_path.exists():
        raise FileNotFoundError(f"Task YAML not found: {args.task}")

    out_dir = Path(args.output)
    if not out_dir.is_absolute():
        out_dir = ROOT / args.output
    out_dir.mkdir(parents=True, exist_ok=True)

    creds = load_credentials(ROOT)
    eff = None if args.reasoning_effort.lower() in ("none", "null", "") else args.reasoning_effort

    agent_yaml = out_dir / "agent_config.yaml"
    build_agent_yaml(model_name=args.model, reasoning_effort=eff, out_path=agent_yaml)

    usage_jsonl = out_dir / "llm_usage.jsonl"
    if usage_jsonl.exists():
        usage_jsonl.unlink()

    env = os.environ.copy()
    env["MODEL_NAME"] = args.model
    env["MODEL_BASE_URL"] = creds.base_url
    env["MODEL_API_KEY"] = creds.api_key
    env["AGENTWORLD_BASE_URL"] = args.game_url
    env["AW_USAGE_LOG_PATH"] = str(usage_jsonl)
    env["NO_PROXY"] = "localhost,127.0.0.1,::1"
    # Ensure requests does not fail on socks5h:// when PySocks is absent in external venv.
    if env.get("HTTP_PROXY", "").startswith("socks"):
        env["HTTP_PROXY"] = "http://127.0.0.1:7890"
    if env.get("HTTPS_PROXY", "").startswith("socks"):
        env["HTTPS_PROXY"] = "http://127.0.0.1:7890"
    env.pop("ALL_PROXY", None)

    py_paths = [str(ROOT / "docs/archive/phase8" / "scripts"), str(AW_ROOT / "agents")]
    if env.get("PYTHONPATH"):
        py_paths.append(env["PYTHONPATH"])
    env["PYTHONPATH"] = os.pathsep.join(py_paths)

    cmd = [
        str(AW_PYTHON),
        str(AW_ROOT / "agents" / "run.py"),
        "--task",
        str(task_path),
        "--agent",
        str(agent_yaml),
        "--output",
        str(out_dir),
        "--no-split-screen",
    ]
    if args.max_rounds is not None:
        cmd.extend(["--max-rounds", str(args.max_rounds)])

    t0 = time.perf_counter()
    proc = subprocess.run(
        cmd,
        cwd=str(AW_ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    elapsed_s = round(time.perf_counter() - t0, 2)

    (out_dir / "runner_stdout.log").write_text(proc.stdout, encoding="utf-8")
    (out_dir / "runner_stderr.log").write_text(proc.stderr, encoding="utf-8")

    # Locate trajectory and run official verifier via benchmarks/score.py
    score_out = out_dir / "score_report.json"
    score_cmd = [
        str(AW_PYTHON),
        str(AW_ROOT / "benchmarks" / "score.py"),
        "--suite",
        "main",
        "--trajectories",
        str(out_dir),
        "--output",
        str(score_out),
    ]
    score_proc = subprocess.run(
        score_cmd,
        cwd=str(AW_ROOT),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )

    score_data: Dict[str, Any] = {}
    if score_out.exists():
        score_data = json.loads(score_out.read_text(encoding="utf-8"))

    usage_summary = summarize_usage(usage_jsonl)
    summary = {
        "task_key": task_path.stem,
        "task_path": str(task_path),
        "model": args.model,
        "reasoning_effort": eff,
        "runner_returncode": proc.returncode,
        "scorer_returncode": score_proc.returncode,
        "wall_clock_s": elapsed_s,
        "score_report": score_data,
        "usage": usage_summary,
    }
    (out_dir / "smoke_summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    if proc.returncode != 0:
        sys.exit(proc.returncode)


if __name__ == "__main__":
    main()
