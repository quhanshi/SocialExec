"""Replay only P68 CodeActMemory guest code on the original observations. No inference."""
from __future__ import annotations

import argparse
import ast
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from dataclasses import replace
import json
import re

from reports.SocialExec_20261220.p66.core import read, save_table
from reports.SocialExec_20261220.p67 import world
from socialrsi.agents.social_tom.inference_baselines import InferenceAgent
from socialrsi.agents.social_tom.local_baselines import player_seed
from socialrsi.experiments.social_tom_suite import _docker_image_id
from socialrsi.runtime.storage import read_jsonl
from . import plan, report
from .pilot_analysis import RUN, literal_submit

FIELDS = ("ok", "stdout", "stderr", "timed_out")
MODES = ("keep", "drop_data", "reset")


def syntax(code):
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return set(), set(), set(), False
    names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load)}
    writes = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
    writes.update(n.name for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.ClassDef)))
    imports = {x.asname or x.name.split(".")[0] for n in ast.walk(tree)
               if isinstance(n, (ast.Import, ast.ImportFrom)) for x in n.names}
    return names, writes, imports, literal_submit(tree)


def no_model(*args, **kwargs):
    raise AssertionError("No model requests in this replay")


def new_agent(task, image):
    return InferenceAgent(task.arm, call_model=no_model, model=task.model,
                          reasoning_effort=task.effort, budget_policy=task.budget_policy,
                          docker_image=image, semaphore=None,
                          seed=player_seed(task.benchmark, task.item_id, task.evaluated_seat, task.repeat))


def clear_data(actor, imports):
    """Remove earlier user bindings only. Leave imported names, Python state and RNG untouched."""
    if actor.session is None:
        return
    # The actual snippets inject obs again. Do not leave an extra probe name in globals().
    keep = sorted({"__name__", "__builtins__", "submit", "_rng"} | imports)
    result = actor.session.run_code(
        "for _audit_name in tuple(globals()):\n"
        f"    if _audit_name not in {keep!r}:\n"
        "        del globals()[_audit_name]\n"
        "del _audit_name")
    assert result["ok"] and not result.get("sandbox_error") and not result["stdout"]


def run_block(actor, snippet, obs, turn, slow=False):
    # InferenceAgent uses the same isolated Docker worker and action callback as the pilot.
    if slow:
        # This is a post-hoc value check, not a timing measurement. A 200k-sample block
        # on D24 can take longer with three interpreters under local CPU contention.
        limits = actor.session.budget
        actor.session.budget = replace(limits, python_timeout_s=45.0)
    try:
        result = actor._run_code(snippet, obs, turn)
    finally:
        if slow:
            actor.session.budget = limits
    if result.get("sandbox_error") or result["timed_out"]:
        raise RuntimeError(f"turn {turn} sandbox failure, timeout={result['timed_out']}, slow={slow}")
    submitted = actor._submitted.payload if actor._submitted is not None else None
    return {**{k: result.get(k) for k in FIELDS}, "move": submitted}


def compare(observed, replayed, delivered):
    """Exclude elapsed time. The agent stops on submit without sending the final stdout."""
    diff = [k for k in (*FIELDS, "move") if observed[k] != replayed[k]]
    return ",".join(diff), "move" in diff or bool(delivered and diff)


def reset_line_offset(before, after):
    # A fresh interpreter prepends import random and the seed statement on the first block.
    def shift(match):
        return match[1] + str(int(match[2]) + 2)
    return before != after and re.sub(r'(File "<codeact>", line )(\d+)', shift, before) == after


def error_type(out):
    found = re.findall(r"(?m)^([a-zA-Z]+(?:Error|Exception)):", out["stderr"] or "")
    return found[-1] if found else ""


def replay(job):
    task, logged, image = job
    seat = task.evaluated_seat
    meta = dict(game=task.benchmark, item=task.item_id, seat=seat, other=task.other_roles)
    trace = read(RUN / logged["trace"])
    imports, writes = set(), set()
    results = []
    with world.opening(task.manifest_entry()) as (engine, state), ExitStack() as stack:
        actors = {m: stack.enter_context(closing(new_agent(task, image))) for m in MODES}
        last_python = 0
        for i, turn in enumerate(trace["turns"], 1):
            assert engine.current_actor(state) == turn["seat_name"] == seat and turn["turn_idx"] == i
            view = engine.seat_view(state, seat)
            obs = view.extra_visible
            assert turn["round_no"] == view.round_no
            assert turn["visible_evidence_summary"] == json.dumps(obs, ensure_ascii=False)[:600]
            audit = turn["audit"]
            payload = audit["submitted_action"]["payload"]
            blocks, calls = audit.get("python", []), turn["call_records"]
            assert not turn["repair_attempted"] and not turn["used_fallback"]
            assert len(calls) in (len(blocks), len(blocks) + 1)
            if blocks:
                actors["reset"].close()
                clear_data(actors["drop_data"], imports)
                for actor in actors.values():
                    actor._submitted = None
                    actor._parse = lambda text: engine.parse_action(state, seat, text)
            for j, block in enumerate(blocks, 1):
                names, assigned, aliases, literal = syntax(block["code"])
                imports.update(aliases - {"obs"})
                writes.update(assigned - {"obs"})
                assert not imports.intersection(writes), "A data binding shadows a retained import"
                delivered = j < len(calls)
                expected = {**{k: block[k] for k in FIELDS}, "move": None if delivered else payload}
                entry = dict(**meta, turn=i, block=j, prior_python_turn=last_python,
                             unseeded_coin=int("secrets.randbelow(2)" in block["code"]),
                             delivered=int(delivered), submitted=int(not delivered),
                             original_ok=int(block["ok"]), literal=int(literal), obs_read=int("obs" in names),
                             globals_read=int("globals" in names))
                outputs = {}
                for mode, a in actors.items():
                    if a._submitted is not None:
                        raise ValueError("An earlier intervention already ended this turn")
                    slow = task.item_id == "hanabi_d24" and i == 30 and j == 3
                    out = run_block(a, block["code"], obs, i, slow=slow)
                    outputs[mode] = out
                    entry[mode + "_diff"], changed = compare(expected, out, delivered)
                    entry[mode + "_changed"] = int(changed)
                    entry[mode + "_ok"] = int(out["ok"])
                    entry[mode + "_error"] = error_type(out)
                    entry[mode + "_move_diff"] = int(out["move"] != expected["move"])
                for mode in MODES[1:]:
                    diff, changed = compare(outputs["keep"], outputs[mode], delivered)
                    entry[mode + "_vs_keep"] = diff
                    entry[mode + "_visible_or_action"] = int(changed)
                entry["line_number_only"] = int(last_python > 0 and j == 1 and
                    entry["reset_vs_keep"] == "stderr" and
                    reset_line_offset(outputs["keep"]["stderr"], outputs["reset"]["stderr"]))
                entry["missing_prior_import"] = int(
                    "NameError: name 'secrets' is not defined" in (outputs["reset"]["stderr"] or "")
                    and outputs["keep"]["ok"] and outputs["drop_data"]["ok"])
                results.append(entry)
            if blocks:
                last_python = i
            # Follow only the logged action. A changed receipt is never treated as a new model action.
            world.advance(engine, state, seat, payload)
        assert world.outcome(engine, state) == (logged["primary_score"], logged["termination_reason"])
        assert len(results) == logged["tool_calls"]
    print(task.item_id, seat, "turns", len(trace["turns"]), "blocks", len(results),
          "keep mismatch", sum(bool(r["keep_diff"]) for r in results),
          "changed", [sum(r[m + "_visible_or_action"] for r in results) for m in MODES[1:]], flush=True)
    return results


def jobs():
    tasks = plan.schedule()[:plan.PILOT]
    sealed = read(RUN / "frozen_manifest.json")
    assert sealed["extra"]["p67_export"] == plan.EXPORT and sealed["experiment_id"] == plan.EXPERIMENT
    assert sealed["tasks"][:plan.PILOT] == [t.manifest_entry() for t in tasks]
    assert all(plan.sha256_file(plan.ROOT / k) == v for k, v in sealed["hashes"].items())
    image = _docker_image_id(sealed["docker_image"])
    assert image and image == sealed["docker_image_id"]
    assert _docker_image_id("socialexec-hle:54e7959") == sealed["upstream"]["hanabi"]["hle_docker_image_id"]
    selected = {t.record_key: t for t in tasks if t.arm_alias == "CodeActMemory"}
    done = {}
    for row in read_jsonl(RUN / "episodes.jsonl"):
        key = row["record_key"]
        if key not in selected:
            continue
        task = selected[key]
        assert key not in done and all(row[k] == v for k, v in task.manifest_entry().items())
        assert row.get("error") is None and row["primary_score"] is not None
        report.verify_trace(RUN, row)
        done[key] = (task, row, image)
    assert len(done) == 15 and set(done) == set(selected)
    return sorted(done.values(), key=lambda x: ({"ct": 2, "rhs": 1, "hanabi": 0}[x[0].benchmark],
                                                x[0].item_id, x[0].evaluated_seat))


def main():
    if not __debug__:
        raise ValueError("Checks must remain enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="Write sanitized per-block comparison")
    args = parser.parse_args()
    work = jobs()
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = [entry for episode in pool.map(replay, work) for entry in episode]
    assert len(results) == sum(job[1]["tool_calls"] for job in work)
    print("Total blocks", len(results))
    for mode in MODES:
        print(mode, "different observations or commits", sum(e[mode + "_changed"] for e in results),
              "different commits", sum(e[mode + "_move_diff"] for e in results))
    if args.write:
        save_table(plan.HERE / "memory_blocks.csv", results)


if __name__ == "__main__":
    main()
