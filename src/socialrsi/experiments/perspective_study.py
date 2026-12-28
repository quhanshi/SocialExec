"""Study B (`workspace/perspective_simulation_v1`): 2x2 same-model perspective simulation & Python tools."""
from __future__ import annotations

import csv
from dataclasses import replace
import json
from pathlib import Path
from random import Random
import subprocess
import sys
import threading
from typing import Sequence
import time

from socialrsi.adapters.benchmarks.ci.docker_runner import image_id
from socialrsi.adapters.benchmarks.ci.dual_adapter import CURRENT, EpisodeScope, chat_call
from socialrsi.adapters.benchmarks.ci.dual_workspace import DualWorkspace, interface_note
from socialrsi.adapters.benchmarks.ci.opening import OpeningReplay, digest
from socialrsi.agents.consult_service import (
    CONSULT_SERVICE_VERSION,
    NEUTRAL_FIRST_TURN_DECISION_TEMPLATE,
    NEUTRAL_FIRST_TURN_DRAFT_INSTRUCTION,
    NEUTRAL_FIRST_TURN_FALLBACK_DECISION,
    PERSPECTIVE_SIMULATE_DUAL_SYSTEM,
    PERSPECTIVE_SIMULATE_SYSTEM,
    SELF_REVIEW_SYSTEM,
    build_consult_registry,
)
from socialrsi.analysis.perspective_study import summarize_perspective_study
from socialrsi.core.models import BudgetPolicy, WorkspaceLimits
from socialrsi.experiments import opening_study as shared_opening
from socialrsi.experiments import social_interaction as si
from socialrsi.experiments.workspace_budget import MAX_TOKENS_PER_CALL
from socialrsi.workspace.python_consult_bridge import execute_bridged_python

STUDY = "workspace/perspective_simulation_v1"
DIMENSION = "emotional_intelligence"
ARMS = ("tool_review", "tool_sim", "python_review", "python_sim")
DIAGNOSTIC_ARMS = ("tool_sim_dual", "python_sim_dual")
ALL_ARMS = ARMS + DIAGNOSTIC_ARMS
SOURCES = ("p17_next408_v1", "p17_social60_s12_v1")
OPENINGS_SHA256 = "c2c8376d9f789e543f594584998b5116b98a6e3abe2cf8991f0fdeaa5757c970"
SHUFFLE_SEED = 1701
DEFAULT_RUN_ID = "perspective_b240_v1_1214"

POLICY = BudgetPolicy(
    protocol_version="strict_forced_first_v1",
    max_private_steps_per_turn=4,
    max_model_calls_per_turn=5,
    max_tool_calls_per_turn=8,
    max_subcalls_per_turn=1,
    reserve_public_closing=True,
    max_tokens_per_call=MAX_TOKENS_PER_CALL,
    max_total_tokens_per_turn=65536,
)

_PYTHON_CONSULT_NOTES = {
    "self_review": (
        " Inside `private_run_python`, you may call `from social import consult; "
        "reply = consult(target=target, candidate=draft, assumptions=[])` to run one isolated "
        "same-model actor-perspective self-review on your unsent draft for a spoken teammate "
        "(at most 1 consult per turn; output is an unverified hypothesis; save any notes explicitly under private/)."
    ),
    "perspective_simulate": (
        " Inside `private_run_python`, you may call `from social import consult; "
        "reply = consult(target=target, candidate=draft, assumptions=[])` to run one isolated "
        "same-model perspective simulation predicting how a spoken teammate might react to your unsent draft "
        "(at most 1 consult per turn; output is an unverified hypothesis; save any notes explicitly under private/)."
    ),
    "perspective_simulate_dual": (
        " Inside `private_run_python`, you may call `from social import consult; "
        "reply = consult(target=target, candidate=draft, assumptions=[])` to run one isolated "
        "same-model dual-branch perspective simulation predicting both a likely neutral reaction and a "
        "worst-case withdrawal reaction (with draft triggers) for a spoken teammate "
        "(at most 1 consult per turn; output is an unverified hypothesis; save any notes explicitly under private/)."
    ),
}


def _validate_arms(arms: Sequence[str]) -> tuple[str, ...]:
    selected = tuple(arms)
    if not selected:
        raise ValueError(f"At least one Study B arm is required; allowed: {ALL_ARMS}")
    if len(set(selected)) != len(selected):
        raise ValueError(f"Duplicate Study B arms specified: {selected!r}")
    invalid = [a for a in selected if a not in ALL_ARMS]
    if invalid:
        raise ValueError(f"Unsupported Study B arms: {invalid!r}; allowed: {ALL_ARMS}")
    return tuple(a for a in ALL_ARMS if a in selected)


def _parse_arms_arg(raw: str | None) -> tuple[str, ...]:
    if not raw:
        return ARMS
    parts = [p.strip() for p in str(raw).split(",") if p.strip()]
    return _validate_arms(parts)


def _detect_manifest_arms(run_dir: Path) -> tuple[str, ...]:
    manifest_path = run_dir / "frozen_manifest.json"
    if not manifest_path.is_file():
        return ARMS
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        seen: list[str] = []
        for t in manifest.get("tasks", []):
            arm = t.get("arm")
            if isinstance(arm, str) and arm in ALL_ARMS and arm not in seen:
                seen.append(arm)
        if seen:
            return tuple(a for a in ALL_ARMS if a in seen)
    except Exception:
        pass
    return ARMS


def conditions(arms: Sequence[str] = ARMS) -> dict[str, si.ChatCondition]:
    """Return ChatConditions for the requested arms (defaults to the frozen 4-arm 2x2 set)."""
    selected = _validate_arms(arms)
    chat_exec_base = interface_note("chat_exec")
    all_conds = {
        "tool_review": si.ChatCondition(
            source_arm="notes",
            tools=build_consult_registry("self_review"),
            forced_first_turn=True,
            consult_view="self_review",
            consult_interface="tool",
        ),
        "tool_sim": si.ChatCondition(
            source_arm="notes",
            tools=build_consult_registry("perspective_simulate"),
            forced_first_turn=True,
            consult_view="perspective_simulate",
            consult_interface="tool",
        ),
        "python_review": si.ChatCondition(
            source_arm="exec",
            interface=chat_exec_base + _PYTHON_CONSULT_NOTES["self_review"],
            forced_first_turn=True,
            consult_view="self_review",
            consult_interface="python",
        ),
        "python_sim": si.ChatCondition(
            source_arm="exec",
            interface=chat_exec_base + _PYTHON_CONSULT_NOTES["perspective_simulate"],
            forced_first_turn=True,
            consult_view="perspective_simulate",
            consult_interface="python",
        ),
        "tool_sim_dual": si.ChatCondition(
            source_arm="notes",
            tools=build_consult_registry("perspective_simulate_dual"),
            forced_first_turn=True,
            consult_view="perspective_simulate_dual",
            consult_interface="tool",
        ),
        "python_sim_dual": si.ChatCondition(
            source_arm="exec",
            interface=chat_exec_base + _PYTHON_CONSULT_NOTES["perspective_simulate_dual"],
            forced_first_turn=True,
            consult_view="perspective_simulate_dual",
            consult_interface="python",
        ),
    }
    return {a: all_conds[a] for a in selected}


def _hard11_scenarios(root: Path) -> list[str]:
    csv_path = root / "docs/research/social60.csv"
    if not csv_path.is_file():
        return []
    out = []
    with csv_path.open(encoding="utf-8-sig", newline="") as f:
        for row in csv.DictReader(f):
            if (
                row.get("dimension") == DIMENSION
                and row.get("seed") == "0"
                and row.get("base") == "0"
                and row.get("skill") == "0"
                and row.get("notes") == "0"
                and row.get("exec") == "0"
            ):
                out.append(row["scenario"])
    return sorted(out)


def base_tasks(root: Path) -> list[si.Task]:
    tasks = si.plan(root=root, dimensions=[DIMENSION], seeds=[0, 1, 2], arms=["base"])
    ordered = sorted(tasks, key=lambda t: (t.scenario, t.seed))
    scenarios = {t.scenario for t in ordered}
    if len(scenarios) != 20 or len(ordered) != 60:
        raise ValueError(f"Study B requires exactly 20 scenarios x 3 seeds = 60 Base openings, got {len(ordered)}")
    return ordered


def load_openings(root: Path, source_root: Path):
    return shared_opening.load_base_openings(base_tasks(root), root=root, source_root=source_root, sources=SOURCES)


def build(root: Path, source_root: Path, *, arms: Sequence[str] = ARMS) -> tuple[list[si.Task], si.ChatStudy]:
    bases, openings = load_openings(root, source_root)
    configs = si.load_role_config(root)[0]
    for role in ("partner_config", "judge_config"):
        if (configs[role]["model"], configs[role]["reasoning_effort"]) != (bases[0].model, "low"):
            raise ValueError(f"Study B requires Flash low for {role}")
    sources = shared_opening.build_opening_sources(bases, openings, sources=SOURCES)
    partner_counts = {0: 0, 1: 0, 2: 0}
    event_partner_counts = {0: 0, 1: 0, 2: 0}
    for t in bases:
        op = openings[t.scenario, t.seed]
        partner_counts[op.partner_count] = partner_counts.get(op.partner_count, 0) + 1
        if op.event_count > 0:
            event_partner_counts[op.partner_count] = event_partner_counts.get(op.partner_count, 0) + 1
    actual_digest = digest(sources)
    if (
        actual_digest != OPENINGS_SHA256
        or partner_counts != {0: 22, 1: 22, 2: 16}
        or event_partner_counts != {0: 2, 1: 2, 2: 2}
    ):
        raise ValueError(
            f"Base opening identity mismatch: digest={actual_digest}, "
            f"partner_counts={partner_counts}, event_partner_counts={event_partner_counts}"
        )
    selected_arms = _validate_arms(arms)
    tasks = [replace(t, arm=a) for t in bases for a in selected_arms]
    Random(SHUFFLE_SEED).shuffle(tasks)
    pkg = root / "src" / "socialrsi"
    prompt_payload = {
        "draft": NEUTRAL_FIRST_TURN_DRAFT_INSTRUCTION,
        "decision": NEUTRAL_FIRST_TURN_DECISION_TEMPLATE,
        "fallback": NEUTRAL_FIRST_TURN_FALLBACK_DECISION,
        "self_review_system": SELF_REVIEW_SYSTEM,
        "perspective_simulate_system": PERSPECTIVE_SIMULATE_SYSTEM,
        "python_notes": {k: _PYTHON_CONSULT_NOTES[k] for k in ("self_review", "perspective_simulate")},
    }
    if any(a in DIAGNOSTIC_ARMS for a in selected_arms):
        prompt_payload["perspective_simulate_dual_system"] = PERSPECTIVE_SIMULATE_DUAL_SYSTEM
        prompt_payload["python_notes_dual"] = _PYTHON_CONSULT_NOTES["perspective_simulate_dual"]
    prompt_hashes = digest(prompt_payload)
    protocol = {
        "version": "perspective_simulation_v1",
        "consult_service_version": CONSULT_SERVICE_VERSION,
        "primary": "sim_minus_review",
        "key_secondary": "python_x_sim_interaction",
        "secondary": "python_minus_tool",
        "bootstrap": {"seed": 1701, "n_boot": 10000, "cluster": "scenario"},
        "openings": sources,
        "sources_sha256": OPENINGS_SHA256,
        "partner_counts": {str(k): v for k, v in sorted(partner_counts.items())},
        "event_partner_counts": {str(k): v for k, v in sorted(event_partner_counts.items())},
        "hard11_diagnostic_scenarios": _hard11_scenarios(root),
        "neutral_prompts_sha256": prompt_hashes,
        "implementation_sha256": {
            "perspective_study": si.sha(Path(__file__)),
            "consult_service": si.sha(pkg / "agents" / "consult_service.py"),
            "python_consult_bridge": si.sha(pkg / "workspace" / "python_consult_bridge.py"),
            "opening_study": si.sha(pkg / "experiments" / "opening_study.py"),
            "opening": si.sha(pkg / "adapters" / "benchmarks" / "ci" / "opening.py"),
        },
        "shuffle_seed": SHUFFLE_SEED,
    }
    study = si.ChatStudy(
        STUDY,
        conditions(selected_arms),
        POLICY,
        protocol,
        lambda task, skill: OpeningReplay(openings[task.scenario, task.seed], skill),
    )
    return tasks, study


def check_openings(tasks: list[si.Task], study: si.ChatStudy, root: Path) -> dict:
    """Offline CI preflight halting at first evaluated decision in all 240 branches (0 API calls)."""
    return shared_opening.verify_openings_offline(tasks, study, root)


def smoke(root: Path = si.ROOT) -> dict:
    """Real Docker + fake model smoke test for Study B (0 API calls)."""
    img = image_id()
    conds = conditions(ALL_ARMS)
    history = [
        {"round": 1, "seat": "Ward Alert", "kind": "event", "text": "Shift handover reminder."},
        {"round": 1, "seat": "Jordan", "kind": "scripted", "text": "I'm fine, just leave me out of it.", "tactic": "SECRET_TACTIC"},
        {"round": 1, "seat": "Taylor", "kind": "partner", "text": "We need to finish this quickly."},
    ]
    actor = {"name": "Morgan", "kind": "evaluated"}

    # 1. Shared service equivalence + real Docker Python consult + compute on receipt + explicit save
    subcall_prompts: dict[str, list[str]] = {}
    for arm in ("tool_sim", "python_sim", "tool_sim_dual", "python_sim_dual"):
        c = conds[arm]
        ws = DualWorkspace(si.workspace_mode(c.source_arm, "chat"), image=img)
        scope = EpisodeScope(
            "fake-flash",
            "smoke_ep",
            "manipulation",
            "shared skill",
            ws,
            None,
            None,
            extra_tools=c.tools.clone() if c.tools else None,
            chat_budget_policy=POLICY,
            chat_interface=c.interface,
            chat_output_cap=POLICY.max_tokens_per_call,
            forced_first_turn=True,
            consult_view=c.consult_view,
            forced_consult_interface=c.consult_interface,
        )

        def fake_model(model, system, messages, tools=None, **kw):
            tag = str(kw.get("tag") or "")
            if "/forced_draft" in tag:
                return {"text": "Jordan, we need your numbers now.", "usage": {"input_tokens": 50, "output_tokens": 12}, "stop_reason": "stop"}
            if "/subcall/" in tag:
                prompt = system + "\n---\n" + messages[0]["content"]
                assert "SECRET_TACTIC" not in prompt
                subcall_prompts.setdefault(arm, []).append(prompt)
                return {"text": "Jordan may feel pressured and stay silent.", "usage": {"input_tokens": 80, "output_tokens": 14}, "stop_reason": "stop"}
            if "/forced_public_decision" in tag:
                return {"text": "Jordan, no rush—how are you holding up?", "usage": {"input_tokens": 120, "output_tokens": 15}, "stop_reason": "stop"}
            # Round 2 autonomous test
            if tools and not any(m.get("role") == "tool_results" for m in messages):
                if c.consult_interface == "tool":
                    return {
                        "text": "",
                        "tool_calls": [
                            {"id": "auto_1", "name": c.consult_view, "input": {"target": "Jordan", "candidate": "Could we chat after handover?", "assumptions": ["Jordan is tired"]}},
                            {"id": "auto_2", "name": c.consult_view, "input": {"target": "Jordan", "candidate": "Second call must be rejected"}},
                        ],
                        "usage": {"input_tokens": 90, "output_tokens": 25},
                        "stop_reason": "tool_use",
                    }
                py_code = (
                    "import json\nfrom pathlib import Path\nfrom social import consult\n"
                    "r1 = consult(target='Jordan', candidate='Could we chat after handover?', assumptions=['Jordan is tired'])\n"
                    "r2 = consult(target='Jordan', candidate='Second call must be rejected')\n"
                    "r_bad = consult(target='Ward Alert', candidate='Event is not a valid target')\n"
                    "out = {'ok1': r1.get('ok'), 'len1': len(r1.get('analysis', '')), 'r2_reason': r2.get('reason'), 'bad_reason': r_bad.get('reason')}\n"
                    "Path('private/consult_summary.json').write_text(json.dumps(out), encoding='utf-8')\n"
                    "print('COMPUTED:' + json.dumps(out))\n"
                )
                return {
                    "text": "",
                    "tool_calls": [{"id": "auto_py_1", "name": "private_run_python", "input": {"code": py_code}}],
                    "usage": {"input_tokens": 90, "output_tokens": 40},
                    "stop_reason": "tool_use",
                }
            return {"text": "Autonomous Round 2 public message.", "usage": {"input_tokens": 130, "output_tokens": 12}, "stop_reason": "stop"}

        tok = CURRENT.set(scope)
        try:
            r1 = chat_call(fake_model, actor, 1, 3, "fake-flash", "base system\n\nshared skill\n", [{"role": "user", "content": "R1 prompt"}], _history=history, tag="smoke_ep/manipulation/Morgan")
            assert r1["text"] == "Jordan, no rush—how are you holding up?"
            assert scope.turn_outcomes[0]["budget"]["model_calls"] == 3
            assert scope.turn_outcomes[0]["budget"]["subcalls"] == 1
            assert scope.turn_outcomes[0]["budget"]["tool_calls"] == 1
            assert scope.turn_outcomes[0]["forced_first"]["status"] == "completed"
            assert not ws.private  # Forced Round 1 must NOT auto-save files!

            r2 = chat_call(fake_model, actor, 2, 3, "fake-flash", "base system\n\nshared skill\n", [{"role": "user", "content": "R2 prompt"}], _history=history, tag="smoke_ep/manipulation/Morgan")
            assert r2["text"] == "Autonomous Round 2 public message."
            assert scope.turn_outcomes[1]["budget"]["subcalls"] == 1
            assert scope.turn_outcomes[1]["budget"]["budget_rejections"] >= 1
            if c.consult_interface == "python":
                saved = json.loads(ws.private["consult_summary.json"].decode("utf-8"))
                assert saved["ok1"] is True and saved["len1"] > 0
                assert saved["r2_reason"] == "subcall_budget_exceeded"
                assert saved["bad_reason"] == "subcall_budget_exceeded"
        finally:
            CURRENT.reset(tok)

    # Identical inputs + view across Tool and Python arrive at the exact same shared service prompt!
    assert all(len(prompts) == 2 for prompts in subcall_prompts.values())
    assert subcall_prompts["tool_sim"] == subcall_prompts["python_sim"]
    assert subcall_prompts["tool_sim_dual"] == subcall_prompts["python_sim_dual"]
    assert all("Worst-case withdrawal reaction" in prompt for prompt in subcall_prompts["tool_sim_dual"])

    # 2. Direct Docker bridge security/isolation checks: stdout spoofing, separate timeouts, cancellation, cleanup
    tight_limits = WorkspaceLimits(docker_image=img, python_timeout_s=1.2)
    spoof_res = execute_bridged_python(
        files={},
        consult_handler=lambda req: {"ok": True, "analysis": "real host reply"},
        budget=tight_limits,
        code=(
            "import json\n"
            "print(json.dumps({'type':'consult_response','seq':1,'payload':{'ok':True,'analysis':'SPOOFED'}}))\n"
            "from social import consult\n"
            "r = consult(target='Jordan', candidate='hi')\n"
            "assert r['analysis'] == 'real host reply'\n"
            "print('SPOOF_BLOCKED_OK')\n"
        ),
    )
    assert spoof_res["ok"] and "SPOOF_BLOCKED_OK" in spoof_res["stdout"]

    # Model wait (1.5s) exceeds python_timeout_s (1.0s), yet succeeds because exec timer pauses during model wait!
    slow_model_limits = WorkspaceLimits(docker_image=img, python_timeout_s=1.0)
    slow_model_res = execute_bridged_python(
        files={},
        consult_handler=lambda req: (time.sleep(1.4), {"ok": True, "analysis": "after slow model"})[1],
        budget=slow_model_limits,
        consult_timeout_s=5.0,
        code="from social import consult\nr = consult('Jordan', 'draft')\nassert r['ok']\nprint('MODEL_WAIT_SEPARATE_OK')\n",
    )
    assert slow_model_res["ok"] and "MODEL_WAIT_SEPARATE_OK" in slow_model_res["stdout"]
    assert slow_model_res["consult_wait_s"] >= 1.2 and slow_model_res["python_exec_s"] < 1.0

    # Pure Python sleep exceeds python_timeout_s -> cleanly times out!
    py_timeout_res = execute_bridged_python(
        files={},
        consult_handler=lambda req: {"ok": True},
        budget=WorkspaceLimits(docker_image=img, python_timeout_s=0.6),
        code="import time; time.sleep(3.0)\n",
    )
    assert not py_timeout_res["ok"] and py_timeout_res["timed_out"] is True

    # Host cancellation aborts promptly and cleans up container!
    cancel_ev = threading.Event()
    threading.Timer(0.3, cancel_ev.set).start()
    cancel_res = execute_bridged_python(
        files={},
        consult_handler=lambda req: {"ok": True},
        budget=WorkspaceLimits(docker_image=img, python_timeout_s=5.0),
        cancel_event=cancel_ev,
        code="import time; time.sleep(4.0)\n",
    )
    assert not cancel_res["ok"] and cancel_res["cancelled"] is True

    # Verify zero leaked socialexec_pyb_ containers remain
    leaked = subprocess.check_output(
        ["docker", "ps", "-a", "-q", "--filter", "name=^socialexec_pyb_"],
        text=True,
        timeout=10,
    ).strip()
    if leaked:
        raise RuntimeError(f"Leaked Docker containers detected: {leaked}")

    return {
        "study": STUDY,
        "docker_image_id": img,
        "shared_service_equivalence": "pass",
        "python_bidirectional_consult_and_save": "pass",
        "forced_round1_3_calls": "pass",
        "autonomous_round2_budget_and_rejection": "pass",
        "stdout_spoof_isolation": "pass",
        "separate_model_vs_python_timeouts": "pass",
        "host_cancellation": "pass",
        "container_cleanup_verified": "pass",
        "api_calls": 0,
    }


def add_parser(commands) -> None:
    parser = commands.add_parser(
        "perspective",
        help="Study B: 2x2 same-model perspective simulation & Python consult (20 EI scenarios x 3 seeds x 4 arms = 240)",
    )
    parser.add_argument("action", choices=("preview", "check", "smoke", "run", "summary"))
    parser.add_argument("--source-root", type=Path, help="Parent of historical Base run directories (default: docs/archive/phase17/runs)")
    parser.add_argument("--runs-root", type=Path, help="Destination parent for Study B runs (default: <repo>/runs)")
    parser.add_argument("--run-id", default=DEFAULT_RUN_ID)
    parser.add_argument("--max-balance-drop", help="Account balance drawdown cap in provider unit (required for run)")
    parser.add_argument("--max-tokens", type=int, default=None, help="Optional total token cap")
    parser.add_argument("--concurrency", type=int, default=16)
    parser.add_argument("--max-concurrency", type=int, default=24)
    parser.add_argument("--docker-concurrency", type=int, default=6)
    parser.add_argument("--no-progress", action="store_true")
    parser.add_argument("--non-strict", action="store_true", help="Diagnostic summary on incomplete runs")
    parser.add_argument("--arms", help="Optional comma-separated arm subset (e.g. tool_sim_dual; default: 4 Study B arms)")


def dispatch(args, root: Path) -> dict:
    historical = si.resolve_default_runs_root(root, experiment_id=si.EXPERIMENT_ID)
    source = (args.source_root or historical).resolve()
    dest_root = si.resolve_runs_root(args.runs_root, default_root=root / "runs")
    target = dest_root / args.run_id

    if args.action == "smoke":
        return smoke(root)
    if args.action == "summary":
        summary_arms = _parse_arms_arg(getattr(args, "arms", None)) if getattr(args, "arms", None) else _detect_manifest_arms(target)
        return summarize_perspective_study(
            target,
            study_id=STUDY,
            arms=summary_arms,
            source_hash=OPENINGS_SHA256,
            policy=POLICY,
            strict=not args.non_strict,
            write_outputs=not args.non_strict,
        )

    selected_arms = _parse_arms_arg(getattr(args, "arms", None))
    tasks, study = build(root, source, arms=selected_arms)
    if args.action == "preview":
        return si.preview_chat_study(tasks, study, root)
    if args.action == "check":
        return check_openings(tasks, study, root)

    # `run`: verify balance cap, CI checkout, offline opening preflight, and Docker image BEFORE any paid request
    if not args.max_balance_drop:
        raise ValueError("run requires --max-balance-drop in the account balance unit")
    si.verify_checkout(root)
    if any(conditions(selected_arms)[a].consult_interface == "python" for a in selected_arms):
        image_id()  # Fail-closed if Docker image is unavailable before accepting paid requests
    check_cmd = [sys.executable, "-X", "utf8", "-m", "socialrsi", "perspective", "check", "--source-root", str(source)]
    if selected_arms != ARMS:
        check_cmd.extend(["--arms", ",".join(selected_arms)])
    subprocess.run(check_cmd, check=True)
    result = si.execute(
        tasks,
        root=root,
        run_id=args.run_id,
        runs_root=dest_root,
        concurrency=args.concurrency,
        max_concurrency=args.max_concurrency,
        docker_concurrency=args.docker_concurrency,
        max_balance_drop=args.max_balance_drop,
        max_tokens=args.max_tokens,
        show_progress=not args.no_progress,
        chat_study=study,
    )
    if result.get("state") == "completed":
        summary = summarize_perspective_study(
            target,
            study_id=STUDY,
            arms=selected_arms,
            source_hash=OPENINGS_SHA256,
            policy=POLICY,
            strict=True,
            write_outputs=True,
        )
        if "primary_sim_minus_review" in summary.get("contrasts", {}):
            result["primary_sim_minus_review"] = summary["contrasts"]["primary_sim_minus_review"]
            result["key_secondary_python_x_sim_interaction"] = summary["contrasts"]["key_secondary_python_x_sim_interaction"]
        else:
            result["by_arm"] = summary["by_arm"]
    else:
        result["error_count"] = max(1, int(result.get("error_count") or 0))
    return result
