"""Screen-only RHS windows. The same agent receives three consecutive native decisions."""
import argparse
from dataclasses import dataclass, asdict
import json
from pathlib import Path
from time import monotonic

from socialrsi.experiments import social_tom_prefix as p
from socialrsi.experiments.resources import ROOT, sha256_file
from socialrsi.runtime.accounting import decision_scope

CASES = ("p2:rhs_s03:seeker:WSLS:C1:8", "p2:rhs_s04:seeker:ToM2:C:8")
RUN = ROOT / "runs" / "prefix" / "socialexec_rhs_p22"
LIMITS = {"max_tokens": 250000, "max_balance_drop": "0.35"}
STEPS = 3


@dataclass(frozen=True)
class Window(p.PrefixTask):
    @property
    def pair_key(self):
        return f"rhs_window::{self.item_payload['case']}::n{STEPS}::r{self.repeat}"


def plan():
    args = p.parse_args(["--dry-run", "--prior-views", "--run-dir", str(RUN),
                         "--case", CASES[0], "--case", CASES[1], "--arms", "A", "SocialExec",
                         "--model", "deepseek-v4.1-flash-1214", "--effort", "low", "--concurrency", "2"])
    prefixes, tasks, manifest = p.plan(args)
    tasks = [Window(**{**vars(t), "run_mode": "window_diagnostic"}) for t in tasks]
    manifest.update(experiment_id="workspace/rhs_window", protocol_version="screen_rhs_window_v1",
                    benchmark="rhs", run_mode="window_diagnostic", tasks=[t.manifest_entry() for t in tasks],
                    keys=[t.record_key for t in tasks])
    manifest["extra"].update(scope="Consecutive RHS rounds with new native feedback", steps=STEPS, limits=LIMITS)
    for src in (Path(__file__).resolve(), Path(__file__).resolve().with_name("PLAN.md")):
        manifest["hashes"][src.relative_to(ROOT).as_posix()] = sha256_file(src)
    if not manifest["docker_image_id"] or len(tasks) != 4:
        raise RuntimeError("Missing pinned guest or incomplete pairs")
    return prefixes, tasks, manifest


def sample(task, prefix, model, image, semaphore, *, save):
    started = monotonic()
    seat = task.evaluated_seat
    if prefix.payload() != task.item_payload or prefix.visible.decision + STEPS - 1 > 50:
        raise ValueError("Unexpected window")
    agent = p.build_social_tom_agent(
        method_id=task.arm, benchmark="rhs", episode_key="window", seat_name=seat, model=task.model,
        call_model=model, reasoning_effort=task.effort, budget_policy=task.budget_policy,
        docker_image=image, semaphore=semaphore,
    )
    if getattr(agent, "with_trials", False):
        for view in prefix.prior_views:
            agent.workspace.begin_turn(**view)
    visible_adapter = p.SEATS["rhs"]()
    turns = []
    with p.replay(prefix.source, prefix.history) as (adapter, state):
        if adapter.seat_view(state, seat) != prefix.visible.view:
            raise ValueError("Mismatched initial observation")
        for i in range(STEPS):
            visible = p._snapshot(adapter, state, seat)
            n = visible.decision
            if n != prefix.visible.decision + i or visible.view.round_no != n:
                raise ValueError("Unexpected round")
            with decision_scope(n, n):
                result = agent.decide_turn(adapter=visible_adapter, state=visible, seat_name=seat,
                                           turn_idx=n, tag_prefix="window")
            outcome = None if result.action is None else p.branch(adapter, state, result.action)
            if not i and outcome and outcome["opponent_choice"] != prefix.original["opponent_choice"]:
                raise ValueError("Simultaneous opponent diverged on paired opening")
            turns.append(dict(turn_idx=n, round_no=n, visible_sha256=p._digest(asdict(visible.view)),
                              budget=result.budget, call_records=result.call_records, audit=result.audit,
                              repair_attempted=result.repair_attempted, error_category=result.error_category,
                              outcome=outcome))
            if outcome is None:
                break
    failed = turns[-1]["outcome"] is None
    score = None if failed else sum(t["outcome"]["payoff"] for t in turns)
    trace = "transcripts/" + p._digest(task.record_key)[:20] + ".json"
    if save:
        p.save_snapshot(RUN / trace, {**task.manifest_entry(), "turns": turns})
    return {**task.manifest_entry(), "trace": trace, "elapsed_s": round(monotonic() - started, 3),
            "window_payoff": score, "parse_failed": failed, "decisions": len(turns),
            **p.workspace_episode_metrics(turns),
            **{k: sum(t["budget"][k] for t in turns) for k in
               ("input_tokens", "output_tokens", "reasoning_tokens", "model_calls", "tool_calls")}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    prefixes, tasks, manifest = plan()
    image = manifest["docker_image_id"]
    preview = RUN / "preview_manifest.json"
    if not args.live:
        def fake(*args, **kwargs):
            return dict(text='{"action":0}', usage={"input_tokens": 1, "output_tokens": 1})
        rows = [sample(t, prefixes[t.item_payload["case"]], fake, image, None, save=False) for t in tasks]
        for pair in {r["pair_key"] for r in rows}:
            scores = [r["window_payoff"] for r in rows if r["pair_key"] == pair]
            if len(scores) != 2 or scores[0] is None or scores[0] != scores[1]:
                raise ValueError("Dry run parity check failed")
        p.save_snapshot(preview, manifest)
        print("Native replay verified. 4 windows, 12 decisions, 0 API calls.")
        return
    if json.loads(preview.read_bytes()) != json.loads(json.dumps(manifest, default=str)):
        raise ValueError("Plan changed after preview")
    credentials, profiles = p.load_gateway_credentials_checked(tasks)
    billing = p.load_billing(ROOT, credentials, evaluated_credentials=tuple(profiles))
    profile, = profiles

    def worker(task, scheduler):
        with p.ToolChat(profile) as model:
            return sample(task, prefixes[task.item_payload["case"]], model, image, scheduler.docker_semaphore, save=True)

    result = p.execute_batch(tasks=tasks, run_dir=RUN, frozen=manifest, prepare=lambda _: None, worker=worker,
                             prices=p.load_prices(ROOT), billing_provider=billing, initial_concurrency=2,
                             max_concurrency=2, docker_concurrency=1, show_progress=False,
                             secrets=(profile.api_key,), **LIMITS)
    print({k: result[k] for k in ("state", "completed_now", "pending", "error_count", "stop_reason")})
    return int(result["state"] != "completed")


if __name__ == "__main__":
    raise SystemExit(main())
