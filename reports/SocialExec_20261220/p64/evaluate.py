"""P64 seat-only paired diagnostic, for frozen originals or separately versioned repairs."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import csv
import json
from pathlib import Path
from statistics import fmean

from reports.SocialExec_20261220.p62.verify import opening
from reports.SocialExec_20261220.p64.generate import HERE, ROOT, digest
from socialrsi.agents.social_tom.baseline_specs import FrozenProgram
from socialrsi.agents.social_tom.local_baselines import LocalAgent, player_seed, FrozenRunner, r18_suggestion
from socialrsi.agents.social_tom.methods import SOCIAL_TOM_BUDGET_POLICY
from socialrsi.experiments.social_tom_suite import _docker_image_id
from socialrsi.experiments.resources import sha256_file
from socialrsi.runtime.storage import save_snapshot

SPLITS = {"ct": ("added_ct", "original_ct"), "rhs": ("original_rhs",), "hanabi": ("added_hanabi",)}
N = {"ct": 8, "rhs": 6, "hanabi": 4}


def read(path):
    return json.loads(path.read_bytes())


def cases(game):
    p63 = HERE.parent/"p63/v01/pairs.csv"
    with p63.open(encoding="utf-8-sig") as f:
        archived = {r["pair"]: r for r in csv.DictReader(f)}
    rows = []
    for batch in SPLITS[game]:
        path = ROOT/"runs/socialexec_p63/v01"/batch/"frozen_manifest.json"
        tasks = sorted(read(path)["tasks"], key=lambda t: (t["item_id"], t["evaluated_seat"]))
        for t in tasks[:4] if game == "ct" else tasks:
            ref = archived[t["pair_key"]]
            assert (ref["game"], ref["item"], ref["opening"], ref["other"], ref["seat"], int(ref["seed"])) == (
                game, t["item_id"], t["opening_sha256"], t["other_roles"], t["evaluated_seat"], t["env_seed"])
            assert ref["split"] == t["split"] and ref["split"] in ("screen", "offline_dev")
            rows.append((t, ref))
    assert len(rows) == len({t["pair_key"] for t, _ in rows}) == N[game]
    return rows


def actor_seed(t):
    return player_seed(t["benchmark"], t["item_id"], t["evaluated_seat"], t["repeat"])


def advance(adapter, state, action):
    adapter.execute_action(state, action)
    if not adapter.is_terminal(state) and adapter.current_actor(state) != action.seat:
        adapter.advance_non_evaluated(state, None)


def fixed(t, ref, programs, image):
    """Replay R18's unmodified closed loop. Shadow outputs never affect this trajectory."""
    seat = t["evaluated_seat"]
    result = {key: [] for key in programs}
    # Record all seat inputs while the native simulator is live. Keep hidden truth out of the guest.
    frames = []
    with opening(t) as (adapter, state):
        while not adapter.is_terminal(state):
            assert adapter.current_actor(state) == seat
            view = adapter.seat_view(state, seat).extra_visible
            suggestion = r18_suggestion(adapter, state, seat, len(frames)+1)
            action, _, _ = adapter.parse_action(state, seat, json.dumps(suggestion))
            assert action and action.payload == suggestion
            frames.append((json.loads(json.dumps(view)), suggestion))
            advance(adapter, state, action)
        score = adapter.score(state)["primary_score"]
        assert score == float(ref["script"]), "Different R18 score for " + t["pair_key"]
    for key, program in programs.items():
        with closing(FrozenRunner(program, actor_seed(t), image, None)) as runner:
            for view, expected in frames:
                payload, audit = runner.act(view)
                valid = legal(t["benchmark"], view, payload)
                result[key].append(dict(expected=expected, proposed=payload, valid=valid,
                                        match=valid and payload == expected, **audit))
                if not valid:
                    break
    return len(frames), result


def legal(game, v, action):
    if not isinstance(action, dict):
        return False
    if game == "hanabi":
        return action in v["legal_moves"] and all(type(action[k]) is int for k in
            ("card_index", "rank", "target_offset") if k in action)
    kind = action.get("action")
    if game == "rhs":
        return type(kind) is int and kind in (0, 1)
    if kind != "propose":
        return kind == "withdraw" or (kind == "accept" and v["can_accept"])
    offer = action.get("offer")
    return (isinstance(offer, list) and len(offer) == len(v["total_chip_pool"]) and
            all(type(i) is int and 0 <= i <= n for i,n in zip(offer, v["total_chip_pool"])))


def live(t, program, image):
    """One native continuation per sample. The runner sees only its own observations."""
    seat = t["evaluated_seat"]
    agent = LocalAgent("frozen_policy", t["benchmark"], SOCIAL_TOM_BUDGET_POLICY,
                       actor_seed(t), program, image)
    moves = []
    with closing(agent), opening(t) as (engine, state):
        while not engine.is_terminal(state):
            assert engine.current_actor(state) == seat
            res = agent.decide_turn(adapter=engine, state=state, seat_name=seat,
                                    turn_idx=len(moves)+1, tag_prefix="p64")
            assert not res.call_records and res.budget["model_calls"] == 0
            move = res.action.payload if res.action else None
            moves.append(dict(move=move, error=res.error_msg, **res.audit))
            if res.action is None:
                return None, res.error_category, moves
            advance(engine, state, res.action)
        stats = engine.score(state)
        return stats["primary_score"], stats["termination_reason"], moves


def evaluate(t, ref, programs, image, destination):
    name = t["item_id"]+"_"+t["evaluated_seat"]
    pending = {}
    for key, program in programs.items():
        path = destination/key/(name+".json")
        if path.is_file():
            prev = read(path)
            if (prev["program_sha256"] != program.sha256 or prev["pair"] != t["pair_key"]
                    or prev["opening"] != ref["opening"] or prev["image"] != image):
                raise ValueError("Changed program, image or condition. Use a new run directory.")
        else:
            pending[key] = program
    if not pending:
        return
    count, traces = fixed(t, ref, pending, image)
    for key, draft in pending.items():
        fixed_trace = traces[key]
        if len(fixed_trace) == 1 and not fixed_trace[0]["valid"]:
            # Same policy, seed and opening. No post-error action or second try.
            score, status, moves = None, "invalid_initial_action", []
        else:
            score, status, moves = live(t, draft, image)
            if moves and moves[0]["move"] is not None:
                assert moves[0]["move"] == fixed_trace[0]["proposed"], "Initial decision not reproducible"
        row = dict(key=key, program_sha256=draft.sha256, pair=t["pair_key"], opening=ref["opening"],
                   image=image, actor_seed=actor_seed(t), game=t["benchmark"], item=t["item_id"],
                   seat=t["evaluated_seat"], other=t["other_roles"], script_score=float(ref["script"]),
                   r18_score=float(ref["candidate"]), text_score=float(ref["text"]),
                   fixed_n=count, fixed=fixed_trace, score=score, status=status, moves=moves)
        save_snapshot(destination/key/(name+".json"), row)
        print(key, name, score, status, f"{sum(f['match'] for f in fixed_trace)}/{count}", flush=True)


def shape_control():
    """Manual schema sensitivity check, explicitly outside the autonomous sample."""
    parent = read(HERE/"repairs/ct-03.json")
    original = 'board = obs.get("board")'
    replacement = 'board = [c for row in obs["board"] for c in row]'
    assert parent["sha256"] == digest(parent["source"])
    assert parent["source"].count(original) == 1
    source = parent["source"].replace(original, replacement)
    return dict(format="socialrsi.frozen.v1", record_key="ct-03", benchmark="ct",
                mode="manual_shape_only", parent=parent["sha256"], model_calls=0,
                sha256=digest(source), syntax="ok", source=source)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("game", choices=SPLITS)
    cli.add_argument("--source", choices=("programs","repairs","shape"), default="programs")
    cli.add_argument("--workers", default=2, type=int)
    args = cli.parse_args()
    if args.source == "shape":
        if args.game != "ct":
            cli.error("The separate shape diagnostic is CT-only")
        path = HERE/"shape/ct-03.json"
        control = shape_control()
        if path.exists() and read(path) != control:
            raise ValueError("Unexpected shape control contents")
        if not path.exists():
            save_snapshot(path, control)
    files = sorted((HERE/args.source).glob(args.game+"-*.json"))
    if args.source=="programs" and len(files) != 3:
        raise RuntimeError("Missing synthesis responses")
    programs = {p.stem: FrozenProgram.read(p, args.game) for p in files
                if read(p)["syntax"] == "ok" and read(p)["source"].strip()}
    if not programs:
        raise RuntimeError("No syntactically valid program to run")
    image = _docker_image_id("socialexec-ci:py312")
    if not image:
        raise RuntimeError("Cannot inspect the pinned Docker image")
    dest = ROOT/"runs/socialexec_p64"/("test_"+args.source)
    rows = cases(args.game)
    with ThreadPoolExecutor(max_workers=args.workers) as executor:
        futures = [executor.submit(evaluate, t, ref, programs, image, dest) for t,ref in rows]
        for f in futures:
            f.result()
    for key in programs:
        data = [read(p) for p in (dest/key).glob("*.json")]
        assert len(data)==N[args.game]
        valid = [d["score"] for d in data if d["score"] is not None]
        print(key, "completed", len(valid), "/", len(data), "average", fmean(valid) if valid else None)


if __name__ == "__main__":
    main()
