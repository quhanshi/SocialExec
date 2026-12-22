"""One development decision per new inference arm. No scores, retries or full games."""
from __future__ import annotations

import argparse
import asyncio
from contextlib import closing
from dataclasses import asdict, dataclass
from functools import partial
import json
import os
from pathlib import Path

from .evaluate import actor_seed, advance, cases, opening, r18_suggestion
from .generate import (HERE, ROOT, DEFAULT_MODEL, DEFAULT_MAX_OUTPUT_TOKENS, AdaptivePoolScheduler,
                       digest, save_snapshot, sha256_file, suite)
from .recover import read
from socialrsi.agents.social_tom import build_social_tom_agent
from socialrsi.agents.social_tom.baseline_specs import BASELINES

RUN = ROOT/"runs/socialexec_p64/harness"
GAMES = {"ct": ("ct_b02", "P1", 1), "rhs": ("rhs_s03", "seeker", 13),
         "hanabi": ("hanabi_d01", "P0", 1)}


@dataclass(frozen=True)
class Check:
    record_key: str
    game: str
    pair: str
    turn: int
    model: str = DEFAULT_MODEL
    reasoning_effort: str = "low"
    max_tokens: int = DEFAULT_MAX_OUTPUT_TOKENS


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--live", action="store_true")
    args = cli.parse_args()
    os.environ["SOCIALEXEC_STREAM"] = "0"
    condition = {}
    for game, (item, seat, _) in GAMES.items():
        condition[game], = (t for t,_ in cases(game) if t["item_id"] == item and t["evaluated_seat"] == seat)
    tasks = []
    for name, spec in BASELINES.items():
        if spec.calls:
            game = spec.tasks[0] if len(spec.tasks)==1 else "rhs"
            tasks.append(Check(name, game, condition[game]["pair_key"], GAMES[game][2]))
    assert len(tasks) == 7 and tasks[0].max_tokens == 32768
    image = suite._docker_image_id("socialexec-ci:py312")
    if not image:
        raise RuntimeError("Local image missing")
    source = ROOT/"src/socialrsi/agents/social_tom"
    files = [Path(__file__).resolve(), HERE/"recover.py", HERE/"evaluate.py",
             *(source/f for f in ("baseline_specs.py","inference_baselines.py","local_baselines.py","methods.py"))]
    spec = dict(experiment_id="workspace/p64-harness", protocol_version="seat_probe_v1",
                tasks=[asdict(t) for t in tasks], image=image, timeout=480, retries=0,
                inputs={p.relative_to(ROOT).as_posix():sha256_file(p) for p in files})
    target = HERE/"harness_inputs.json"
    if not args.live:
        if target.exists() and read(target) != spec:
            raise ValueError("Use a new directory for other harness versions")
        save_snapshot(target, spec)
        print("Preview", [t.record_key for t in tasks])
        return
    assert read(target) == spec
    credentials, profiles = suite.load_gateway_credentials_checked(tasks)
    profile, = profiles

    def worker(task, scheduler):
        t, key = condition[task.game], task.record_key
        seat = t["evaluated_seat"]
        calls = []

        def ask(model, system, messages, **kw):
            assert not kw["tools"] and task.reasoning_effort == kw["reasoning_effort"]
            assert model == task.model and kw["max_tokens"] == task.max_tokens
            ans = asyncio.run(request_messages(profile, task, system, messages))
            calls.append(dict(usage=ans["usage"], finish_reason=ans["finish_reason"],
                              prompt_sha256=digest(system+json.dumps(messages, ensure_ascii=False)),
                              response_sha256=digest(ans["text"])))
            return ans

        agent = build_social_tom_agent(method_id=key, benchmark=task.game, episode_key=key, seat_name=seat,
                                       call_model=ask, model=task.model, reasoning_effort=task.reasoning_effort,
                                       actor_seed=actor_seed(t), docker_image=image,
                                       semaphore=scheduler.docker_semaphore)
        with closing(agent), opening(t) as (engine, state):
            for turn in range(1, task.turn):
                choice = r18_suggestion(engine, state, seat, turn)
                move, _, _ = engine.parse_action(state, seat, json.dumps(choice))
                advance(engine, state, move)
            view = engine.seat_view(state, seat).extra_visible
            view_hash = digest(json.dumps(view, sort_keys=True))
            result = agent.decide_turn(adapter=engine, state=state, seat_name=seat,
                                       turn_idx=task.turn, tag_prefix="p64_check")
            valid = bool(result.action and not result.used_fallback)
            action = result.action.payload if result.action else None
            if valid:
                engine.execute_action(state, result.action)
            public = dict(**asdict(task), alias=result.method_alias, valid=valid, move=action,
                          fallback=result.used_fallback, repaired=result.repair_attempted, calls=len(calls),
                          python_steps=len(result.audit.get("python", [])),
                          python_ok=[r["ok"] for r in result.audit.get("python", [])],
                          note_length=result.audit.get("note_chars"),
                          sherlock_annotations=result.audit.get("complete_annotations"),
                          structured_consistency=result.audit.get("structured",{}).get("role_consistent"),
                          kr_prediction=bool(result.audit.get("other_level_1")) if key=="k_level_ct" else None,
                          view_sha256=view_hash, responses=calls)
            save_snapshot(RUN/"checks"/(key+".json"), public)
            print(key, valid, len(calls), result.error_category, flush=True)
            return suite._with_request_cost(public)

    status=suite.execute_batch(tasks=tasks, run_dir=RUN, frozen=spec, prepare=lambda _:None, worker=worker,
        prices=suite.load_prices(ROOT), secrets=(profile.api_key,),
        billing_provider=suite.load_billing(ROOT, credentials, evaluated_credentials=tuple(profiles)),
        initial_concurrency=7, max_concurrency=7, docker_concurrency=2, max_tokens=140000,
        max_balance_drop="0.60", show_progress=False,
        scheduler_factory=partial(AdaptivePoolScheduler, max_task_retries=0))
    print(status["state"], status.get("error_count"), status.get("usage"))
    if status["state"] != "completed" or status.get("error_count"):
        raise SystemExit(1)
    rows = [read(RUN/"checks"/(task.record_key+".json")) for task in tasks]
    save_snapshot(HERE/"harness_checks.json", dict(results=rows,
        accounted_usd=status["usage"].get("accounted_usd"), requests=status["usage"]["requests"]))


async def request_messages(profile, task, system, messages):
    """Keep the gateway settings and full tool-free dialogue, suppress transport retries."""
    from .recover import AsyncOpenAI, raw_chat, raise_provider_failure, sanitize_dsml_text, normalize_usage
    async with AsyncOpenAI(api_key=profile.api_key, base_url=profile.base_url,
                           timeout=480.0, max_retries=0) as client:
        result = await raw_chat(client, dict(model=task.model,
            messages=[{"role":"system","content":system}, *messages],
            reasoning_effort=task.reasoning_effort, max_tokens=task.max_tokens), max_retries=0, role="evaluated")
        raise_provider_failure(result, model=task.model)
        data = result["dumped"]
        choice = data["choices"][0]
        return dict(text=sanitize_dsml_text(choice["message"].get("content") or ""),
                    finish_reason=choice["finish_reason"], usage=normalize_usage(data.get("usage") or {}))


if __name__ == "__main__":
    main()
