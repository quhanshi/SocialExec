"""Paired live play on three social benchmarks. Defaults to a local, API-free preview."""
import argparse
from collections import Counter
from dataclasses import asdict, replace
from datetime import datetime
from functools import partial
import json
from pathlib import Path
from random import Random
import re
import sys
from threading import Timer
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
if __name__ == "__main__":
    sys.path.insert(0, str(HERE.parents[2] / "src"))

from socialrsi.experiments import avalon as av, hiddenbench as hb, ncp_exploretom as nc
from socialrsi.adapters.benchmarks.ci.docker_runner import image_id
from socialrsi.adapters.models.tool_chat import ToolChat
from socialrsi.runtime.billing import BudgetStop
from socialrsi.runtime.storage import save_snapshot
from socialrsi.workspace.shell import ShellWorkspace
from goal_shapes import sample
from social_seat import ARMS, POLICY, REVIEW, SocialSeat

ROOT = hb.ROOT
RUNS = ROOT / "runs/workspace_bash"
PREFIX = ROOT / "runs/hiddenbench/hb_cue_prefix53_v1/transcripts"
MODEL = hb.DEFAULT_MODEL
MODULES = {"hb": hb, "av": av, "nc": nc}
SMOKE = "For this interface test only, on your first decision use Bash to run python -c 'from w import context; print(context[\"seat\"])' before answering."
FIELDS = ("input_tokens", "output_tokens", "reasoning_tokens", "model_calls", "tool_calls", "python_exec_calls")


def benchmark(task):
    return {hb.Episode: "hb", av.Episode: "av", nc.Episode: "nc"}[type(task)]


def design(smoke=False):
    rng = Random(181218)
    pairs, prefixes, blocks = {}, {}, []
    args = SimpleNamespace(split="pilot" if smoke else "holdout", full_profile=False, seeds=[0],
                           limit=1 if smoke else None, arms=["skill"], rounds=2, model=MODEL, effort="low")
    for t in hb.plan(args):
        _, state, digest = hb.opening(t)
        info = dict(opening=digest, focus=t.focus, seed=state.seed, question=t.question.id)
        if not smoke:
            p = PREFIX / (t.record_key + ".json")
            trace = json.loads(p.read_bytes())
            if (trace["seed"] != state.seed or trace["final_votes"] or
                    trace["opening"] != json.loads(json.dumps([asdict(x) for x in state.opening]))):
                raise ValueError("Changed HiddenBench prefix")
            prefixes[t.question.id] = {k: trace[k] for k in ("seed", "initial_votes", "discussion")}
            info["prefix"] = hb.sha256_file(p)
        pairs[f"hb_{t.question.id}"] = info
        blocks.append([replace(t, arm=a) for a in ("C" if smoke else "ABCDE")])

    for o in av.load_avalon_openings("smoke" if smoke else "holdout"):
        pairs[o.opening_id] = dict(opening=o.opening_sha256(), env_seed=o.env_seed)
        blocks.append([av.Episode(o, 0, a, MODEL, "low") for a in ("C" if smoke else "ABCDE")])
        if smoke:
            break

    all_nc = nc.load_ncp_tasks()
    chosen, signatures, seen = sample(all_nc, per_context=7)
    if smoke:
        chosen = [min(nc.load_ncp_tasks("smoke"), key=lambda t: t.solution_length)]
    elif len(chosen) != 34 or len(set(signatures[t.goal_id] for t in chosen) - seen) != 34:
        raise ValueError("Expected 34 distinct held-out NCP structures")
    for t in chosen:
        pairs[t.goal_id] = dict(opening=t.opening_sha256(), shape=signatures[t.goal_id], context=t.context_name)
        blocks.append([nc.Episode(t, 0, a, MODEL, "low") for a in ("C" if smoke else "ACDE")])
    rng.shuffle(blocks)
    for block in blocks:
        rng.shuffle(block)
    tasks = [t for block in blocks for t in block]
    if len({t.record_key for t in tasks}) != len(tasks) or len(tasks) != (3 if smoke else 701):
        raise ValueError("Unexpected assignment")
    return tasks, prefixes, pairs


def sources():
    src = ROOT / "src/socialrsi"
    paths = [Path(m.__file__) for m in MODULES.values()]
    paths += [HERE / name for name in ("social_run.py", "social_seat.py", "deepseek.py", "goal_shapes.py")]
    paths += [src / name for name in (
        "agents/tool_loop.py", "adapters/models/tool_chat.py", "runtime/model_text.py",
        "workspace/shell.py", "workspace/shell_backend.py", "workspace/shell_views.py",
        "workspace/sandbox.py", "adapters/benchmarks/hiddenbench.py")]
    for sub in ("avalon", "ncp_exploretom"):
        paths += list((src / "adapters/benchmarks" / sub).glob("*.py"))
    paths += [hb.DEFAULT_DATA_PATH, av.DEFAULT_OPENINGS_PATH, nc.DEFAULT_DATASET_PATH, nc.RUNTIME_LOCK,
              *hb.DEFAULT_PROMPT_DIR.glob("*.txt")]
    return {p.relative_to(ROOT).as_posix(): hb.sha256_file(p) for p in paths}


def manifest(tasks, pairs, image, smoke=False):
    return dict(experiment_id="workspace/bash_social", model=MODEL, effort="low", smoke=smoke,
                check=SMOKE if smoke else "", hb_rounds=2, budget=asdict(POLICY), arms=ARMS, cue=REVIEW,
                primary="C minus A; paired by opening, focal final vote (hb), good win (av), all goals (nc)",
                secondary="E minus D under identical review, C minus B for optional library where available",
                tasks=[dict(key=t.record_key, bench=benchmark(t), arm=t.arm) for t in tasks],
                pairs=pairs, docker=image, interface=ShellWorkspace(episode="spec", seat="seat").manifest(),
                code_and_data=sources())


def play(task, chat, semaphore, image, prefixes, smoke=False):
    bench = benchmark(task)
    holder = []
    def agent_factory(**kwargs):
        agent = SocialSeat(bench=bench, key=task.record_key, **kwargs)
        holder.append(agent)
        return agent

    def invoke(model, system, messages, **kwargs):
        if smoke and kwargs.get("tools") and holder[0].step == 1:
            system += "\n\n" + SMOKE
        return chat(model, system, messages, **kwargs)

    opts = dict(skill="", semaphore=semaphore, image=image, agent_factory=agent_factory)
    if bench == "hb":
        opts["prefix"] = prefixes.get(task.question.id)
    rec, trace = MODULES[bench].play(task, invoke, **opts)
    focal = holder[0].focus
    rows = trace["turns"]
    turns = [r for r in rows if r["seat"] == focal]
    audit = [a for t in turns for a in t["audit"]]
    if any(t["audit"] or t["workspace_hint"] for t in rows if t["seat"] != focal):
        raise ValueError("Non-focal intervention")
    if smoke and not any(a["exit_code"] == 0 and focal in a["stdout"] for a in audit):
        raise ValueError("Smoke did not return seat identity")
    if bench == "hb":
        trace["private_files"] = holder[0].snapshot_private_files()
    pair = f"hb_{task.question.id}" if bench == "hb" else task.pair_key
    usage = {k: sum(t["budget"][k] for t in rows) for k in FIELDS}
    usage.update({"focal_"+k: sum(t["budget"][k] for t in turns) for k in FIELDS})
    rec.update(usage)
    rec.update(bench=bench, pair=pair, focus=focal, focal_turns=len(turns), bash_calls=len(audit),
               bash_turns=sum(bool(t["audit"]) for t in turns), nonzero=sum(a["exit_code"] != 0 for a in audit),
               timeouts=sum(a["timed_out"] for a in audit), warnings=sum(bool(a["warning"]) for a in audit),
               imports_w=sum(bool(re.search(r"\b(?:from\s+w\s+import|import\s+w\b)", a["command"])) for a in audit),
               fallback=sum(t["step_limit_fallback"] for t in turns), saved_script=any(
                   p.endswith((".py", ".sh")) for a in audit for p in a["changed"]),
               success=int(rec["evaluated_final_correct"] if bench=="hb" else rec["pass"]))
    trace.update(bench=bench, record_key=task.record_key, focus=focal)
    return rec, trace


def execute(tasks, spec, directory, worker, stop, workers):
    if stop.tzinfo is None or stop.timestamp() <= datetime.now().timestamp():
        raise ValueError("Use a future stop time including time zone")
    default, creds = hb.resolve_role_credentials(MODEL, ROOT)
    provider = hb.load_billing(ROOT, default, evaluated_credentials=[creds])
    reading = provider.read()
    if reading.remaining <= 0:
        raise RuntimeError("No active balance")
    def run_one(task, scheduler):
        with ToolChat(creds) as chat:
            def timed(*args, **kwargs):
                if datetime.now().timestamp() >= stop.timestamp():
                    raise BudgetStop("stop_at")
                return chat(*args, **kwargs)
            rec, trace = worker(task, timed, scheduler.docker_semaphore)
            rec["trace"] = f"transcripts/{task.record_key}.json"
            save_snapshot(directory / rec["trace"], trace)
            return rec
    pause = Timer(stop.timestamp()-datetime.now().timestamp(), (directory / ".pause.request").touch)
    pause.daemon = True
    pause.start()
    try:
        result = hb.execute_batch(tasks=tasks, run_dir=directory, frozen=spec, prepare=lambda _: None,
                                  worker=run_one, prices=hb.load_prices(ROOT), billing_provider=provider,
                                  max_balance_drop=float(reading.remaining), initial_concurrency=min(16, workers),
                                  max_concurrency=workers, docker_concurrency=4, show_progress=False,
                                  secrets=(default.api_key, creds.api_key))
        print({k: result[k] for k in ("state", "stop_reason", "completed_now", "error_count", "pending")})
        print({k: result["usage"].get(k) for k in FIELDS[:3]})
        return result
    finally:
        pause.cancel()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=["preview","run","smoke"], default="preview", nargs="?")
    p.add_argument("--stop-at", type=datetime.fromisoformat)
    p.add_argument("--workers", type=int, default=24)
    opts = p.parse_args()
    smoke = opts.action == "smoke"
    tasks, prefixes, pairs = design(smoke)
    print(len(tasks), Counter(benchmark(t) for t in tasks), "shared prefixes", len(prefixes), flush=True)
    if opts.action == "preview":
        manifest(tasks, pairs, "preview")
        return
    if not opts.stop_at:
        p.error("Supply --stop-at")
    nc.verify_upstream_checkout()
    image = image_id("socialexec-ci:py312")
    spec = manifest(tasks, pairs, image, smoke)
    directory = RUNS / ("social_1214_smoke_v1" if smoke else "social_1214_v1")
    worker = partial(play, image=image, prefixes=prefixes, smoke=smoke)
    result = execute(tasks, spec, directory, worker, opts.stop_at, opts.workers)
    if result["pending"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
