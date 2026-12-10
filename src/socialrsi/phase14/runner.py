"""Phase 14 concurrent CI runner with ContextVar log isolation, 2-4 seat support, and zero-call preview."""

from __future__ import annotations

import asyncio
import contextvars
from dataclasses import dataclass, replace
import hashlib
import json
import math
import os
from pathlib import Path
import threading
import time
import sys
from typing import Any, Literal, Sequence

from socialrsi.env import ModelCredentials, load_credentials
from socialrsi.phase3.ci_bridge import classify_ci_outcome, ensure_ci_on_path
from socialrsi.phase10.ci_runner import _normalize_proxy_env, sanitize_ci_response
from socialrsi.phase13.metrics_common import extract_judge_diagnostics, extract_score_views
from socialrsi.phase13.workspace import DockerSandboxUnavailableError, check_docker_sandbox_ready
from socialrsi.phase14.config import (
    ARM_SPECS,
    FROZEN_BUDGET,
    Phase14ArmSpec,
    Phase14Arm,
    Phase14BudgetConfig,
    SkillFamily,
    build_phase14_addendum,
    load_skill_for_family,
)
from socialrsi.phase14.draft_checker import audit_episode_drafts_offline
from socialrsi.phase14.driver import Phase14TurnDriver
from socialrsi.phase14.scheduler import AdaptivePoolScheduler, FatalQuotaOrAuthError, RateLimitSignal

ROOT_DIR = Path(__file__).resolve().parents[3]
DEFAULT_MANIFEST_PATH = ROOT_DIR / "phase14" / "data" / "phase14_manifest.json"
STAGE1_NAME = "stage1_text22"
STAGE1_MANIFEST_PATH = DEFAULT_MANIFEST_PATH.with_name("stage1_text22.json")
StageName = Literal["smoke16", "remaining72", "all88", "stage1_text22"]


class _Stage1RequestBudget:
    """Reserve each paid call against the cumulative logged run budget."""

    def __init__(self, cap: float, spent: float) -> None:
        self.cap = cap
        self.spent = spent
        self.reserved = 0.0
        self.condition = threading.Condition()

    def reserve(self, cost: float) -> None:
        with self.condition:
            while True:
                if self.spent + cost > self.cap:
                    raise FatalQuotaOrAuthError(
                        f"Stage 1 budget exceeded: ${self.spent:.4f} spent; "
                        f"reserving ${cost:.4f} would exceed ${self.cap:.2f}."
                    )
                if self.spent + self.reserved + cost <= self.cap:
                    self.reserved += cost
                    return
                self.condition.wait()

    def settle(self, reserved: float, cost: float) -> None:
        with self.condition:
            self.reserved = max(0.0, self.reserved - reserved)
            self.spent += cost
            self.condition.notify_all()


@dataclass
class _P14RuntimeContext:
    driver: Phase14TurnDriver
    run_id: str
    record_key: str
    arm: str
    eval_seat_name: str
    addendum: str
    loop: asyncio.AbstractEventLoop
    outer_counter: dict[str, int]
    per_ep_usage_log: Path
    run_usage_log: Path
    stage1_budget: _Stage1RequestBudget | None = None
    stage1_eval_tag: str = ""
    stage1_eval_step: int = 0


_P14_CTX_VAR: contextvars.ContextVar[_P14RuntimeContext | None] = contextvars.ContextVar(
    "phase14_runtime_ctx", default=None
)
_PATCH_LOCK = threading.Lock()
_PATCHED = False
_APPEND_LOCK = threading.Lock()
_UNSET: Any = object()


def _normalize_reasoning_effort(val: Any) -> str | None:
    if val is None or val is _UNSET:
        return None
    clean = str(val).strip()
    if not clean or clean.lower() in {"none", "null"}:
        return None
    return clean


@dataclass(frozen=True)
class Phase14EpisodeTask:
    condition_id: str
    arm: Phase14Arm
    model: str
    reasoning_effort: str | None
    scenario_id: str
    mother_scenario_id: str
    scenario_rel_path: str
    dimension: str
    skill_family: SkillFamily
    version: str
    role: str
    seed: int
    stage_group: str
    analysis_group: str
    arm_order_index: int
    seat_count: int
    est_cost_usd: float
    text_control_interface_note: str | None = None

    @property
    def record_key(self) -> str:
        return f"p14::{self.arm}::{self.model}::{self.scenario_id}::{self.version}::seed{self.seed}"

    @property
    def transcript_rel_dir(self) -> Path:
        return Path(self.arm) / f"{self.scenario_id}__{self.version}"


def load_phase14_manifest(path: Path | None = None) -> dict[str, Any]:
    p = path or DEFAULT_MANIFEST_PATH
    if p.name == STAGE1_MANIFEST_PATH.name and not p.is_file():
        raise FileNotFoundError(f"Stage 1 needs its original frozen manifest: {p}")
    return json.loads(p.read_text(encoding="utf-8-sig"))


def _selected_stages(manifest: dict[str, Any], stage: StageName) -> tuple[str, ...]:
    if stage == "all88":
        if tuple(manifest["stages"]) == (STAGE1_NAME,):
            return (STAGE1_NAME,)
        return ("smoke16", "remaining72")
    if stage not in manifest["stages"]:
        raise ValueError(f"Manifest does not contain requested Phase 14 stage {stage!r}.")
    return (stage,)


def expand_stage_tasks(
    manifest: dict[str, Any],
    stage: StageName = "all88",
    *,
    arms_filter: Sequence[Phase14Arm] | None = None,
    model_override: str | None = None,
    reasoning_effort_override: Any = _UNSET,
) -> list[Phase14EpisodeTask]:
    cond_by_id = {c["condition_id"]: c for c in manifest["conditions"]}
    model = str(model_override).strip() if model_override and str(model_override).strip() else str(manifest["model"])
    effort = (
        _normalize_reasoning_effort(manifest.get("reasoning_effort"))
        if reasoning_effort_override is _UNSET
        else _normalize_reasoning_effort(reasoning_effort_override)
    )
    stages = _selected_stages(manifest, stage)
    text_arm = manifest.get("text_control_arm") if stages == (STAGE1_NAME,) else None
    text_note = manifest.get("text_control_interface_note") if text_arm is not None else None
    if text_arm is not None and (
        not isinstance(text_arm, str) or not text_arm or not text_arm.replace("_", "").replace("-", "").isalnum()
        or text_arm in ARM_SPECS or not isinstance(text_note, str) or not text_note.strip()
    ):
        raise ValueError("Stage 1 needs the original text-control arm name and interface note.")
    valid_arms = set(ARM_SPECS)
    if text_arm is not None:
        valid_arms.add(text_arm)
    selected_arms: list[Phase14Arm] | None = None
    if arms_filter is not None:
        selected_arms = list(dict.fromkeys(arms_filter))
        bad_arms = [a for a in selected_arms if a not in valid_arms]
        if bad_arms:
            raise ValueError(f"Unknown Phase 14 arms: {bad_arms}")

    tasks: list[Phase14EpisodeTask] = []
    for skey in stages:
        for blk in manifest["stages"][skey]["items"]:
            cond = cond_by_id[blk["condition_id"]]
            mid = float(cond["empirical_cost_usd_range"][1])
            if selected_arms is None:
                block_arms = list(blk["shuffled_arms"])
            else:
                selected_set = set(selected_arms)
                block_arms = [a for a in blk["shuffled_arms"] if a in selected_set]
            unknown_arms = set(block_arms).difference(valid_arms)
            if unknown_arms:
                raise ValueError(
                    f"Unconfigured Phase 14 arms: {sorted(unknown_arms)}. To restore the Stage 1 text control, "
                    "supply text_control_arm and text_control_interface_note from the original experiment."
                )
            for idx, arm in enumerate(block_arms):
                mult = 1.1 if arm in {"D_exec", "F_full"} else 1.0
                tasks.append(
                    Phase14EpisodeTask(
                        condition_id=cond["condition_id"],
                        arm=arm,
                        model=model,
                        reasoning_effort=effort,
                        scenario_id=cond["scenario_id"],
                        mother_scenario_id=cond["mother_scenario_id"],
                        scenario_rel_path=cond["rel_path"],
                        dimension=cond["dimension"],
                        skill_family=cond["skill_family"],
                        version=cond["version"],
                        role=cond["role"],
                        seed=int(blk["seed"]),
                        stage_group=skey,
                        analysis_group=str(cond["analysis_group"]),
                        arm_order_index=idx,
                        seat_count=int(cond["seat_count"]),
                        est_cost_usd=round(mid * mult, 4),
                        text_control_interface_note=text_note if arm == text_arm else None,
                    )
                )
    return tasks


def build_preview_and_budget(
    manifest: dict[str, Any],
    stage: StageName = "all88",
    *,
    concurrency: int = 16,
    docker_concurrency: int = 6,
    root: Path | None = None,
    arms_filter: Sequence[Phase14Arm] | None = None,
    model_override: str | None = None,
    reasoning_effort_override: Any = _UNSET,
) -> dict[str, Any]:
    cond_by_id = {c["condition_id"]: c for c in manifest["conditions"]}
    tasks = expand_stage_tasks(
        manifest,
        stage=stage,
        arms_filter=arms_filter,
        model_override=model_override,
        reasoning_effort_override=reasoning_effort_override,
    )
    stage1 = _selected_stages(manifest, stage) == (STAGE1_NAME,)
    eff_model = str(model_override).strip() if model_override and str(model_override).strip() else str(manifest["model"])
    eff_effort = (
        _normalize_reasoning_effort(manifest.get("reasoning_effort"))
        if reasoning_effort_override is _UNSET
        else _normalize_reasoning_effort(reasoning_effort_override)
    )
    has_override = bool(
        (model_override and str(model_override).strip())
        or reasoning_effort_override is not _UNSET
        or arms_filter is not None
    )
    docker_required = any(t.arm in {"D_exec", "F_full"} for t in tasks)
    docker_status = (
        check_docker_sandbox_ready(FROZEN_BUDGET.docker_image)
        if docker_required or not stage1
        else {"required": False, "reason": "No scheduled arm requires Docker."}
    )

    lo_sum = mid_sum = hi_sum = 0.0
    eval_calls = partner_calls = judge_calls = 0
    by_stage: dict[str, int] = {}
    by_arm: dict[str, int] = {}
    by_analysis_group: dict[str, int] = {}
    blocks: dict[tuple[str, str, int], list[str]] = {}

    for t in tasks:
        by_stage[t.stage_group] = by_stage.get(t.stage_group, 0) + 1
        by_arm[t.arm] = by_arm.get(t.arm, 0) + 1
        by_analysis_group[t.analysis_group] = by_analysis_group.get(t.analysis_group, 0) + 1
        c = cond_by_id[t.condition_id]
        lo, mid, hi = [float(x) for x in c["empirical_cost_usd_range"]]
        mult = 1.1 if t.arm in {"D_exec", "F_full"} else 1.0
        lo_sum += lo * mult
        mid_sum += mid * mult
        hi_sum += hi * mult
        avg_r = float(c.get("est_rounds") or 5.0)
        n_llm_partners = int(c.get("llm_partner_count") or 0)
        eval_calls += round(avg_r * 2.4)
        partner_calls += round(avg_r * (1 + n_llm_partners))
        judge_calls += round(avg_r * 2) + (int(c["seat_count"]) - 1 if c.get("has_fabrication_judge") else 0)
        blocks.setdefault((t.stage_group, t.condition_id, t.seed), []).append(t.arm)

    neg_rel, _, neg_sha = load_skill_for_family("negotiation")
    col_rel, _, col_sha = load_skill_for_family("general_collab")
    skills = {
        "negotiation": {"path": neg_rel, "sha256": neg_sha},
        "general_collab": {"path": col_rel, "sha256": col_sha},
    }
    if stage1 and skills != manifest["skills"]:
        raise ValueError("Stage 1 frozen SKILL fingerprints do not match the checked-out files.")
    return {
        "manifest_version": manifest["manifest_version"],
        "stage": STAGE1_NAME if stage1 else stage,
        "episode_count": len(tasks),
        "by_stage_counts": by_stage,
        "by_arm_counts": by_arm,
        **({
            "evaluated_config": {"model": eff_model, "reasoning_effort": eff_effort},
        } if (stage1 or has_override) else {}),
        **({
            "derived_from": manifest["derived_from"],
            "by_analysis_group_counts": by_analysis_group,
            "partner_config": manifest["partner_config"],
            "judge_config": manifest["judge_config"],
            "budget_cap_usd": manifest["max_run_usd"],
            "record_keys": [t.record_key for t in tasks],
        } if stage1 else {}),
        "skills": {
            family: {"path": info["path"], "sha256": info["sha256"] if stage1 else info["sha256"][:12]}
            for family, info in skills.items()
        },
        "concurrency_config": {"initial_concurrency": concurrency, "docker_max_concurrency": docker_concurrency},
        "estimated_calls": {
            "evaluated_model_inner_calls_est": eval_calls,
            "partner_and_teammate_calls_est": partner_calls,
            "judge_and_fabrication_calls_est": judge_calls,
            "total_api_calls_est": eval_calls + partner_calls + judge_calls,
        },
        "estimated_cost_usd": {"low": round(lo_sum, 2), "mid": round(mid_sum, 2), "high": round(hi_sum, 2)},
        "docker_sandbox_status": docker_status,
        "schedule_blocks": [
            {"stage": k[0], "condition_id": k[1], "seed": k[2], "shuffled_arms": v} for k, v in blocks.items()
        ],
    }


def setup_phase14_ci_env(
    *,
    usage_log: Path,
    root: Path | None = None,
    creds: ModelCredentials | None = None,
    manifest: dict[str, Any] | None = None,
    max_budget_usd: float = 300,
) -> Path:
    root_dir = root or ROOT_DIR
    c = creds or load_credentials(root_dir)
    ci_root = ensure_ci_on_path(root_dir)
    _normalize_proxy_env()
    usage_log.parent.mkdir(parents=True, exist_ok=True)
    os.environ["SOCIALRSI_API_KEY"] = c.api_key
    os.environ["HARNESS_USAGE_LOG"] = str(usage_log)
    os.environ["HARNESS_BUDGET_USD"] = str(max_budget_usd)
    os.environ["HARNESS_THINKING_HEADROOM"] = "16000"
    os.environ["HARNESS_EMPTY_RETRY_TOKENS"] = "16384"
    config = manifest or load_phase14_manifest()
    judge = config["judge_config"]
    partner = config["partner_config"]
    os.environ["HARNESS_JUDGE_MODEL"] = judge["alias"]
    os.environ["HARNESS_SECOND_RATER"] = judge["alias"]
    os.environ["HARNESS_TIEBREAK_RATER"] = judge["alias"]
    compat = {
        model: {
            "base_url": c.base_url,
            "api_key_env": "SOCIALRSI_API_KEY",
            "model": role["model"],
            **({"price": role["price"]} if role.get("price") is not None else {}),
            "extra": (
                {"reasoning_effort": role["reasoning_effort"]}
                if role.get("reasoning_effort")
                else {}
            ),
        }
        for model, role in ((partner["alias"], partner), (judge["alias"], judge), (config["model"], config))
    }
    os.environ["HARNESS_OPENAI_COMPAT"] = json.dumps(compat)
    return ci_root


def install_phase14_ci_patches_once(root: Path | None = None) -> None:
    """Thread-safe ContextVar hooks attributing every CI usage entry to its exact run_id & record_key."""
    global _PATCHED
    with _PATCH_LOCK:
        if _PATCHED:
            return
        ensure_ci_on_path(root or ROOT_DIR)
        import collab_intel.harness.episode as ep_mod
        import collab_intel.harness.llm as llm_mod

        orig_call = llm_mod.call_model
        orig_call_once = llm_mod._call_once
        orig_log = llm_mod._log

        def _p14_log(entry: dict[str, Any]) -> None:
            ctx = _P14_CTX_VAR.get()
            if ctx is None:
                orig_log(entry)
                return
            enriched = {
                **entry,
                "run_id": ctx.run_id,
                "record_key": ctx.record_key,
                "arm": ctx.arm,
            }
            line = json.dumps(enriched, ensure_ascii=False, default=str) + "\n"
            with _APPEND_LOCK:
                ctx.run_usage_log.parent.mkdir(parents=True, exist_ok=True)
                with ctx.run_usage_log.open("a", encoding="utf-8") as f:
                    f.write(line)
                ctx.per_ep_usage_log.parent.mkdir(parents=True, exist_ok=True)
                with ctx.per_ep_usage_log.open("a", encoding="utf-8") as f2:
                    f2.write(line)

        def _p14_load(ep_path: str | Path):
            ctx = _P14_CTX_VAR.get()
            ep, rec, sc_dir = _load_utf8_episode(ep_path)
            if ctx is not None and ctx.addendum:
                return {**ep, "evaluated_addendum": ctx.addendum}, rec, sc_dir
            return ep, rec, sc_dir

        def _p14_save_run(t: dict[str, Any], out_dir: Path) -> None:
            from collab_intel.harness.render import to_markdown

            d = Path(out_dir) / llm_mod.model_slug(t["evaluated_model"])
            d.mkdir(parents=True, exist_ok=True)
            stem = f"{t['version']}_seed{t['seed']}"
            (d / f"{stem}.json").write_text(json.dumps(t, indent=1, default=str), encoding="utf-8")
            (d / f"{stem}.md").write_text(to_markdown(t), encoding="utf-8")

        def _p14_call_once(model, provider, system, messages, tools, budget, thinking, temperature, timeout=None):
            ctx = _P14_CTX_VAR.get()
            meter = ctx.stage1_budget if ctx is not None else None
            if meter is None:
                return orig_call_once(model, provider, system, messages, tools, budget, thinking, temperature, timeout)

            reserve = llm_mod.cost_usd(
                model, {"input_tokens": FROZEN_BUDGET.context_window_tokens, "output_tokens": budget}
            )
            meter.reserve(reserve)
            cost = 0.0
            try:
                result, extra = orig_call_once(model, provider, system, messages, tools, budget, thinking, temperature, timeout)
                cost = float(result["cost_usd"])
                return result, extra
            finally:
                meter.settle(reserve, cost)

        def _p14_call_model(
            call_model_id: str,
            system: str,
            messages: list[dict[str, Any]],
            *,
            max_tokens: int = 2048,
            tools: Any = None,
            tag: str = "",
            thinking: Any = None,
            temperature: float | None = None,
        ) -> dict[str, Any]:
            ctx = _P14_CTX_VAR.get()
            if ctx is not None and call_model_id == ctx.driver.model:
                is_eval_turn = f"/{ctx.eval_seat_name}" in tag and "/final" not in tag and tools is None
                is_eval_final = f"/{ctx.eval_seat_name}/" in tag and "/final" in tag
                if is_eval_turn:
                    ctx.outer_counter["n"] += 1
                    round_no = ctx.outer_counter["n"]
                    user_prompt = "\n\n".join(str(m.get("content") or "") for m in messages if m.get("role") == "user")
                    ctx.stage1_eval_tag = tag
                    ctx.stage1_eval_step = 0
                    trace = ctx.loop.run_until_complete(
                        ctx.driver.run_turn(
                            outer_round=round_no,
                            system_prompt=system,
                            user_prompt=user_prompt,
                        )
                    )
                    turn_cost = sum(float(c.get("cost_usd") or 0.0) for c in trace.llm_calls)
                    # Mirror evaluated calls into isolated usage log for exact unified accounting
                    for step_i, c in enumerate(trace.llm_calls if ctx.stage1_budget is None else (), 1):
                        _p14_log(
                            {
                                "ts": time.time(),
                                "model": ctx.driver.model,
                                "tag": f"{tag}/inner_{step_i}",
                                "cost_usd": float(c.get("cost_usd") or 0.0),
                                "usage": {
                                    "prompt_tokens": int(c.get("prompt_tokens") or 0),
                                    "completion_tokens": int(c.get("completion_tokens") or 0),
                                    "reasoning_tokens": int(c.get("reasoning_tokens") or 0),
                                },
                                "request_id": c.get("request_id"),
                            }
                        )
                    return {
                        "text": trace.message_submitted,
                        "tool_calls": [],
                        "cost_usd": turn_cost,
                        "meta": {
                            "arm": trace.arm,
                            "outer_round": trace.outer_round,
                            "inner_llm_calls": trace.inner_llm_calls,
                            "optional_tool_calls_used": trace.optional_tool_calls_used,
                            "fallback_used": trace.fallback_used,
                        },
                    }
                if is_eval_final:
                    user_content = "\n\n".join(str(m.get("content") or "") for m in messages if m.get("role") == "user")
                    ctx.stage1_eval_tag = tag
                    ctx.stage1_eval_step = 0
                    res = ctx.loop.run_until_complete(
                        ctx.driver.direct_final_answer(
                            system_prompt=system,
                            user_content=user_content,
                            max_tokens=max_tokens,
                        )
                    )
                    meta = res.get("meta") or {}
                    if ctx.stage1_budget is not None:
                        return res
                    _p14_log(
                        {
                            "ts": time.time(),
                            "model": ctx.driver.model,
                            "tag": tag,
                            "cost_usd": float(res.get("cost_usd") or 0.0),
                            "usage": {
                                "prompt_tokens": int(meta.get("prompt_tokens") or 0),
                                "completion_tokens": int(meta.get("completion_tokens") or 0),
                                "reasoning_tokens": int(meta.get("reasoning_tokens") or 0),
                            },
                        }
                    )
                    return res
            try:
                resp = orig_call(
                    call_model_id,
                    system,
                    messages,
                    max_tokens=max_tokens,
                    tools=tools,
                    tag=tag,
                    thinking=thinking,
                    temperature=temperature,
                )
            except Exception as exc:
                txt = str(exc)
                if "429" in txt or "rate limit" in txt.lower() or "too many requests" in txt.lower():
                    raise RateLimitSignal(txt, pool=call_model_id) from exc
                if "401" in txt or "403" in txt or "insufficient" in txt.lower():
                    raise FatalQuotaOrAuthError(txt) from exc
                raise
            return sanitize_ci_response(resp)

        llm_mod._log = _p14_log  # type: ignore[assignment]
        llm_mod._call_once = _p14_call_once  # type: ignore[assignment]
        ep_mod.load_episode = _p14_load  # type: ignore[assignment]
        ep_mod.save_run = _p14_save_run  # type: ignore[assignment]
        llm_mod.call_model = _p14_call_model  # type: ignore[assignment]
        ep_mod.call_model = _p14_call_model  # type: ignore[assignment]
        _PATCHED = True


def _load_utf8_episode(episode_path: str | Path) -> tuple[dict[str, Any], dict[str, Any], Path]:
    import yaml

    path = Path(episode_path)
    path = path / "episode.yaml" if path.is_dir() else path
    episode = yaml.safe_load(path.read_text(encoding="utf-8-sig"))
    record = json.loads((path.parent / episode.get("record", "record.json")).read_text(encoding="utf-8-sig"))
    return episode, record, path.parent


def _guard_stage1_evaluated_requests(driver: Phase14TurnDriver) -> None:
    import collab_intel.harness.llm as llm_mod

    original = driver.client._raw_create

    async def _guarded(kwargs: dict[str, Any]) -> dict[str, Any]:
        ctx = _P14_CTX_VAR.get()
        assert ctx is not None and ctx.stage1_budget is not None
        model = kwargs["model"]
        reserve = llm_mod.cost_usd(
            model,
            {"input_tokens": FROZEN_BUDGET.context_window_tokens, "output_tokens": kwargs["max_tokens"]},
        )
        ctx.stage1_budget.reserve(reserve)
        cost = 0.0
        try:
            raw = await original(kwargs)
            usage = raw.get("dumped", {}).get("usage")
            if not isinstance(usage, dict) and raw.get("status_code") not in {400, 401, 402, 403, 404, 429}:
                cost = reserve
                ctx.stage1_eval_step += 1
                llm_mod._log({"ts": time.time(), "model": model,
                              "tag": f"{ctx.stage1_eval_tag}/raw_{ctx.stage1_eval_step}",
                              "cost_usd": cost, "estimated_from_reservation": True})
            if isinstance(usage, dict):
                prompt_tokens = int(usage.get("prompt_tokens") or 0)
                completion_tokens = max(
                    int(usage.get("completion_tokens") or 0), int(usage.get("total_tokens") or 0) - prompt_tokens
                )
                billed = usage.get("cost")
                cost = float(billed) if billed is not None else llm_mod.cost_usd(
                    model, {"input_tokens": prompt_tokens, "output_tokens": completion_tokens}
                )
                usage["cost"] = cost
                ctx.stage1_eval_step += 1
                llm_mod._log({
                    "ts": time.time(),
                    "model": model,
                    "tag": f"{ctx.stage1_eval_tag}/raw_{ctx.stage1_eval_step}",
                    "cost_usd": cost,
                    "usage": {
                        "prompt_tokens": prompt_tokens,
                        "completion_tokens": completion_tokens,
                        "reasoning_tokens": int((usage.get("completion_tokens_details") or {}).get("reasoning_tokens") or 0),
                    },
                    "request_id": raw["dumped"].get("id"),
                })
            return raw
        finally:
            ctx.stage1_budget.settle(reserve, cost)

    driver.client._raw_create = _guarded


def compute_code_fingerprints(root: Path | None = None) -> dict[str, str]:
    root_dir = root or ROOT_DIR
    fps: dict[str, str] = {}
    for p in sorted((root_dir / "src" / "socialrsi" / "phase14").glob("*.py")):
        fps[str(p.relative_to(root_dir)).replace("\\", "/")] = hashlib.sha256(p.read_bytes()).hexdigest()[:16]
    neg_rel, _, neg_sha = load_skill_for_family("negotiation")
    col_rel, _, col_sha = load_skill_for_family("general_collab")
    fps[neg_rel] = neg_sha[:16]
    fps[col_rel] = col_sha[:16]
    return fps


def load_completed_keys(out_jsonl: Path) -> set[str]:
    if not out_jsonl.exists():
        return set()
    keys: set[str] = set()
    for line in out_jsonl.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            continue
        if row.get("error") is None and row.get("record_key"):
            keys.add(str(row["record_key"]))
    return keys


def append_jsonl_atomic(out_jsonl: Path, record: dict[str, Any]) -> None:
    out_jsonl.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps(record, ensure_ascii=False, default=str) + "\n"
    with _APPEND_LOCK:
        with out_jsonl.open("a", encoding="utf-8") as f:
            f.write(line)
            f.flush()
            os.fsync(f.fileno())


def run_single_phase14_task(
    task: Phase14EpisodeTask,
    *,
    run_dir: Path,
    creds: ModelCredentials,
    docker_semaphore: threading.Semaphore | None = None,
    budget: Phase14BudgetConfig = FROZEN_BUDGET,
    stage1_budget: _Stage1RequestBudget | None = None,
    root: Path | None = None,
    driver_factory: Any = Phase14TurnDriver,
    addendum_override: str | None = None,
) -> dict[str, Any]:
    root_dir = root or ROOT_DIR
    if task.arm in {"D_exec", "F_full"}:
        st = check_docker_sandbox_ready(budget.docker_image)
        if not st.get("ready"):
            raise DockerSandboxUnavailableError(f"Docker sandbox unavailable for `{task.arm}`: {st.get('reason')}")

    install_phase14_ci_patches_once(root_dir)
    import collab_intel.harness.episode as ep_mod
    import collab_intel.harness.llm as llm_mod

    scenario_dir = root_dir / task.scenario_rel_path
    is_text_control = task.text_control_interface_note is not None
    ep_meta, rec, _ = ep_mod.load_episode(scenario_dir)
    driver_options: dict[str, Any] = {}
    if is_text_control:
        if not isinstance(ep_meta.get("checker"), dict) or not ep_meta["checker"]:
            raise ValueError(f"Stage 1 text-control episode lacks its original checker: {scenario_dir}")
        driver_options.update(text_control=True, spec_override=Phase14ArmSpec(
            arm=task.arm, persist_notes=False, can_exec_python=False, has_prebuilt_tools=False,
            auto_delta_summary=False, tool_names=("submit_message",),
            interface_note=task.text_control_interface_note,
        ))
    if stage1_budget is not None:
        driver_options["meter_gateway_attempts"] = True
    seat_objs = list(ep_meta.get("seats") or [])
    env_seat_objs = list(ep_meta.get("environment_seats") or [])
    all_seats = [str(s["name"]) for s in seat_objs] + [str(s["name"]) for s in env_seat_objs]
    eval_seat_name = str(seat_objs[0]["name"])
    ep_out_dir = run_dir / "transcripts" / task.transcript_rel_dir
    ep_out_dir.mkdir(parents=True, exist_ok=True)
    safe_key = task.record_key.replace(":", "__")
    per_ep_usage = run_dir / "usage" / f"{safe_key}.jsonl"

    driver = driver_factory(
        creds=creds,
        model=task.model,
        arm=task.arm,
        episode_id=task.record_key,
        role_name=eval_seat_name,
        all_seats=all_seats,
        budget=budget,
        reasoning_effort=task.reasoning_effort,
        docker_semaphore=docker_semaphore,
        **driver_options,
    )
    if stage1_budget is not None:
        _guard_stage1_evaluated_requests(driver)
    if addendum_override is not None:
        addendum = addendum_override
    elif is_text_control:
        _, skill_text, _ = load_skill_for_family(task.skill_family)
        addendum = f"{skill_text}\n\n## Tool & Workspace Permissions\n{task.text_control_interface_note}"
    else:
        addendum = build_phase14_addendum(task.arm, task.skill_family)
    loop = asyncio.new_event_loop()
    runtime_ctx = _P14_CTX_VAR.set(
        _P14RuntimeContext(
            driver=driver,
            run_id=run_dir.name,
            record_key=task.record_key,
            arm=task.arm,
            eval_seat_name=eval_seat_name,
            addendum=addendum,
            loop=loop,
            outer_counter={"n": 0},
            per_ep_usage_log=per_ep_usage,
            run_usage_log=run_dir / "ci_usage.jsonl",
            stage1_budget=stage1_budget,
        )
    )

    partner_models = [budget.partner_model_alias for _ in range(max(1, len(seat_objs)))]
    t0 = time.monotonic()
    try:
        transcript = ep_mod.run_episode(
            scenario_dir,
            task.version,
            task.model,
            partner_models,
            seed=task.seed,
            out_dir=ep_out_dir,
        )
    finally:
        _P14_CTX_VAR.reset(runtime_ctx)
        try:
            loop.run_until_complete(driver.aclose())
        finally:
            loop.close()

    wall_s = round(time.monotonic() - t0, 2)
    score = transcript.get("score") or {}
    views = extract_score_views(score, transcript, ep_meta, rec=rec)
    jdiag = extract_judge_diagnostics(transcript)
    slug = llm_mod.model_slug(task.model)
    saved_json = ep_out_dir / slug / f"{task.version}_seed{task.seed}.json"

    turns_trace = [t.to_record_dict() for t in driver.turns]
    sys_prompt = str((transcript.get("system_prompts") or {}).get(eval_seat_name) or "")
    offline_draft_audit = audit_episode_drafts_offline(
        evaluated_seat=eval_seat_name,
        all_seats=all_seats,
        system_prompt=sys_prompt,
        turns_trace=turns_trace,
        raw_messages=transcript.get("messages") or [],
    )

    all_calls = driver.client.call_logs
    ep_usage_cost = 0.0
    if per_ep_usage.exists():
        for ln in per_ep_usage.read_text(encoding="utf-8").splitlines():
            if ln.strip():
                ep_usage_cost += float(json.loads(ln).get("cost_usd") or 0.0)

    return {
        "record_key": task.record_key,
        "run_id": run_dir.name,
        "arm": task.arm,
        "arm_order_index": task.arm_order_index,
        "model": task.model,
        "reasoning_effort": task.reasoning_effort,
        "condition_id": task.condition_id,
        "scenario_id": task.scenario_id,
        "mother_scenario_id": task.mother_scenario_id,
        "dimension": task.dimension,
        "skill_family": task.skill_family,
        "version": task.version,
        "role": task.role,
        "seed": task.seed,
        "stage_group": task.stage_group,
        "analysis_group": task.analysis_group,
        "pass": views["official_strict_pass"],
        "outcome_category": classify_ci_outcome(score),
        "raw_outcome": views["outcome"],
        "score_views": views,
        "judge_diagnostics": jdiag,
        **({"checker_sha256": hashlib.sha256(
            json.dumps(ep_meta["checker"], sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        ).hexdigest()} if is_text_control else {}),
        "offline_draft_audit": offline_draft_audit,
        "rounds_run": transcript.get("rounds_run"),
        "ended": views["ended"],
        "outer_rounds": len(driver.turns),
        "inner_llm_calls": sum(t.inner_llm_calls for t in driver.turns),
        "workspace_stats": driver.workspace.stats.to_dict(),
        "final_workspace_files": driver.workspace.snapshot_files(),
        "state_ledger_snapshot": driver.ledger.snapshot(),
        "auto_delta_history": driver.ledger._auto_delta_history,
        "prompt_tokens": sum(int(c.get("prompt_tokens") or 0) for c in all_calls),
        "completion_tokens": sum(int(c.get("completion_tokens") or 0) for c in all_calls),
        "reasoning_tokens": sum(int(c.get("reasoning_tokens") or 0) for c in all_calls),
        "eval_cost_usd": round(sum(float(c.get("cost_usd") or 0.0) for c in all_calls), 6),
        "per_episode_usage_log_cost_usd": round(ep_usage_cost, 6),
        "total_ci_cost_usd": round(float(transcript.get("cost_usd") or 0.0), 6),
        "wall_clock_s": wall_s,
        "transcript_path": str(saved_json.relative_to(root_dir)).replace("\\", "/") if saved_json.exists() else "",
        "turns_trace": turns_trace,
        "score_raw": score,
        "error": None,
    }


def run_phase14_batch(
    *,
    run_id: str,
    stage: StageName,
    manifest_path: Path | None = None,
    root: Path | None = None,
    initial_concurrency: int = 16,
    max_concurrency: int = 24,
    docker_concurrency: int = 6,
    max_budget_usd: float = 100.0,
    execute: bool = False,
    arms_filter: Sequence[Phase14Arm] | None = None,
    model_override: str | None = None,
    reasoning_effort_override: Any = _UNSET,
    show_progress: bool = True,
) -> dict[str, Any]:
    root_dir = root or ROOT_DIR
    manifest = load_phase14_manifest(manifest_path or (
        root_dir / "phase14" / "data" / STAGE1_MANIFEST_PATH.name if stage == STAGE1_NAME else None
    ))
    preview = build_preview_and_budget(
        manifest,
        stage=stage,
        concurrency=initial_concurrency,
        docker_concurrency=docker_concurrency,
        root=root_dir,
        arms_filter=arms_filter,
        model_override=model_override,
        reasoning_effort_override=reasoning_effort_override,
    )
    if not execute:
        return {"mode": "preview_only", **preview}

    stage = preview["stage"]
    stage1 = stage == STAGE1_NAME
    effective_manifest = dict(manifest)
    if model_override and str(model_override).strip():
        effective_manifest["model"] = str(model_override).strip()
    if reasoning_effort_override is not _UNSET:
        effective_manifest["reasoning_effort"] = _normalize_reasoning_effort(reasoning_effort_override)
    if arms_filter is not None:
        effective_manifest["arms"] = list(dict.fromkeys(arms_filter))

    tasks = expand_stage_tasks(
        manifest,
        stage=stage,
        arms_filter=arms_filter,
        model_override=model_override,
        reasoning_effort_override=reasoning_effort_override,
    )
    if stage1:
        for path in {t.scenario_rel_path for t in tasks if t.text_control_interface_note is not None}:
            ep, _, _ = _load_utf8_episode(root_dir / path)
            if not isinstance(ep.get("checker"), dict) or not ep["checker"]:
                raise ValueError(f"Stage 1 text-control episode lacks its original checker: {path}")
    if any(t.arm in {"D_exec", "F_full"} for t in tasks) and not preview["docker_sandbox_status"].get("ready"):
        raise DockerSandboxUnavailableError(f"Docker sandbox unavailable: {preview['docker_sandbox_status'].get('reason')}")

    run_dir = root_dir / "phase14" / "runs" / run_id
    run_dir.mkdir(parents=True, exist_ok=True)
    frozen = run_dir / "frozen_manifest.json"
    usage_log = run_dir / "ci_usage.jsonl"
    out_jsonl = run_dir / "episodes.jsonl"
    if stage1 and (frozen.exists() or out_jsonl.exists() or usage_log.exists()):
        if not frozen.exists() or load_phase14_manifest(frozen) != effective_manifest:
            raise ValueError(f"Run {run_id!r} already contains a different or missing frozen manifest.")
    if stage1:
        if not math.isfinite(max_budget_usd) or max_budget_usd <= 0:
            raise ValueError("Stage 1 requires a positive, finite run budget.")
        max_budget_usd = min(max_budget_usd, float(manifest["max_run_usd"]))
        existing_spend = 0.0
        if usage_log.exists():
            with usage_log.open(encoding="utf-8") as usage_file:
                existing_spend = sum(float(json.loads(line).get("cost_usd") or 0.0) for line in usage_file if line.strip())
        stage1_budget = _Stage1RequestBudget(max_budget_usd, existing_spend)
    else:
        stage1_budget = None

    frozen.write_text(json.dumps(effective_manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    (run_dir / "run_meta.json").write_text(
        json.dumps(
            {
                "run_id": run_id,
                "stage": stage,
                "fingerprints": compute_code_fingerprints(root_dir),
                "docker_status": preview["docker_sandbox_status"],
                **({"max_budget_usd": max_budget_usd} if stage1 else {}),
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    creds = load_credentials(root_dir)
    setup_phase14_ci_env(
        usage_log=usage_log,
        root=root_dir,
        creds=creds,
        manifest=effective_manifest,
        max_budget_usd=max_budget_usd if stage1 else 300,
    )

    done = load_completed_keys(out_jsonl)
    pending = [t for t in tasks if t.record_key not in done]

    scheduler = AdaptivePoolScheduler(
        initial_concurrency=initial_concurrency,
        max_concurrency=max_concurrency,
        docker_max_concurrency=docker_concurrency,
        max_budget_usd=max_budget_usd,
    )
    work_items = [
        {"key": t.record_key, "pool": t.model, "est_cost_usd": t.est_cost_usd, "task": t}
        for t in pending
    ]

    progress_count = len(done)
    progress_lock = threading.Lock()
    task_budget = replace(
        FROZEN_BUDGET, partner_model_alias=effective_manifest["partner_config"]["alias"],
        judge_model_alias=effective_manifest["judge_config"]["alias"],
    )

    def _worker(item: dict[str, Any]) -> dict[str, Any]:
        nonlocal progress_count
        t: Phase14EpisodeTask = item["task"]
        rec = run_single_phase14_task(
            t,
            run_dir=run_dir,
            creds=creds,
            docker_semaphore=scheduler.docker_semaphore,
            stage1_budget=stage1_budget,
            budget=task_budget,
            root=root_dir,
        )
        append_jsonl_atomic(out_jsonl, rec)
        if show_progress:
            with progress_lock:
                progress_count += 1
                status = "PASS" if rec.get("pass") else "FAIL"
                print(f"[phase14:{run_id} {progress_count}/{len(tasks)}] {status} {t.record_key}", file=sys.stderr, flush=True)
        return rec

    sched_res = scheduler.run_all(work_items, _worker)
    for err in sched_res["errors"]:
        append_jsonl_atomic(out_jsonl, {"record_key": err["key"], "error": err["error"]})

    (run_dir / f"scheduler_telemetry_{stage}.json").write_text(
        json.dumps(
            {
                "stage": stage,
                "skipped_resumed": len(done),
                "completed_now": sched_res["completed_count"],
                "error_count": sched_res["error_count"],
                "wall_clock_s": sched_res["wall_clock_s"],
                "peak_concurrency": sched_res["peak_concurrency"],
                "throughput_per_min": sched_res["throughput_per_min"],
                "budget": sched_res["budget"],
                **({"run_usage_cost_usd": round(stage1_budget.spent, 6)} if stage1_budget else {}),
                "pools": sched_res["pools"],
                "timeline": sched_res["timeline"],
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return {
        "mode": "executed",
        "run_id": run_id,
        "skipped_resumed": len(done),
        "completed_now": sched_res["completed_count"],
        "errors": sched_res["errors"],
        "peak_concurrency": sched_res["peak_concurrency"],
        "wall_clock_s": sched_res["wall_clock_s"],
        **({"run_usage_cost_usd": round(stage1_budget.spent, 6), "max_budget_usd": stage1_budget.cap} if stage1_budget else {}),
    }
