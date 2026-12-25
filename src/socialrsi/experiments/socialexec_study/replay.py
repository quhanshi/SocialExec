"""Scorer-only paired continuations. This entry point has no model client."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import replace
from pathlib import Path

from socialrsi.adapters.benchmarks.hanabi.adapter import HanabiAdapter
from socialrsi.runtime.storage import run_lock, save_snapshot

from . import design
from .common import digest, file_digest, mean, ratio, require
from .decision import legal
from .games import advance_visible, opening
from .guest import Workspace
from .journal import Journal


def continuation(task, history, index, move, image, cache):
    """Rebuild the native prefix and the frozen policy's private memory from turn one."""
    seat = task.evaluated_seat
    workspace = Workspace(task, image, cache)
    with opening(task) as (game, state):
        # The reviewed log stores model-visible actions, even when the continuation uses Program.
        if task.benchmark == "hanabi":
            game = HanabiAdapter()
        cursor = 0
        while not game.is_terminal(state):
            view = game.seat_view(state, seat).extra_visible
            if cursor <= index:
                require(digest(view) == digest(history[cursor]["visible"]), "replay observation mismatch")
            # Even while the prefix forces historical actions the frozen policy
            # processes observed feedback once. Each fork gets a fresh guest.
            advice = workspace.begin(game, state, seat, cursor + 1)
            if cursor < index:
                action = history[cursor]["move"]
            elif cursor == index:
                action = move
            else:
                require(advice is not None, "missing frozen continuation")
                action = advice["move"]
            require(legal(task.benchmark, view, action), "illegal replay action")
            before = game.workspace_moves(state, seat)
            advance_visible(game, state, seat, action)
            if cursor < index or (cursor == index and move == history[index]["move"]):
                observed = game.workspace_moves(state, seat)[len(before) :]
                require(digest(observed) == digest(history[cursor]["feedback"]), "replay response mismatch")
            cursor += 1
        raw = game.score(state)
        require(
            cursor > index and raw["primary_score"] is not None and not raw.get("parse_failed"),
            "replay did not reach a valid fork and termination",
        )
        return {"score": raw["primary_score"], "turns": cursor, "termination": raw["termination_reason"]}


def compare(job, episode, template, image, cache):
    # Force exactly one of the two decisions, then apply the same selected
    # Program to both histories. Never reuse the learned files of either arm.
    task = replace(job.data, arm="Program", arm_alias="Program", initial_workspace=template)
    history = episode["turns"]
    require(episode["opening"] == task.opening_sha256, "replay opening mismatch")
    rows = []
    for i, step in enumerate(history):
        if step.get("draft") is None:
            continue
        first, last = step["draft"]["move"], step["move"]
        require(step["final"]["move"] == last and step["turn"] == i + 1, "inconsistent decision log")
        entry = dict(turn=i + 1, draft=first, final=last, changed=first != last, delta=0)
        if first != last:
            for branch, move in (("draft", first), ("final", last)):
                name = f"{i+1}/{branch}"

                def run():
                    def memo(key, stamp, compute):
                        return cache(f"fork/{name}/{key}", stamp, compute)

                    return continuation(task, history, i, move, image, memo)

                entry[branch + "_outcome"] = cache(f"outcome/{name}", digest(move), run)
            entry["delta"] = entry["final_outcome"]["score"] - entry["draft_outcome"]["score"]
        rows.append(entry)
    return rows


def describe(rows):
    deltas = [r["delta"] for r in rows if r["changed"]]
    return dict(
        changes=ratio(len(deltas), len(rows)),
        mean_if_changed=mean(deltas),
        mean_all_opportunities=mean(r["delta"] for r in rows),
        loss_rate_if_changed=ratio(sum(x < 0 for x in deltas), len(deltas)),
        improved=sum(x > 0 for x in deltas),
        tied=deltas.count(0),
        worsened=sum(x < 0 for x in deltas),
    )


def export(root):
    with run_lock(root), Journal(root) as db:
        meta = db.get("manifest")
        require(meta and meta["suite"] in ("pilot", "screen"), "review replay needs pilot or screen")
        protocol = meta["protocol"]
        require(protocol["code_sha256"] == design.code_hash(meta["suite"]), "original protocol changed")
        jobs = design.jobs(meta["suite"], meta["only"])
        require({j.record_key: j.spec for j in jobs} == meta["jobs"], "source conditions changed")
        results = db.results()
        selected = [j for j in jobs if j.arm in ("SelfReview", "BothChecks", "Generic", "ReadOnly")]
        missing = [j.record_key for j in selected if results.get(j.record_key, {}).get("score") is None]
        completed = [j for j in selected if j.record_key not in missing]
        if any(
            t["draft"]["move"] != t["move"]
            for j in completed
            for t in results[j.record_key]["turns"]
            if t.get("draft")
        ):
            require(design.environment(jobs) == protocol["images"], "replay environment changed")
        _, templates = design.programs()
        grouped = defaultdict(list)
        rows = {}
        scorer = file_digest(Path(__file__))
        with Journal(root / "review_replay", create=True) as replay:
            for job in completed:
                key, name = job.record_key, job.data.benchmark
                template = templates[name]
                stamp = digest([scorer, protocol, job.spec, results[key], template.sha256])

                def cache(step, signature, compute):
                    return replay.cache(stamp, step, signature, compute)

                rows[key] = compare(job, results[key], template, protocol["images"]["guest"], cache)
                grouped[f"{name}/{job.arm}"].extend(rows[key])
        report = dict(
            development_only=True,
            mode=protocol["mode"],
            continuation="frozen_selected_program",
            scoring_unit="review_opportunity",
            replay_sha256=scorer,
            new_gateway_requests=0,
            missing_or_unfinished=missing,
            by_group={k: describe(v) for k, v in grouped.items()},
            by_job=rows,
        )
        save_snapshot(root / "review_replay.json", report)
        return report
