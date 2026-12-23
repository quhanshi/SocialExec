"""Frozen advice rollouts. The real agent with a writable copy is probed separately."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import json
from statistics import fmean
import time
import zlib

from reports.SocialExec_20261220.p64.evaluate import advance, opening
from socialrsi.agents.social_tom.local_baselines import python_session, r18_suggestion
from socialrsi.workspace.paths import digest
from .design import HERE, RUN, read, save_snapshot, seed, sha256_file
from .schedule import tasks, prior
from .verify import execute, image_id, parse, start, workspace

# The outer container persists for a single episode. Every decision uses a fresh Python
# process with the same w library, visible inputs and auto.py as the private Bash shell.
# Generated code never runs on the host. Neither seeds nor partner labels enter the guest.
FRAME = """
import json, os, sys, zlib, subprocess
from pathlib import Path
def _step(encoded):
    data = json.loads(zlib.decompress(encoded))
    for name, text in data.items():
        Path(name).write_text(text, encoding="utf-8")
    env = dict(os.environ, PYTHONPATH="/work/lib:/work", PYTHONDONTWRITEBYTECODE="1")
    cmd = [sys.executable, "-B", "auto.py"]
    p = subprocess.run(cmd, env=env, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=5)
    if p.returncode:
        raise RuntimeError(p.stderr[-950:] or "Program failed")
    print(p.stdout.strip())
"""


class Runner:
    def __init__(self, ws, image):
        files = dict(ws.files)
        files.update({"lib/"+k:v for k,v in ws._lib.items()})
        self.session = python_session(image, None, files=files)
        self.prefix = FRAME

    def step(self, ws):
        inputs = json.dumps({k:v.decode("utf-8") for k,v in ws._inputs.items()},
                            separators=(",", ":")).encode()
        code = self.prefix + f"_step({zlib.compress(inputs)!r})"
        self.prefix = ""
        r = self.session.run_code(code, timeout_s=7)
        if r.get("sandbox_error"):
            raise RuntimeError("Infrastructure failure: " + str(r.get("stderr"))[:500])
        if not r.get("ok") or r.get("timed_out"):
            raise ValueError((r.get("stderr") or "Execution error")[-1200:])
        return r["stdout"], r["python_exec_s"]

    def close(self):
        self.session.close()


def play(t, name, image):
    template = seed(name)
    ws = workspace(t, template, image)
    details, err = [], ""
    outcome = None
    seat = ws.seat
    with opening(t) as (engine, state), closing(Runner(ws, image)) as guest:
        while not engine.is_terminal(state):
            turn = len(details)+1
            view = start(ws, engine, state, turn)
            record = dict(turn=turn, visible=view, view_sha256=digest(ws._inputs["context.json"]))
            details.append(record)
            try:
                raw, elapsed = guest.step(ws)
                action, report = parse(engine, state, seat, view, raw)
                record.update(report=report, elapsed_s=elapsed)
            except ValueError as exc:
                err = str(exc)
                record["error"] = err
                break
            if turn == 1:
                # Verify the accelerated transport against the unmodified ShellBackend
                # on every opening, with fresh memory and no prior state.
                real, failure = execute(ws, "python auto.py")
                if failure or json.loads(real) != report:
                    raise RuntimeError(f"First advice mismatch for {name}/{t['pair_key']}: {failure} {real!r} vs {report}")
                record["native_match"] = True
            advance(engine, state, action)
            if engine.name == "rhs":
                row = state.history[-1]
                record["outcome"] = dict(other=row["opp_choice"], payoff=row["eval_payoff"])
        if not err:
            outcome = engine.score(state)
    return dict(score=outcome["primary_score"] if outcome else None,
                status=outcome["termination_reason"] if outcome else "error", error=err, details=details)


def reference(t):
    """Direct R18Script on the identical condition without sending its output to any prompt."""
    with opening(t) as (engine, state):
        seat = t["evaluated_seat"]
        moves = []
        while not engine.is_terminal(state):
            proposal = r18_suggestion(engine, state, seat, len(moves)+1)
            action, _, _ = engine.parse_action(state,seat,json.dumps(proposal))
            assert action is not None and action.payload==proposal
            moves.append(proposal)
            advance(engine,state,action)
        outcome=engine.score(state)
    return dict(score=outcome["primary_score"], status=outcome["termination_reason"],
                error="", details=moves)

def compact(game, item):
    """Deterministic visible trajectory digest. Never include truth fields or reference actions."""
    steps=item["details"]
    role = item["seat"]
    case = {"seat":role, "score":item["score"], "end":item["status"], "own_decisions":len(steps)}
    if item["error"]:
        return dict(case, error=item["error"])
    if game=="rhs":
        case["observed_rounds_my_other_payoff"] = [
            [s["report"]["move"]["action"], s["outcome"]["other"], s["outcome"]["payoff"]]
            for s in steps]
        case["evidence_by_round"] = {str(s["turn"]):s["report"]["evidence"] for s in steps
                                    if s["turn"] in (1, 5, 15, 30, 50)}
    elif game=="ct":
        view=steps[0]["visible"]
        case["visible_start"]={k:view[k] for k in ("board","own_goal","own_initial_chips",
                                                   "opponent_initial_chips","own_initial_utility")}
        case["decisions"]=[dict(n=s["turn"], incoming=s["visible"]["incoming_offer_for_me"], **s["report"])
                           for s in steps if s["turn"]<=3 or s["turn"]==len(steps)]
    else:
        case["actions"]=[s["report"]["move"] for s in steps]
        case["sampled_observations"]=[
            dict(n=s["turn"], **{k:s["visible"][k] for k in
                 ("fireworks","life_tokens","information_tokens","deck_size","partner_hand")},
                 latest_public=[m["move"] for m in s["visible"]["recent_public_moves"][-2:]],
                 evidence=s["report"]["evidence"])
            for s in steps if s["turn"] in (1, 10, 20, 30, len(steps))]
    return case


def sample(t, name, image, signature):
    game=t["benchmark"]
    policy = "R18Script" if name.endswith("-r18") else seed(name).sha256
    folder=RUN/"rollouts"/t["split"]/name
    target=folder/(digest(t["pair_key"].encode())[:14]+".json")
    inputs=dict(pair=t["pair_key"], game=game, seat=t["evaluated_seat"], other=t["other_roles"],
                name=name, sha256=policy, split=t["split"], opening=t["opening_sha256"],
                item=t["item_id"], image=image, runner=signature)
    if target.exists():
        data=read(target)
        if any(data[k]!=v for k,v in inputs.items()):
            raise ValueError(f"Stale trial {target}")
        return data
    start_time=time.monotonic()
    result=reference(t) if policy=="R18Script" else play(t,name,image)
    if policy=="R18Script" and t["pair_key"] in prior():
        assert float(prior()[t["pair_key"]]["script"])==result["score"]
    data=dict(**inputs, **result, elapsed_s=round(time.monotonic()-start_time,3))
    save_snapshot(target,data)
    print(name, t["item_id"], inputs["seat"], inputs["other"], data["score"],
          len(data["details"]), data["error"][-320:], flush=True)
    return data


def signature():
    code = "".join(sha256_file(HERE/(name+".py")) for name in ("evaluate","verify","schedule"))
    return digest((code + sha256_file(HERE/"conditions.json")).encode())


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument("split",choices=("offline_dev","screen"))
    ap.add_argument("names",nargs="+",help="initial workspace names")
    ap.add_argument("--workers",type=int,default=3)
    args=ap.parse_args()
    cases=tasks()[args.split]
    image=image_id()
    run_hash=signature()
    names=args.names
    if args.split=="screen":
        sealed=read(HERE/"sealed.json")
        assert sealed["runner"]==run_hash and sealed["image"]==image
        for name in names:
            assert name in sealed["versions"]
            if not name.endswith("-r18"):
                assert seed(name).sha256 == sealed["versions"][name]["sha256"]
    else:
        assert all(n.endswith(("-initial","-initialfix","-initialfixfix")) for n in names)
    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        groups={}
        for name in names:
            game=name.split("-")[0]
            groups[name]=[pool.submit(sample,t,name,image,run_hash) for t in cases[game]]
        for name,group in groups.items():
            data=[f.result() for f in group]
            good=[r["score"] for r in data if r["score"] is not None]
            print(name,"verified",len(good),"/",len(data),fmean(good) if good else None,flush=True)
            if args.split=="offline_dev":
                report=dict(sha256=seed(name).sha256, cases=[compact(r["game"],r) for r in data])
                dest=HERE/"feedback"/(name+".json")
                if dest.is_file() and read(dest)!=report:
                    raise ValueError("Frozen feedback changed")
                save_snapshot(dest, report)
                if len(good)!=len(data):
                    save_snapshot(RUN/"errors"/(name+".json"),dict(error=next(r["error"] for r in data if r["error"])))


if __name__=="__main__":
    main()
