"""Shared fixed-opening extraction, source validation, and offline CI preflight utilities.

Reused by Study A (`workspace/fixed_opening_v1`) and Study B (`workspace/perspective_simulation_v1`).
"""
from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path
from typing import Sequence
from unittest.mock import patch

from socialrsi.adapters.models.config import DEFAULT_MODEL, LEGACY_FLASH
from socialrsi.adapters.benchmarks.ci.dual_adapter import CURRENT, instrument_live_history
from socialrsi.adapters.benchmarks.ci.dual_workspace import DualWorkspace, tools_for
from socialrsi.adapters.benchmarks.ci.loader import ensure_ci_on_path
from socialrsi.adapters.benchmarks.ci.opening import Opening
from socialrsi.analysis.loader import load_manifest, load_valid_episodes, transcript_folder
from socialrsi.experiments import social_interaction as si


def source_task(task, sources):
    """The Phase 17 prefix belongs to the original model, never to the new actor."""
    if sources == ("p17_next408_v1", "p17_social60_s12_v1") and task.model == DEFAULT_MODEL:
        return replace(task, model=LEGACY_FLASH)
    return task


def load_base_openings(
    bases: Sequence[si.Task],
    *,
    root: Path,
    source_root: Path,
    sources: tuple[str, str],
) -> tuple[list[si.Task], dict[tuple[str, int], Opening]]:
    """Load and strictly validate frozen Base openings from source_root/{seed0_run, seed12_run}."""
    ordered = list(bases)
    inputs = si.preview(ordered, root)
    openings: dict[tuple[str, int], Opening] = {}
    for batch, run_id in enumerate(sources):
        folder = source_root / run_id
        manifest = load_manifest(folder)
        if not manifest or manifest.get("ci_commit") != si.PIN:
            raise ValueError(f"Missing or incompatible frozen manifest in {folder}")
        rows = load_valid_episodes(folder)
        inventory = {t["record_key"] for t in manifest["tasks"]}
        for task in ordered:
            if bool(task.seed) != bool(batch):
                continue
            task = source_task(task, sources)
            key = task.record_key
            if key not in inventory or key not in rows or inputs["environment_by_path"][task.path] != "chat":
                raise ValueError(f"Missing Base chat task {key}")

            def _fingerprints(m: dict) -> dict:
                return {k: v for k, v in m["scenario_hashes"].items() if k.startswith(task.path + "/")}

            if not _fingerprints(inputs) or _fingerprints(inputs) != _fingerprints(manifest):
                raise ValueError(f"Scenario inputs changed for {key}")
            path = transcript_folder(folder, "base", key) / "official.json"
            transcript = json.loads(path.read_text(encoding="utf-8-sig"))
            if (transcript["evaluated_model"], transcript["version"], transcript["seed"]) != (
                task.model,
                task.version,
                task.seed,
            ):
                raise ValueError(f"Source mismatch for {key}")
            try:
                openings[(task.scenario, task.seed)] = Opening.extract(transcript)
            except Exception as exc:
                raise ValueError(f"Invalid opening for {key}: {exc}") from exc
    return ordered, openings


def build_opening_sources(
    bases: Sequence[si.Task],
    openings: dict[tuple[str, int], Opening],
    *,
    sources: tuple[str, str],
) -> list[dict]:
    """Serialize ordered opening provenance records using kind=='partner' for partner_first."""
    return [
        {
            "scenario": t.scenario,
            "seed": t.seed,
            "source": sources[int(bool(t.seed))],
            "base_key": source_task(t, sources).record_key,
            "sha256": openings[t.scenario, t.seed].sha256,
            "partner_first": openings[t.scenario, t.seed].partner_first,
        }
        for t in bases
    ]


def verify_openings_offline(tasks: Sequence[si.Task], study: si.ChatStudy, root: Path) -> dict:
    """Offline CI preflight: replay every branch to its first evaluated decision with 0 API calls."""
    ensure_ci_on_path(root)
    from collab_intel.harness import episode as ep, llm

    class AtDecision(Exception):
        pass

    def block(*args, **kwargs):
        raise RuntimeError("Unexpected request before the first decision")

    expected_state: dict = {"tools": [], "forced_first": False}

    def intercept(model, system, messages, tools=None, **kwargs):
        scope = CURRENT.get()
        if scope is None or not scope.opening_replay.live or model != scope.model:
            raise RuntimeError("Unexpected evaluated call during preflight")
        if expected_state["forced_first"]:
            # In forced-first Round 1 Step 1 (neutral private draft), tools must be None and
            # arm-specific interface notes must NOT be exposed yet.
            if tools is not None or kwargs.get("max_tokens") != study.policy.max_tokens_per_call:
                raise RuntimeError("Unexpected forced-first draft request during preflight")
        else:
            if (
                [t["name"] for t in (tools or [])] != expected_state["tools"]
                or kwargs.get("max_tokens") != study.policy.max_tokens_per_call
            ):
                raise RuntimeError("Unexpected evaluated call during preflight")
        raise AtDecision

    skill = si.load_universal_skill(root)[0]
    original = ep.load_episode

    def load(path):
        meta, rec, folder = original(path)
        if meta["environment"] != "chat":
            raise ValueError("Expected chat")
        return {**meta, "evaluated_addendum": skill}, rec, folder

    run = instrument_live_history(ep.run_episode)
    verified = 0
    partner_counts = {0: 0, 1: 0, 2: 0}
    event_openings = 0
    seen_openings: set[tuple[str, int]] = set()
    with (
        patch.object(ep, "load_episode", load),
        patch.object(ep, "call_model", intercept),
        patch.object(llm, "_call_once", block),
    ):
        for task in tasks:
            c = study.conditions[task.arm]
            mode = si.workspace_mode(c.source_arm, "chat")
            replay = study.opening_factory(task, skill)
            key_pair = (task.scenario, task.seed)
            if key_pair not in seen_openings:
                seen_openings.add(key_pair)
                pc = replay.opening.partner_count
                partner_counts[pc] = partner_counts.get(pc, 0) + 1
                if replay.opening.event_count > 0:
                    event_openings += 1
            expected_state["tools"] = [t["name"] for t in tools_for(mode) + (c.tools.definitions() if c.tools else [])]
            expected_state["forced_first"] = bool(getattr(c, "forced_first_turn", False))
            scope = si.EpisodeScope(
                task.model,
                replay.opening.episode,
                task.version,
                skill,
                DualWorkspace(mode),
                None,
                None,
                extra_tools=c.tools,
                chat_budget_policy=study.policy,
                chat_interface=c.interface,
                turn_local_notes=c.turn_local_notes,
                chat_output_cap=study.policy.max_tokens_per_call,
                opening_replay=replay,
                forced_first_turn=bool(getattr(c, "forced_first_turn", False)),
                consult_view=getattr(c, "consult_view", None),
                forced_consult_interface=getattr(c, "consult_interface", None),
            )
            token = CURRENT.set(scope)
            try:
                run(si.source_dir(root, task.path), task.version, task.model, ["p17-partner"], seed=task.seed, out_dir=None)
            except AtDecision:
                verified += 1
            else:
                raise RuntimeError(f"No evaluated turn during preflight for {task.record_key}")
            finally:
                CURRENT.reset(token)
    return {
        "verified_branches": verified,
        "openings": len(study.protocol["openings"]),
        "partner_counts": {str(k): v for k, v in sorted(partner_counts.items())},
        "public_event_openings": event_openings,
        "api_calls": 0,
    }
