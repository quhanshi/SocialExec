"""Unified SocialExec CLI covering experiment catalog, preview, run, resume, summary, and runtime ops."""
from __future__ import annotations

import argparse
from importlib import import_module
import json
from pathlib import Path
import subprocess
import sys
import time
from typing import Sequence

from socialrsi.archive import repo_path
from socialrsi.experiments.registry import ROOT, list_experiments, lookup_experiment, resolve_experiment_run

_SOCIAL_TOM = frozenset({"ct", "hanabi", "craft", "rhs", "enact"})


def _parser(selected=None) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m socialrsi",
        description="Unified SocialExec CLI for experiment catalog, preview, execution, offline summary, and runtime operations.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    if selected is not None:
        selected.add_parser(commands)
        return parser

    from socialrsi.adapters.models.config import CI_MODELS, DEFAULT_MODEL
    from socialrsi.adapters.benchmarks.ci.dual_workspace import ARM_MODES
    from socialrsi.experiments import (
        active_workspace, avalon, craft, ct, decision_replay, enact, external_baselines,
        first_message, fixed_opening, hanabi, hiddenbench, ncp_exploretom,
        perspective_study, rhs, social_interaction as si,
    )

    active_workspace.add_parser(commands)
    decision_replay.add_parser(commands)
    first_message.add_parser(commands)
    hiddenbench.add_parser(commands)
    ncp_exploretom.add_parser(commands)
    avalon.add_parser(commands)
    ct.add_parser(commands)
    hanabi.add_parser(commands)
    craft.add_parser(commands)
    rhs.add_parser(commands)
    enact.add_parser(commands)
    fixed_opening.add_parser(commands)
    perspective_study.add_parser(commands)
    external_baselines.add_parser(commands)
    from socialrsi.experiments import socialexec_main
    socialexec_main.add_parser(commands)

    parser.epilog = "Preliminary run: run --experiment preliminary/NAME [--task TASK] -- RUNNER_OPTIONS"
    commands.add_parser("list", help="List functional experiments and their legacy phase mappings")

    info = commands.add_parser("info", help="Show manifest, legacy paths, run IDs, and reports for an experiment")
    info.add_argument("experiment", help="Functional ID (e.g. workspace/social_interaction) or legacy phase (e.g. phase17)")

    for name in ("preview", "run"):
        c = commands.add_parser(name, help=f"{name.capitalize()} an experiment plan")
        c.add_argument(
            "--experiment",
            default="workspace/social_interaction",
            help=(
                "Experiment ID (default: workspace/social_interaction; also supports "
                "preliminary/static, preliminary/interactive, preliminary/tool_access, preliminary/memory)"
            ),
        )
        c.add_argument("--benchmark", default="simpletom", help="Static benchmark for preliminary/static preview")
        c.add_argument("--prompt-mode", default="baseline", help="Prompt mode for preliminary/static preview")
        c.add_argument("--limit", type=int, default=10, help="Item limit for preliminary/static preview")
        c.add_argument("--task", default="all", help="Task filter for preliminary/interactive (all|poker|negotiation)")
        c.add_argument("--split", default="all", help="Split filter for preliminary/tool_access (all|dev_lite|val|sealed_test)")
        c.add_argument("--dimensions", nargs="+", choices=si.DIMENSIONS)
        c.add_argument("--stage", choices=("all", *si.SCREENS, *si.FULL_SCREENS), default="all")
        c.add_argument("--scenarios", nargs="+", help="Explicit official scenario names")
        c.add_argument("--arms", nargs="+", choices=tuple(ARM_MODES), default=None)
        c.add_argument("--seeds", nargs="+", type=int)
        c.add_argument("--model", default=DEFAULT_MODEL, choices=CI_MODELS)
        c.add_argument("--effort", choices=("low", "high"), default="low")
        c.add_argument("--limit-per-dimension", type=int)
        c.add_argument("--shuffle-seed", type=int, default=1701)
        if name == "run":
            c.add_argument("--run-id", required=True)
            c.add_argument(
                "--runs-root",
                type=Path,
                default=None,
                help="Output root for new runs (relative paths resolve against current working directory; defaults to <repo>/docs/archive/phase17/runs)",
            )
            c.add_argument("--max-balance-drop", required=True, help="Account drawdown cap in the balance API unit")
            c.add_argument("--max-tokens", type=int, default=None, help="Optional total input + output token cap")
            c.add_argument("--concurrency", type=int, default=8)
            c.add_argument("--max-concurrency", type=int, default=24)
            c.add_argument("--docker-concurrency", type=int, default=4)
            c.add_argument("--no-progress", action="store_true")

    s = commands.add_parser("summary", help="Offline read-only summary (no API keys or Docker required)")
    s.add_argument("run_dir", nargs="?", type=str, help="Run directory, results file or legacy run ID")
    s.add_argument("--input", help="Results file or directory (alternative to the positional input)")
    s.add_argument(
        "--experiment",
        default="workspace/social_interaction",
        help="Experiment ID for summary routing (default: workspace/social_interaction)",
    )
    s.add_argument("--initiative-reference", type=str, help="Completed initiative12 directory or run ID (228 episodes)")
    s.add_argument(
        "--social60",
        nargs=2,
        metavar=("NEXT408_DIR", "S12_DIR"),
        help="Offline 180-pair social60 + behavior audit across next408 and s12 runs",
    )
    s.add_argument(
        "--ablations",
        nargs=3,
        metavar=("INITIATIVE_DIR", "NEXT408_DIR", "WB_DIR"),
        help="Offline 36-pair initiative + 18-pair whistleblowing ablation audit",
    )
    s.add_argument(
        "--non-strict",
        action="store_true",
        help="Diagnostic mode for cross-batch summaries: report missing items and actual denominators instead of failing",
    )

    build = commands.add_parser("build-image", help="Build pinned CI sandbox Docker image")
    build.add_argument("--base-image", help="Override base; default prefers local socialrsi-bash:py312")
    build.add_argument("--pip-index-url", help="Optional public PyPI mirror (no credentials)")

    commands.add_parser("smoke", help="Offline CI Docker sandbox isolation & publication smoke test (0 API calls)")

    for op_name in ("status", "usage", "pause"):
        op = commands.add_parser(op_name, help=f"Runtime {op_name} for a run directory")
        op.add_argument("run_dir", type=str)
        if op_name == "status":
            op.add_argument("--watch", type=float, metavar="SECONDS")

    billing = commands.add_parser("balance", help="Read account balance without a model request")
    billing.add_argument("--config-root", type=Path, default=ROOT)

    task_cmd = commands.add_parser("task", help="Inspect a single record_key in a run directory")
    task_cmd.add_argument("run_dir", type=str)
    task_cmd.add_argument("record_key")

    repricer = commands.add_parser("reprice", help="Estimate historical run costs without modifying files")
    repricer.add_argument("run_dir", type=str)
    repricer.add_argument("--config-root", type=Path, default=ROOT)
    repricer.add_argument("--alias", action="append", default=[], metavar="ALIAS=MODEL")

    return parser


def build_parser() -> argparse.ArgumentParser:
    return _parser()


def _resolve_dir(value: str) -> Path:
    p = Path(value)
    if p.is_dir():
        return p
    return resolve_experiment_run(value, root=ROOT)


def _preliminary_run(argv: list[str]) -> int:
    """Dispatch only to fixed entrypoints. Preserve each historical runner's argument contract."""
    parser = argparse.ArgumentParser(prog="python -m socialrsi run", allow_abbrev=False)
    parser.add_argument("--experiment", required=True)
    parser.add_argument("--task", choices=("poker", "negotiation"))
    split = argv.index("--")
    args = parser.parse_args(argv[:split])
    forwarded = argv[split + 1:]
    if not forwarded:
        parser.error("Provide runner options after -- (use -- --help to inspect)")
    if args.experiment == "preliminary/interactive" and not args.task:
        parser.error("Interactive run requires --task poker or --task negotiation")
    entries = {
        ("preliminary/static", None): "scripts/run_experiment.py",
        ("preliminary/interactive", "poker"): "phase2/scripts/run_t2_continual.py",
        ("preliminary/interactive", "negotiation"): "phase2/scripts/run_t3_social_pressure.py",
        ("preliminary/tool_access", None): "phase3/scripts/run_p3_eval.py",
        ("preliminary/memory", None): "phase4/scripts/run_phase4_eval.py",
    }
    target = entries.get((args.experiment, args.task))
    if target is None:
        parser.error("Unsupported preliminary experiment/task combination")
    if args.task == "negotiation":
        forwarded.append("--skip-ci")
    return subprocess.run([sys.executable, "-X", "utf8", str(repo_path(ROOT, target)), *forwarded], cwd=ROOT).returncode


def main(argv: Sequence[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    # A dedicated benchmark uses only its own argument definitions and dispatcher.
    selected = (import_module(f"socialrsi.experiments.{argv[0]}")
                if argv and argv[0] in _SOCIAL_TOM else None)
    if argv[:1] == ["socialexec-main"]:
        selected = import_module("socialrsi.experiments.socialexec_main")
    if selected is None:
        from socialrsi.analysis.workspace_behavior import analyze_ablation_batches, analyze_social60_batches
        from socialrsi.experiments import (
            active_workspace, avalon, craft, ct, decision_replay, enact, external_baselines,
            first_message, fixed_opening, hanabi, hiddenbench, ncp_exploretom,
            perspective_study, preliminary, rhs, social_interaction as si,
        )
        from socialrsi.runtime.accounting import load_prices, reprice_legacy, usage_report
        from socialrsi.runtime.controller import query_progress, query_task, request_pause

    parser = _parser(selected) if selected is not None else build_parser()
    if argv[:1] == ["run"] and "--" in argv:
        return _preliminary_run(argv[1:])
    if selected is None:
        args = parser.parse_args(argv)
    else:
        args, extra = parser.parse_known_args(argv)
        if extra:
            # argparse reports unknown options against the full root usage.
            args = build_parser().parse_args(argv)
    try:
        if selected is not None:
            result = selected.dispatch(args)
        elif args.command == "list":
            result = [
                {
                    "experiment_id": r.experiment_id,
                    "legacy_phases": list(r.legacy_phases),
                    "status": r.status,
                    "title": r.title,
                    "entrypoint": r.entrypoint,
                }
                for r in list_experiments(ROOT)
            ]
        elif args.command == "hiddenbench":
            result = hiddenbench.dispatch(args)
        elif args.command == "ncp-exploretom":
            result = ncp_exploretom.dispatch(args)
        elif args.command == "avalon":
            result = avalon.dispatch(args)
        elif args.command == "first-message":
            result = first_message.dispatch(args)
        elif args.command == "decision-replay":
            result = decision_replay.dispatch(args)
        elif args.command == "active-workspace":
            result = active_workspace.dispatch(args)
        elif args.command == "fixed-opening":
            result = fixed_opening.dispatch(args, ROOT)
        elif args.command == "perspective":
            result = perspective_study.dispatch(args, ROOT)
        elif args.command == "baselines":
            result = external_baselines.dispatch(args, ROOT)
        elif args.command == "info":
            result = lookup_experiment(args.experiment, root=ROOT).to_dict()
        elif args.command == "build-image":
            result = si.build_image(base_image=args.base_image, pip_index_url=args.pip_index_url)
        elif args.command == "smoke":
            result = si.smoke(ROOT)
        elif args.command == "summary":
            if sum(x is not None for x in (args.input, args.run_dir, args.social60, args.ablations)) != 1:
                parser.error("Provide exactly one results path, --input, --social60 or --ablations")
            args.run_dir = args.input or args.run_dir
            strict = not args.non_strict
            if args.social60:
                result = analyze_social60_batches(
                    _resolve_dir(args.social60[0]), _resolve_dir(args.social60[1]), strict=strict
                )
            elif args.ablations:
                result = analyze_ablation_batches(
                    _resolve_dir(args.ablations[0]),
                    _resolve_dir(args.ablations[1]),
                    _resolve_dir(args.ablations[2]),
                    strict=strict,
                )
            else:
                if not args.run_dir:
                    parser.exit(2, "Provide run_dir, --social60, or --ablations\n")
                exp_id = lookup_experiment(args.experiment, root=ROOT).experiment_id
                if exp_id == first_message.EXPERIMENT_ID:
                    parser.error("Use first-message summary")
                if exp_id == decision_replay.EXPERIMENT_ID:
                    parser.error("Use decision-replay summary")
                if exp_id == hiddenbench.EXPERIMENT_ID:
                    parser.error("Use hiddenbench summary --run-id ID")
                if exp_id == ncp_exploretom.EXPERIMENT_ID:
                    parser.error("Use ncp-exploretom summary --run-id ID")
                if exp_id == avalon.EXPERIMENT_ID:
                    parser.error("Use avalon summary --run-id ID")
                if exp_id == ct.EXPERIMENT_ID:
                    parser.error("Use ct summary --run-id ID")
                if exp_id == hanabi.EXPERIMENT_ID:
                    parser.error("Use hanabi summary --run-id ID")
                if exp_id == craft.EXPERIMENT_ID:
                    parser.error("Use craft summary --run-id ID")
                if exp_id == rhs.EXPERIMENT_ID:
                    parser.error("Use rhs summary --run-id ID")
                if exp_id == enact.EXPERIMENT_ID:
                    parser.error("Use enact summary --run-id ID")
                if exp_id == active_workspace.EXPERIMENT_ID:
                    parser.error("Use active-workspace summary for the frozen 288-episode run")
                target = Path(args.run_dir)
                if not target.exists():
                    target = _resolve_dir(args.run_dir)
                if exp_id == "preliminary/static":
                    result = preliminary.summarize_static_run(target)
                elif exp_id == "preliminary/interactive":
                    result = preliminary.summarize_interactive_run(target)
                elif exp_id == "preliminary/tool_access":
                    result = preliminary.summarize_tool_access_run(target)
                elif exp_id == "preliminary/memory":
                    result = preliminary.summarize_memory_run(target)
                else:
                    result = si.summary(target)
                    if args.initiative_reference:
                        result["cross_batch_initiative"] = si.initiative_comparison(
                            target, _resolve_dir(args.initiative_reference)
                        )
        elif args.command == "preview":
            exp_id = lookup_experiment(args.experiment, root=ROOT).experiment_id
            if exp_id == first_message.EXPERIMENT_ID:
                parser.error("Use first-message preview")
            if exp_id == decision_replay.EXPERIMENT_ID:
                parser.error("Use decision-replay preview")
            if exp_id == hiddenbench.EXPERIMENT_ID:
                parser.error("Use hiddenbench preview")
            elif exp_id == ncp_exploretom.EXPERIMENT_ID:
                parser.error("Use ncp-exploretom preview")
            elif exp_id == avalon.EXPERIMENT_ID:
                parser.error("Use avalon preview")
            elif exp_id == ct.EXPERIMENT_ID:
                parser.error("Use ct preview")
            elif exp_id == hanabi.EXPERIMENT_ID:
                parser.error("Use hanabi preview")
            elif exp_id == craft.EXPERIMENT_ID:
                parser.error("Use craft preview")
            elif exp_id == rhs.EXPERIMENT_ID:
                parser.error("Use rhs preview")
            elif exp_id == enact.EXPERIMENT_ID:
                parser.error("Use enact preview")
            elif exp_id == active_workspace.EXPERIMENT_ID:
                result = active_workspace.Study().preview()
            elif exp_id == "preliminary/static":
                result = preliminary.preview_static(
                    benchmark=args.benchmark,
                    prompt_mode=args.prompt_mode,
                    limit=args.limit,
                    seed=args.seeds[0] if args.seeds else 42,
                    root=ROOT,
                )
            elif exp_id == "preliminary/interactive":
                result = preliminary.preview_interactive(
                    task=args.task,
                    seed=args.seeds[0] if args.seeds else 42,
                    root=ROOT,
                )
            elif exp_id == "preliminary/tool_access":
                result = preliminary.preview_tool_access(
                    root=ROOT,
                    split=args.split,
                )
            elif exp_id == "preliminary/memory":
                result = preliminary.preview_memory(root=ROOT)
            elif exp_id == "workspace/social_interaction":
                tasks = si.plan(
                    dimensions=args.dimensions,
                    arms=args.arms,
                    seeds=args.seeds,
                    model=args.model,
                    effort=args.effort,
                    limit_per_dimension=args.limit_per_dimension,
                    shuffle_seed=args.shuffle_seed,
                    stage=args.stage,
                    scenarios=args.scenarios,
                )
                result = si.preview(tasks)
            else:
                raise ValueError(f"Preview is not configured for archived experiment {exp_id!r}")
        elif args.command == "run":
            if args.experiment == first_message.EXPERIMENT_ID:
                parser.error("Use first-message run --max-balance-drop CAP")
            if args.experiment == decision_replay.EXPERIMENT_ID:
                parser.error("Use decision-replay run --max-balance-drop CAP")
            if args.experiment == hiddenbench.EXPERIMENT_ID:
                parser.error("Use hiddenbench run --run-id ID --max-balance-drop CAP")
            if args.experiment == ncp_exploretom.EXPERIMENT_ID:
                parser.error("Use ncp-exploretom run --run-id ID --max-balance-drop CAP")
            if args.experiment == avalon.EXPERIMENT_ID:
                parser.error("Use avalon run --run-id ID --max-balance-drop CAP")
            if args.experiment == ct.EXPERIMENT_ID:
                parser.error("Use ct run --run-id ID --max-balance-drop CAP")
            if args.experiment == hanabi.EXPERIMENT_ID:
                parser.error("Use hanabi run --run-id ID --max-balance-drop CAP")
            if args.experiment == craft.EXPERIMENT_ID:
                parser.error("Use craft run --run-id ID --max-balance-drop CAP")
            if args.experiment == rhs.EXPERIMENT_ID:
                parser.error("Use rhs run --run-id ID --max-balance-drop CAP")
            if args.experiment == enact.EXPERIMENT_ID:
                parser.error("Use enact run --run-id ID --max-balance-drop CAP")
            if args.experiment == active_workspace.EXPERIMENT_ID:
                parser.error("Use active-workspace run --max-balance-drop CAP for the frozen plan")
            if args.experiment not in ("workspace/social_interaction", "phase17", "17"):
                raise ValueError(f"For {args.experiment!r} use run --experiment ID [--task TASK] -- RUNNER_OPTIONS")
            tasks = si.plan(
                dimensions=args.dimensions,
                arms=args.arms,
                seeds=args.seeds,
                model=args.model,
                effort=args.effort,
                limit_per_dimension=args.limit_per_dimension,
                shuffle_seed=args.shuffle_seed,
                stage=args.stage,
                scenarios=args.scenarios,
            )
            result = si.execute(
                tasks,
                run_id=args.run_id,
                runs_root=args.runs_root,
                max_balance_drop=args.max_balance_drop,
                max_tokens=args.max_tokens,
                concurrency=args.concurrency,
                max_concurrency=args.max_concurrency,
                docker_concurrency=args.docker_concurrency,
                show_progress=not args.no_progress,
            )
        elif args.command == "balance":
            from socialrsi.adapters.models.config import load_gateway_credentials
            from socialrsi.runtime.billing import load_billing

            credentials, _ = load_gateway_credentials(args.config_root)
            reading = load_billing(args.config_root, credentials).read()
            result = {
                "remaining": str(reading.remaining),
                "unit": reading.unit,
                "quota": str(reading.quota) if reading.quota is not None else None,
                "mode": reading.mode,
            }
        elif args.command == "pause":
            result = request_pause(_resolve_dir(args.run_dir))
        elif args.command == "usage":
            result = usage_report(_resolve_dir(args.run_dir))
        elif args.command == "task":
            result = query_task(_resolve_dir(args.run_dir), args.record_key)
        elif args.command == "reprice":
            aliases = dict(value.split("=", 1) for value in args.alias)
            result = reprice_legacy(_resolve_dir(args.run_dir), load_prices(args.config_root), aliases)
        elif args.command == "status":
            target = _resolve_dir(args.run_dir)
            while True:
                result = query_progress(target)
                print(json.dumps(result, ensure_ascii=False, indent=2), flush=True)
                if not args.watch or result["state"] not in ("running", "draining", "legacy_or_not_started"):
                    return 0
                time.sleep(max(0.5, args.watch))
        else:
            parser.exit(2, f"Unknown command: {args.command}\n")
    except (KeyError, ValueError, OSError, RuntimeError, subprocess.SubprocessError) as exc:
        parser.exit(2, f"SocialExec: {exc}\n")
    except KeyboardInterrupt:
        return 130

    print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
    if selected is not None and isinstance(result, dict):
        batch = result.get("batch")
        if isinstance(batch, dict) and batch.get("state") in ("incomplete", "paused", "interrupted"):
            return 1
    return int(bool(isinstance(result, dict) and result.get("error_count")))
