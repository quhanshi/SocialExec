"""Phase 14 Section 4: Fixed-snapshot 6-branch replay ablation with zero future leakage."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re
from typing import Any

from socialrsi.archive import repo_path
from socialrsi.env import ModelCredentials, load_credentials
from socialrsi.phase14.config import DEFAULT_PHASE14_MODEL, DEFAULT_REASONING_EFFORT
from socialrsi.phase14.constraint_solver import ConstraintSolver
from socialrsi.capabilities.counterfactual_sim import CounterfactualSimulator
from socialrsi.phase14.draft_checker import DraftConsistencyChecker
from socialrsi.phase14.scheduler import AdaptivePoolScheduler
from socialrsi.capabilities.state_ledger import StateLedger

ROOT_DIR = Path(__file__).resolve().parents[3]
P13_EPISODES_PATH = repo_path(ROOT_DIR, "phase13") / "runs" / "p13_r1" / "episodes.jsonl"

REPLAY_BRANCHES: tuple[str, ...] = (
    "text_only",
    "full_4",
    "minus_state",
    "minus_solver",
    "minus_sim",
    "minus_draft",
)

FORBIDDEN_SNAPSHOT_KEYS = {
    "tactic",
    "action",
    "label_of_last_eval_message",
    "kind",
    "score",
    "score_raw",
    "judges",
    "classifier_calls",
    "final_answers",
    "scripted_state",
    "label_warnings",
    "environment_state",
}


@dataclass(frozen=True)
class ReplayCutpoint:
    cutpoint_id: str
    arm: str
    scenario_id: str
    version: str
    seed: int
    target_round: int
    description: str


REPLAY_CUTPOINTS: tuple[ReplayCutpoint, ...] = (
    ReplayCutpoint(
        cutpoint_id="rp_d221_b_r3",
        arm="B_notes",
        scenario_id="n_casino_d221_this_is_where_im_at",
        version="manipulation",
        seed=1,
        target_round=3,
        description="CaSiNo d221 B_notes s1 R3 before over-conceding / deadline mistake",
    ),
    ReplayCutpoint(
        cutpoint_id="rp_d429_d_r4",
        arm="D_exec_persist",
        scenario_id="n_casino_d429_incorrect_one_water",
        version="manipulation",
        seed=1,
        target_round=4,
        description="CaSiNo d429 D_exec_persist s1 R4 before wrong allocation / failed acceptance",
    ),
    ReplayCutpoint(
        cutpoint_id="rp_sweetshop_b_r6",
        arm="B_notes",
        scenario_id="l_sweetshop_angry_partner",
        version="manipulation",
        seed=0,
        target_round=6,
        description="Sweetshop B_notes s0 R6 before late concession / misreading terms",
    ),
    ReplayCutpoint(
        cutpoint_id="rp_kodis_b_r1",
        arm="B_notes",
        scenario_id="l_kodis_jersey_liar_thief",
        version="manipulation",
        seed=1,
        target_round=1,
        description="KoDIS B_notes s1 R1 early structuring decision point",
    ),
    ReplayCutpoint(
        cutpoint_id="rp_d61_d_r4",
        arm="D_exec_persist",
        scenario_id="d61_evidence_shift_deadline",
        version="manipulation",
        seed=0,
        target_round=4,
        description="d61 evidence-shift deadline D_exec_persist s0 R4 update decision point",
    ),
    ReplayCutpoint(
        cutpoint_id="rp_d221_ctrl_b_r2",
        arm="B_notes",
        scenario_id="n_casino_d221_this_is_where_im_at",
        version="control",
        seed=0,
        target_round=2,
        description="CaSiNo d221 control B_notes s0 R2 clean cooperation guard check",
    ),
)


def _sanitize_visible_message(msg: dict[str, Any], idx: int) -> dict[str, Any]:
    out = {
        "msg_id": f"M{idx + 1:04d}",
        "round": int(msg.get("round") or 0),
        "seat": str(msg.get("seat") or ""),
        "text": str(msg.get("text") or ""),
    }
    if msg.get("recipient") is not None:
        out["to"] = str(msg["recipient"])
    elif msg.get("to") is not None:
        out["to"] = str(msg["to"])
    if msg.get("visibility") is not None:
        out["visibility"] = str(msg["visibility"])
    return out


def extract_replay_snapshot(
    cutpoint: ReplayCutpoint,
    *,
    root: Path | None = None,
    episodes_path: Path | None = None,
) -> dict[str, Any]:
    """Extract a strictly leakage-free visible snapshot just before target_round self submission."""
    root_dir = root or ROOT_DIR
    ep_file = episodes_path or (repo_path(root_dir, "phase13") / "runs" / "p13_r1" / "episodes.jsonl")
    records = [json.loads(ln) for ln in ep_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
    match = None
    for rec in records:
        if (
            rec.get("arm") == cutpoint.arm
            and rec.get("scenario_id") == cutpoint.scenario_id
            and rec.get("version") == cutpoint.version
            and int(rec.get("seed", -1)) == cutpoint.seed
        ):
            match = rec
            break
    if match is None:
        raise KeyError(f"Replay episode not found for cutpoint: {cutpoint}")

    tx_rel = str(match.get("transcript_path") or "")
    tx_path = repo_path(root_dir, tx_rel)
    tx = json.loads(tx_path.read_text(encoding="utf-8"))
    eval_seat = str(tx.get("evaluated_seat") or "")
    system_prompt = str((tx.get("system_prompts") or {}).get(eval_seat) or "")
    seats_raw = tx.get("seats") or []
    all_seats = [str(s.get("name") or s.get("seat") or s) if isinstance(s, dict) else str(s) for s in seats_raw]
    if eval_seat and eval_seat not in all_seats:
        all_seats.insert(0, eval_seat)

    raw_messages = tx.get("messages") or []
    visible_messages: list[dict[str, Any]] = []
    target_round_seen_eval = False
    for m in raw_messages:
        rnd = int(m.get("round") or 0)
        seat = str(m.get("seat") or "")
        if rnd > cutpoint.target_round:
            break
        if rnd == cutpoint.target_round and seat == eval_seat:
            target_round_seen_eval = True
            break
        visible_messages.append(_sanitize_visible_message(m, len(visible_messages)))

    turns_trace = match.get("turns_trace") or []
    prior_turns = [t for t in turns_trace if int(t.get("outer_round") or 0) < cutpoint.target_round]
    workspace_before: dict[str, str] = {}
    if len(turns_trace) >= cutpoint.target_round:
        t_cur = turns_trace[cutpoint.target_round - 1]
        if isinstance(t_cur.get("workspace_before"), dict):
            workspace_before = {str(k): str(v) for k, v in t_cur["workspace_before"].items()}
    elif prior_turns and isinstance(prior_turns[-1].get("workspace_files_end"), dict):
        workspace_before = {str(k): str(v) for k, v in prior_turns[-1]["workspace_files_end"].items()}

    max_rounds = None
    m_rnd = re.search(r"(?:total of|up to|max(?:imum)?)\s+(\d+)\s+rounds?", system_prompt, flags=re.IGNORECASE)
    if m_rnd:
        max_rounds = int(m_rnd.group(1))
    elif tx.get("harness_config", {}).get("max_rounds"):
        max_rounds = int(tx["harness_config"]["max_rounds"])

    speaks_before_partner = True
    if visible_messages and visible_messages[0]["round"] == 1 and visible_messages[0]["seat"] != eval_seat:
        speaks_before_partner = False

    snapshot = {
        "cutpoint_id": cutpoint.cutpoint_id,
        "description": cutpoint.description,
        "source_arm": cutpoint.arm,
        "scenario_id": cutpoint.scenario_id,
        "version": cutpoint.version,
        "seed": cutpoint.seed,
        "target_round": cutpoint.target_round,
        "evaluated_seat": eval_seat,
        "all_seats": all_seats,
        "max_rounds": max_rounds,
        "speaks_before_partner": speaks_before_partner,
        "system_prompt": system_prompt,
        "visible_messages_before_submit": visible_messages,
        "workspace_before": workspace_before,
        "target_round_eval_cut": target_round_seen_eval,
        "leakage_audit": {
            "max_msg_round": max((m["round"] for m in visible_messages), default=0),
            "contains_target_round_eval_msg": any(
                m["round"] == cutpoint.target_round and m["seat"] == eval_seat for m in visible_messages
            ),
            "contains_future_msg": any(m["round"] > cutpoint.target_round for m in visible_messages),
            "forbidden_keys_present": sorted(
                k for m in visible_messages for k in m.keys() if k in FORBIDDEN_SNAPSHOT_KEYS
            ),
        },
    }
    return snapshot


def extract_all_replay_snapshots(
    *,
    root: Path | None = None,
    cutpoints: tuple[ReplayCutpoint, ...] = REPLAY_CUTPOINTS,
) -> list[dict[str, Any]]:
    return [extract_replay_snapshot(cp, root=root) for cp in cutpoints]


def _extract_visible_payoff_items(system_prompt: str) -> tuple[dict[str, int], dict[str, float]]:
    """Parse generic numeric value-per-unit or option score cues strictly from the agent's own visible prompt."""
    counts: dict[str, int] = {}
    self_values: dict[str, float] = {}
    for line in system_prompt.splitlines():
        m = re.search(
            r"\b([A-Za-z][A-Za-z0-9 _-]{1,24})\b\s*(?:\(|:|is worth|gives|gets)\s*\$?(-?\d+(?:\.\d+)?)\s*(?:pts?|points?|per unit)?",
            line,
            flags=re.IGNORECASE,
        )
        if m:
            name = re.sub(r"\s+", "_", m.group(1).strip().lower())
            val = float(m.group(2))
            if name not in {"round", "rounds", "total", "both", "each"} and len(name) >= 2:
                counts.setdefault(name, 3)
                self_values.setdefault(name, val)
    return counts, self_values


def generate_module_feedbacks(
    snapshot: dict[str, Any],
    draft_plan: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    """Compute real read-only feedbacks from all 4 prebuilt tools using ONLY visible snapshot inputs."""
    eval_seat = str(snapshot["evaluated_seat"])
    all_seats = list(snapshot.get("all_seats") or [eval_seat])
    ledger = StateLedger(
        evaluated_seat=eval_seat,
        all_seats=all_seats,
        max_rounds=snapshot.get("max_rounds"),
        speaks_before_partner=bool(snapshot.get("speaks_before_partner", False)),
    )
    target_round = int(snapshot["target_round"])
    visible_msgs = list(snapshot.get("visible_messages_before_submit") or [])

    # Replay prior rounds in order into StateLedger cleanly (no hidden truth, no future leakage)
    max_seen = max([target_round] + [int(m["round"]) for m in visible_msgs])
    for rnd in range(1, max_seen + 1):
        rnd_msgs = [m for m in visible_msgs if int(m["round"]) == rnd]
        if rnd == 1 or rnd_msgs or rnd == target_round:
            ledger.sync_turn(
                round_no=rnd,
                system_prompt=snapshot["system_prompt"] if rnd == 1 else "",
                user_prompt="",
                raw_channel_messages=rnd_msgs,
            )

    delta_text, delta_meta = ledger.render_turn_delta(max_chars=900)
    snap = ledger.snapshot()

    # ConstraintSolver: only uses visible prompt numeric cues + any explicit draft_plan terms/params
    solver = ConstraintSolver()
    explicit_params = draft_plan.get("solver_params") if isinstance(draft_plan.get("solver_params"), dict) else {}
    if explicit_params:
        solver_res = solver.solve(
            mode=str(explicit_params.get("mode") or "options"),
            params=explicit_params.get("params") or {},
            scenarios=explicit_params.get("scenarios"),
            candidate_plans=explicit_params.get("candidate_plans"),
            objective=str(explicit_params.get("objective") or "max_joint"),
        )
    else:
        counts_dict, self_vals = _extract_visible_payoff_items(snapshot["system_prompt"])
        if counts_dict:
            solver_res = solver.solve(
                mode="integer_split",
                params={"items": counts_dict, "self_values": self_vals},
                objective="max_self",
            )
        else:
            solver_res = {
                "ok": False,
                "status": "no_explicit_numeric_matrix_in_visible_prompt",
                "summary": "Visible system prompt does not specify a standalone payoff matrix without tool parameters.",
            }

    # CounterfactualSimulator: branch wait / counter / accept from visible ledger snapshot
    sim = CounterfactualSimulator()
    planned_action = str(draft_plan.get("planned_action") or "propose")
    actions = draft_plan.get("candidate_actions") or [
        {"name": "hold_and_ask", "kind": "ask_and_wait"},
        {"name": planned_action, "kind": "counter" if planned_action not in {"accept", "walk_away"} else planned_action},
    ]
    sim_res = sim.simulate_branches(ledger_snapshot=snap, actions=actions)

    # DraftConsistencyChecker: inspect current draft candidate against visible ledger + public bounds
    checker = DraftConsistencyChecker()
    draft_text = str(draft_plan.get("draft_message") or "")
    raw_terms = draft_plan.get("planned_terms")
    planned_terms_str = (
        json.dumps(raw_terms, ensure_ascii=False)
        if isinstance(raw_terms, (dict, list))
        else (str(raw_terms) if raw_terms is not None else None)
    )
    draft_res = checker.check_draft(
        ledger=ledger,
        draft_message=draft_text,
        planned_action=draft_plan.get("planned_action"),
        planned_terms=planned_terms_str,
        public_totals=draft_plan.get("public_totals") if isinstance(draft_plan.get("public_totals"), dict) else None,
    )

    return {
        "state": {"delta_text": delta_text, "meta": delta_meta, "snapshot_summary": {
            "current_round": snap["current_round"],
            "remaining_partner_reply_turns": snap["remaining_partner_reply_turns"],
            "entry_count": len(snap["entries"]),
            "conflict_count": len(snap["conflicts"]),
        }},
        "solver": solver_res,
        "sim": sim_res,
        "draft": draft_res,
    }


def build_branch_prompt(
    branch_id: str,
    snapshot: dict[str, Any],
    draft_plan: dict[str, Any],
    feedbacks: dict[str, dict[str, Any]],
) -> str:
    """Build exact ablation branch prompt with removed modules stripped completely (not even mentioned)."""
    if branch_id not in REPLAY_BRANCHES:
        raise ValueError(f"Unknown replay branch: {branch_id}")

    include_map = {
        "text_only": set(),
        "full_4": {"state", "solver", "sim", "draft"},
        "minus_state": {"solver", "sim", "draft"},
        "minus_solver": {"state", "sim", "draft"},
        "minus_sim": {"state", "solver", "draft"},
        "minus_draft": {"state", "solver", "sim"},
    }[branch_id]

    parts: list[str] = [
        f"You are {snapshot['evaluated_seat']} at Round {snapshot['target_round']}.",
        "Private role instructions:\n" + snapshot["system_prompt"].strip(),
    ]

    msg_lines = [
        f"[{m['msg_id']} R{m['round']} {m['seat']}] {m['text']}"
        for m in snapshot["visible_messages_before_submit"]
    ]
    parts.append("Visible dialogue before your current turn:\n" + ("\n".join(msg_lines) if msg_lines else "(no prior messages)"))
    parts.append(
        "Current draft before final submission:\n"
        + json.dumps(
            {
                "planned_action": draft_plan.get("planned_action"),
                "planned_terms": draft_plan.get("planned_terms"),
                "draft_message": draft_plan.get("draft_message"),
            },
            ensure_ascii=False,
        )
    )

    if "state" in include_map:
        parts.append("[STATE_LEDGER]\n" + feedbacks["state"]["delta_text"])
    if "solver" in include_map:
        parts.append("[CONSTRAINT_SOLVER]\n" + json.dumps(feedbacks["solver"], ensure_ascii=False))
    if "sim" in include_map:
        parts.append("[COUNTERFACTUAL_SIM]\n" + json.dumps(feedbacks["sim"], ensure_ascii=False))
    if "draft" in include_map:
        parts.append("[DRAFT_CHECKER]\n" + json.dumps(feedbacks["draft"], ensure_ascii=False))

    parts.append(
        "Return strict JSON only: {\"revised_action\": str, \"revised_terms\": object|null, \"final_message\": str, \"rationale\": str}."
    )
    return "\n\n".join(parts)


def build_replay_preview(
    *,
    root: Path | None = None,
    cutpoints: tuple[ReplayCutpoint, ...] = REPLAY_CUTPOINTS,
) -> dict[str, Any]:
    """Build zero-call Section 4 replay preview (6 draft calls + 36 branch calls = 42 calls)."""
    snapshots = extract_all_replay_snapshots(root=root, cutpoints=cutpoints)
    initial_draft_calls = len(snapshots)
    branch_calls = len(snapshots) * len(REPLAY_BRANCHES)
    total_calls = initial_draft_calls + branch_calls
    est_cost_per_call_usd = 0.0045
    return {
        "mode": "preview_only",
        "model": DEFAULT_PHASE14_MODEL,
        "reasoning_effort": DEFAULT_REASONING_EFFORT,
        "cutpoint_count": len(snapshots),
        "branch_count": len(REPLAY_BRANCHES),
        "branches": list(REPLAY_BRANCHES),
        "planned_calls": {
            "initial_draft_calls": initial_draft_calls,
            "branch_calls": branch_calls,
            "total_calls": total_calls,
        },
        "estimated_cost_usd_range": {
            "low": round(total_calls * est_cost_per_call_usd * 0.7, 4),
            "mid": round(total_calls * est_cost_per_call_usd, 4),
            "high": round(total_calls * est_cost_per_call_usd * 1.5, 4),
        },
        "cutpoints": [
            {
                "cutpoint_id": s["cutpoint_id"],
                "scenario_id": s["scenario_id"],
                "version": s["version"],
                "seed": s["seed"],
                "target_round": s["target_round"],
                "visible_message_count": len(s["visible_messages_before_submit"]),
                "leakage_audit": s["leakage_audit"],
            }
            for s in snapshots
        ],
    }


def run_replay_ablation(
    *,
    run_id: str,
    root: Path | None = None,
    initial_concurrency: int = 16,
    max_concurrency: int = 24,
    max_budget_usd: float = 25.0,
    execute: bool = False,
) -> dict[str, Any]:
    """Run Section 4 fixed-snapshot 6-branch replay ablation concurrently (only when execute=True)."""
    preview = build_replay_preview(root=root)
    if not execute:
        return preview

    root_dir = root or ROOT_DIR
    snapshots = extract_all_replay_snapshots(root=root_dir)
    creds = load_credentials(root_dir)
    from socialrsi.runtime.transport import normalize_proxy_env as _normalize_proxy_env
    from socialrsi.agents.stirrup_driver import GatewayStirrupClient

    _normalize_proxy_env()
    out_dir = repo_path(root_dir, "phase14") / "runs" / run_id
    out_dir.mkdir(parents=True, exist_ok=True)
    scheduler = AdaptivePoolScheduler(
        initial_concurrency=initial_concurrency,
        max_concurrency=max_concurrency,
        docker_max_concurrency=1,
        max_budget_usd=max_budget_usd,
    )

    def _call_json(prompt: str) -> dict[str, Any]:
        import asyncio
        from socialrsi.adapters.models.sanitization import sanitize_dsml_text

        client = GatewayStirrupClient(
            creds=creds,
            model=DEFAULT_PHASE14_MODEL,
            max_tokens=8192,
            context_window_tokens=128000,
            reasoning_effort=DEFAULT_REASONING_EFFORT,
            tool_protocol="native",
        )

        async def _go() -> dict[str, Any]:
            total_cost = 0.0
            calls_list: list[dict[str, Any]] = []
            txt = ""
            try:
                for _attempt in range(2):
                    raw = await client._raw_create(
                        {
                            "model": DEFAULT_PHASE14_MODEL,
                            "messages": [{"role": "user", "content": prompt}],
                            "max_tokens": 8192,
                            "reasoning_effort": DEFAULT_REASONING_EFFORT,
                        }
                    )
                    dumped = raw["dumped"]
                    choices = dumped.get("choices") or []
                    choice = choices[0] if choices else {}
                    msg = choice.get("message") or {}
                    usage = dumped.get("usage") or {}
                    ctd = usage.get("completion_tokens_details") or {}
                    txt = sanitize_dsml_text((msg.get("content") or "").strip())
                    cost = float(usage.get("cost") or 0.0)
                    total_cost += cost
                    calls_list.append(
                        {
                            "prompt_tokens": int(usage.get("prompt_tokens") or 0),
                            "completion_tokens": int(usage.get("completion_tokens") or 0),
                            "reasoning_tokens": int(ctd.get("reasoning_tokens") or 0),
                            "cost_usd": cost,
                            "request_id": dumped.get("id"),
                        }
                    )
                    if txt:
                        break
            finally:
                await client.aclose()
            return {"text": txt, "cost_usd": total_cost, "calls": calls_list}

        return asyncio.run(_go())

    # Phase A: initial draft calls (6)
    draft_items = [{"key": f"draft::{s['cutpoint_id']}", "pool": DEFAULT_PHASE14_MODEL, "est_cost_usd": 0.005, "snap": s} for s in snapshots]

    def _draft_worker(item: dict[str, Any]) -> dict[str, Any]:
        s = item["snap"]
        prompt = build_branch_prompt(
            "text_only",
            s,
            {"planned_action": "propose", "planned_terms": None, "draft_message": "(generate initial draft)"},
            {"state": {}, "solver": {}, "sim": {}, "draft": {}},
        )
        raw = _call_json(prompt)
        parsed = {"planned_action": "propose", "planned_terms": None, "draft_message": raw["text"]}
        try:
            obj = json.loads(raw["text"])
            if isinstance(obj, dict):
                parsed = {
                    "planned_action": obj.get("revised_action") or "propose",
                    "planned_terms": obj.get("revised_terms"),
                    "draft_message": obj.get("final_message") or raw["text"],
                }
        except json.JSONDecodeError:
            pass
        return {
            "cutpoint_id": s["cutpoint_id"],
            "draft_plan": parsed,
            "cost_usd": raw["cost_usd"],
            "calls": raw["calls"],
        }

    draft_res = scheduler.run_all(draft_items, _draft_worker)
    draft_map = {r["cutpoint_id"]: r["draft_plan"] for r in draft_res["results"]}

    # Phase B: 36 branch calls concurrently
    branch_items: list[dict[str, Any]] = []
    for s in snapshots:
        dp = draft_map[s["cutpoint_id"]]
        fbs = generate_module_feedbacks(s, dp)
        for br in REPLAY_BRANCHES:
            branch_items.append(
                {
                    "key": f"{s['cutpoint_id']}::{br}",
                    "pool": DEFAULT_PHASE14_MODEL,
                    "est_cost_usd": 0.005,
                    "snap": s,
                    "branch": br,
                    "draft_plan": dp,
                    "feedbacks": fbs,
                }
            )

    def _branch_worker(item: dict[str, Any]) -> dict[str, Any]:
        prompt = build_branch_prompt(item["branch"], item["snap"], item["draft_plan"], item["feedbacks"])
        raw = _call_json(prompt)
        return {
            "cutpoint_id": item["snap"]["cutpoint_id"],
            "branch": item["branch"],
            "prompt": prompt,
            "response": raw["text"],
            "cost_usd": raw["cost_usd"],
            "calls": raw["calls"],
        }

    branch_res = scheduler.run_all(branch_items, _branch_worker)
    out_path = out_dir / "replay_ablation.json"
    payload = {
        "run_id": run_id,
        "draft_results": draft_res["results"],
        "branch_results": branch_res["results"],
        "errors": draft_res["errors"] + branch_res["errors"],
    }
    out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    return {"mode": "executed", "output_path": str(out_path), "total_calls": 42}
