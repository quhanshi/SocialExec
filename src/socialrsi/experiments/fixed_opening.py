"""Study A. Fixed Base openings in information-sharing chat, then live official CI episodes."""
from __future__ import annotations

import csv
from dataclasses import replace
import json
from pathlib import Path
from random import Random

from socialrsi.adapters.benchmarks.ci.dual_workspace import interface_note
from socialrsi.adapters.benchmarks.ci.opening import Opening, OpeningReplay, digest
from socialrsi.agents.registry import RegisteredTool, ToolRegistry
from socialrsi.core.models import BudgetPolicy
from socialrsi.experiments import opening_study as shared_opening
from socialrsi.experiments import social_interaction as si
from socialrsi.experiments.workspace_budget import MAX_TOKENS_PER_CALL

STUDY = "workspace/fixed_opening_v1"
DIMENSION = "sharing_and_seeking_information"
ARMS = ("skill", "reflection", "scratch", "notes")
SOURCES = ("p17_next408_v1", "p17_social60_s12_v1")
POLICY = BudgetPolicy(protocol_version="strict_tool_v2", max_private_steps_per_turn=4,
                      max_model_calls_per_turn=5, max_tool_calls_per_turn=8, max_subcalls_per_turn=0,
                      max_tokens_per_call=MAX_TOKENS_PER_CALL, max_total_tokens_per_turn=65536)
OPENINGS_SHA256 = "c7d724c2193179f05e89cc7522adf49fcfa63e7924a406f1805850f2c7c52350"


def _reflect(args, ctx):
    text = args.get("thought")
    if not isinstance(text, str) or not text.strip():
        return {"ok": False, "error": "Expected a nonempty thought"}
    return {"ok": True}


def conditions():
    reflection = RegisteredTool(
        name="private_reflect", handler=_reflect,
        definition={"name": "private_reflect", "description": "Think privately about this turn. Nothing is sent or saved.",
                    "input_schema": {"type": "object", "properties": {"thought": {"type": "string"}},
                                     "required": ["thought"], "additionalProperties": False}},
        interface_note="Optional PRIVATE reflection: private_reflect lets you think in writing within this turn only. "
                       "Up to 4 private tool steps per turn. To post your one message, reply with plain text and no "
                       "tool calls. Text accompanying tool calls stays private.",
    )
    notes = interface_note("chat_notes")
    scratch = notes.replace("across turns in this episode", "only within this turn. All files are cleared after each turn")
    if scratch == notes:
        raise ValueError("Check workspace lifecycle instructions")
    return {"skill": si.ChatCondition("skill"),
            "reflection": si.ChatCondition("skill", ToolRegistry((reflection,))),
            "scratch": si.ChatCondition("notes", turn_local_notes=True, interface=scratch),
            "notes": si.ChatCondition("notes")}


def base_tasks(root):
    with (root / "docs/research/social60.csv").open(encoding="utf-8-sig", newline="") as f:
        names = sorted({r["scenario"] for r in csv.DictReader(f)
                        if r["dimension"] == DIMENSION and r["env"] == "chat" and r["partner_first"] == "1"})
    tasks = si.plan(root=root, dimensions=[DIMENSION], scenarios=names, seeds=[0, 1, 2], arms=["base"])
    if len(names) != 11 or len(tasks) != 33:
        raise ValueError("Study A requires exactly 11 scenarios x 3 seeds")
    return sorted(tasks, key=lambda t: (t.scenario, t.seed))


def load_openings(root: Path, source_root: Path):
    return shared_opening.load_base_openings(base_tasks(root), root=root, source_root=source_root, sources=SOURCES)


def build(root, source_root):
    bases, openings = load_openings(root, source_root)
    configs = si.load_role_config(root)[0]
    for role in ("partner_config", "judge_config"):
        if (configs[role]["model"], configs[role]["reasoning_effort"]) != (bases[0].model, "low"):
            raise ValueError(f"Study A requires Flash low for {role}")
    sources = shared_opening.build_opening_sources(bases, openings, sources=SOURCES)
    if digest(sources) != OPENINGS_SHA256 or sum(o["partner_first"] for o in sources) != 22:
        raise ValueError(f"Base opening identity mismatch: {digest(sources)}")
    tasks = [replace(t, arm=a) for t in bases for a in ARMS]
    Random(1701).shuffle(tasks)
    protocol = {"primary": "notes_minus_scratch", "openings": sources, "sources_sha256": OPENINGS_SHA256,
                "implementation_sha256": si.sha(Path(__file__)), "shuffle_seed": 1701}
    study = si.ChatStudy(STUDY, conditions(), POLICY, protocol,
                         lambda task, skill: OpeningReplay(openings[task.scenario, task.seed], skill))
    return tasks, study


def check_openings(tasks, study, root):
    """Offline only, in its own process. Halt at the first evaluated request in every branch."""
    res = shared_opening.verify_openings_offline(tasks, study, root)
    return {"verified_branches": res["verified_branches"], "openings": res["openings"], "api_calls": 0}


def add_parser(commands):
    parser = commands.add_parser("fixed-opening", help="Study A, 33 Base openings x four conditions")
    parser.add_argument("action", choices=("preview", "check", "history", "run", "summary"))
    parser.add_argument("--source-root", type=Path, help="Parent of the two historical run directories")
    parser.add_argument("--runs-root", type=Path, help="Destination parent for this study")
    parser.add_argument("--run-id", default="opening_a132_v1_1214")
    parser.add_argument("--max-balance-drop")
    parser.add_argument("--concurrency", type=int, default=16)
    parser.add_argument("--max-concurrency", type=int, default=24)


def dispatch(args, root):
    import subprocess
    import sys
    from socialrsi.analysis.fixed_opening import historical_diagnostic, summarize
    from socialrsi.runtime.storage import save_snapshot

    historical = si.resolve_default_runs_root(root, experiment_id=si.EXPERIMENT_ID)
    source = (args.source_root or historical).resolve()
    target = (args.runs_root or historical).resolve() / args.run_id

    def report():
        return summarize(target, study_id=STUDY, arms=ARMS, source_hash=OPENINGS_SHA256, policy=POLICY)

    if args.action == "summary":
        return report()
    tasks, study = build(root, source)
    if args.action == "preview":
        return si.preview_chat_study(tasks, study, root)
    if args.action == "history":
        return {"historical_only": historical_diagnostic([shared_opening.source_task(t, SOURCES) for t in tasks], source, SOURCES)}
    if args.action == "check":
        return check_openings(tasks, study, root)
    if not args.max_balance_drop:
        raise ValueError("run requires --max-balance-drop in the account balance unit")
    si.verify_checkout(root)
    # Keep the preflight's imported CI modules isolated from live model routing.
    subprocess.run([sys.executable, "-X", "utf8", "-m", "socialrsi", "fixed-opening", "check",
                    "--source-root", str(source)], check=True)
    result = si.execute(tasks, root=root, run_id=args.run_id, runs_root=args.runs_root,
                        concurrency=args.concurrency, max_concurrency=args.max_concurrency,
                        max_balance_drop=args.max_balance_drop, chat_study=study)
    if result["state"] == "completed":
        summary = report()
        save_snapshot(target / "fixed_opening_summary.json", summary)
        result["notes_minus_scratch"] = summary["notes_minus_scratch"]
    else:
        result["error_count"] = max(1, result["error_count"])
    return result
