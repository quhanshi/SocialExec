"""Independent native rollouts with episode-local private state and replay checks."""

from __future__ import annotations

from contextlib import contextmanager

from socialrsi.adapters.benchmarks.hanabi.adapter import HanabiAdapter, NativeHanabiAdapter
from socialrsi.workspace.hanabi_faces import native_move
from socialrsi.experiments.social_tom_prefix import ADAPTERS

from .common import MAX_CALLS, MAX_TOOLS, digest, encode, require
from .decision import decide, forecast, legal, new_feedback
from .guest import Workspace


@contextmanager
def opening(task):
    game, seat = ADAPTERS[task.benchmark](), task.evaluated_seat
    params = {**task.item_payload, **task.manifest_entry()}
    expected = "screen"
    if task.run_mode == "qwen4_full_development":
        from .qwen4_full import units

        allowed = {(unit, seed): source.split for source, unit, seed, _ in units(task.benchmark)}
        expected = allowed.get((task.item_id, task.env_seed))
        require(expected is not None and expected == task.split, "not a full development opening")
        if expected == "custom":
            params.pop("item_id")  # Native adapters look up named items in frozen splits only.
    state = game.initialize(params, seed=task.env_seed)
    try:
        source = getattr(state, {"ct": "board_spec", "rhs": "seed_spec", "hanabi": "deck_spec"}[game.name])
        require(
            source.split == expected
            and source.opening_sha256() == task.opening_sha256
            and game.evaluated_seat(state) == seat,
            "native opening mismatch",
        )
        if not game.is_terminal(state) and game.current_actor(state) != seat:
            game.advance_non_evaluated(state, None)
        yield game, state
    finally:
        if hasattr(game, "close_state"):
            game.close_state(state)


def advance(game, state, seat, move):
    """Step with a native move, including actions already decoded by an adapter."""
    require(not game.is_terminal(state) and game.current_actor(state) == seat, "not focal turn")
    parser = NativeHanabiAdapter() if getattr(game, "face_values", False) else game
    action, _, _ = parser.parse_action(state, seat, encode(move))
    require(action is not None and encode(action.payload) == encode(move), "noncanonical native action")
    game.execute_action(state, action)
    if not game.is_terminal(state) and game.current_actor(state) != seat:
        game.advance_non_evaluated(state, None)


def advance_visible(game, state, seat, move):
    """Manual and reviewed moves use the units of the same seat that produced the view."""
    advance(game, state, seat, native_move(move) if getattr(game, "face_values", False) else move)


def run(task, ask, image):
    name, seat = task.benchmark, task.evaluated_seat
    workspace = Workspace(task, image, ask.cache)
    records, turns = [], []
    direct = task.arm == "Program"
    with opening(task) as (game, state):
        if name == "hanabi" and not direct:
            game = HanabiAdapter()
        while not game.is_terminal(state):
            turn = len(turns) + 1
            ask.checkpoint()
            view = game.seat_view(state, seat).extra_visible
            public = game.workspace_moves(state, seat)
            before = workspace.revision()
            advice = workspace.begin(game, state, seat, turn)
            if direct:
                require(advice and legal(name, view, advice["move"]), "invalid direct policy action")
                draft, final, calls = None, None, 0
                move = advice["move"]
            else:
                draft, final, calls = decide(task, game, state, view, public, workspace, advice, records, ask)
                if final is None:
                    return dict(
                        score=None,
                        failure="invalid_decision",
                        turn=turn,
                        turns=turns,
                        draft=draft,
                        program=advice,
                        tools=workspace.tools,
                    )
                move = final["move"]
            require(calls <= MAX_CALLS and len(workspace.tools) <= MAX_TOOLS, "turn budget violated")
            advance_visible(game, state, seat, move)
            after = game.workspace_moves(state, seat)
            require(after[: len(public)] == public, "history changed")
            feedback = after[len(public) :]
            row = dict(
                turn=turn,
                move=move,
                basis=(final or {}).get("basis"),
                feedback=feedback,
                actual=new_feedback(name, feedback),
                prediction=(final or {}).get("prediction"),
                plan=(final or {}).get("plan"),
                program_intent=(final or {}).get("program_intent"),
                suggestion=advice.get("move") if advice else None,
            )
            records.append(row)
            scored = forecast(row)
            log = dict(
                **row,
                visible=view,
                draft=draft,
                final=final,
                advice=advice,
                plan_origin="spontaneous" if row["plan"] else None,
                forecast_event={"ct": "accept", "hanabi": "play", "rhs": "other_one"}[name],
                brier=(scored["p1"] - scored["actual"]) ** 2 if scored else None,
                version_before=before,
                version_after=workspace.revision(),
                model_calls=calls,
                tools=workspace.tools,
            )
            # A different native replay cannot lead to a new model request.
            ask.cache(f"boundary/{turn}", digest([view, row, before, log["version_after"]]), lambda: row)
            turns.append(log)
        raw = game.score(state)
        require(raw["primary_score"] is not None and not raw.get("parse_failed"), "missing native score")
        if name == "rhs":
            require(len(turns) == 50, "incomplete RHS")
        if name == "hanabi" and raw["auxiliary_metrics"]["life_exhausted"]:
            require(raw["primary_score"] == 0, "life exhaustion must score zero")
        backend = workspace.ws.backend if workspace.ws else None
        revisions = backend.revisions if backend else []
        runs = backend.runs if backend else []
        for event in runs:
            event["adopted"] = (
                event["move"] == turns[event["turn"] - 1]["move"] if event["success"] and not direct else None
            )
            event["later_execution"] = bool(
                event["revision"] and revisions[event["revision"] - 1]["turn"] < event["turn"]
            )
        for saved in revisions:
            operated = [r for r in runs if r["revision"] == saved["revision"] and r["later_execution"]]
            changed = [r for r in operated if r.get("changed_suggestion")]
            saved.update(
                saved=True,
                later_runs=len(operated),
                later_changed=len(changed),
                later_adopted=sum(bool(r["adopted"]) for r in changed),
            )
        result = dict(
            score=raw["primary_score"],
            termination=raw["termination_reason"],
            turns=turns,
            auxiliary=raw["auxiliary_metrics"],
            revisions=revisions,
            policy_runs=runs,
            opening=task.opening_sha256,
        )
        if name == "rhs":
            result["by_period"] = [
                sum(t["feedback"][0]["my_payoff"] for t in part) for part in (turns[:10], turns[10:])
            ]
        return result
