"""Five repeated matched Hanabi displays. Default mode checks every legal move without a model."""
import argparse
from copy import deepcopy
from dataclasses import replace
import json
from time import monotonic

from reports.SocialExec_20261220.p38.run import one_request
from reports.SocialExec_20261220.p43.run import base
from .replay import HERE, ROOT, check, folder, p, read, window

RUN = ROOT / "runs/prefix/socialexec_history_p44_d06"
CASE = window.CASES["d06"]
ARMS = ("Table", "TableHistory")
REPEATS = 5
LIMITS = dict(max_tokens=80000, max_balance_drop="0.12")
REQUESTS = len(ARMS) * REPEATS


class Display(p.SEATS["hanabi"]):
    def __init__(self, table):
        self.table = table

    def render_turn_prompt(self, state, seat):
        system, messages = super().render_turn_prompt(state, seat)
        user = messages[0]["content"]
        user += ("\n\nPrivate comparison from an earlier calculation on this state. "
                 "The estimates are hypotheses. You may choose any legal action.\n" + self.table)
        return system, [dict(role="user", content=user)]


def plan():
    args = p.parse_args(["--dry-run", "--prior-views", "--run-dir", str(RUN), "--case", CASE, "--arms", "A",
                         "--model", base.MODEL, "--effort", base.EFFORT, "--concurrency", "1",
                         "--docker-concurrency", "1"])
    prefixes, (template,), m = p.plan(args)
    prefix = prefixes[CASE]
    previous = read(folder("d06") / "frozen_manifest.json")
    check(m["extra"]["cases"] == previous["extra"]["cases"] and m["upstream"] == previous["upstream"],
          "different native history")
    hand = read(HERE / "replay.json")["hanabi"]
    tables = dict(zip(ARMS, (hand["original"], hand["with_history"]), strict=True))
    settings = dict(max_tokens_per_call=6144, max_model_calls_per_turn=1, max_tool_calls_per_turn=0,
                    max_private_steps_per_turn=0, max_subcalls_per_turn=0)
    budget = replace(template.budget_policy, **settings)
    m["budget"].update(settings)
    inputs = {}
    for arm in ARMS:
        sys, msg = Display(tables[arm]).render_turn_prompt(prefix.visible, template.evaluated_seat)
        inputs[arm] = dict(system=sys, user=msg[0]["content"])
    a, b = [inputs[arm] for arm in ARMS]
    system, messages = p.SEATS["hanabi"]().render_turn_prompt(prefix.visible, template.evaluated_seat)
    check(a["system"] == b["system"] == system and a["user"].startswith(messages[0]["content"] + "\n\n")
          and b["user"] == a["user"] + "\nObserved replies by prior action type (contexts may differ)"
          + "\nREVEAL_RANK n=5 -> PLAY=5, misfires=0", "input parity")
    check(hand["prior_counts"] == [dict(kind="REVEAL_RANK", counts={"PLAY": 5}, n=5, misfires=0)]
          and all(k not in b["user"] + system for k in (template.other_roles, CASE, "true_hands", "deck_order",
                                                          "partner_name", "next_counts", "next_receipt")),
          "unintended disclosure")
    tasks = [replace(template, arm=arm, arm_alias=arm, repeat=i, budget_policy=budget, run_mode="p44_fixed")
             for i in range(REPEATS) for arm in (ARMS if i % 2 == 0 else ARMS[::-1])]
    check(len({t.record_key for t in tasks}) == REQUESTS and len({t.pair_key for t in tasks}) == REPEATS,
          "pair balance")
    m.update(experiment_id="workspace/p44_history", benchmark="hanabi", protocol_version="fixed_history_p44",
             run_mode="p44_fixed", arms=list(ARMS), episodes=len(tasks), paired_units=REPEATS,
             tasks=[t.manifest_entry() for t in tasks], keys=[t.record_key for t in tasks],
             method_notes=dict(Table="Fixed P43 candidate estimates", TableHistory="Plus visible prior reply counts"))
    m["extra"].update(limits=dict(**LIMITS, max_requests=REQUESTS), prompt_hashes={k: p._digest(v) for k, v in inputs.items()},
                      scope="One development state. Display diagnostic only. No program generation or repair.")
    for f in (HERE / "PLAN.md", HERE / "run.py", HERE / "replay.py", HERE / "replay.json",
              base.ROOT / "reports/SocialExec_20261220/p38/run.py", window.HERE / "d06/all_replies.csv",
              ROOT / "src/socialrsi/workspace/branches.py", ROOT / "src/socialrsi/workspace/shell_lib/w/branches.py"):
        m["hashes"][f.relative_to(ROOT).as_posix()] = window.sha(f)
    return prefix, tables, tasks, json.loads(json.dumps(m, default=str)), inputs


def sample(task, visible, table, m, model):
    begin = monotonic()
    prompt_hash = m["extra"]["prompt_hashes"][task.arm]
    def checked(name, system, messages, **options):
        check(name == base.MODEL and options["tools"] is None and options["reasoning_effort"] == base.EFFORT
              and options["max_tokens"] == 6144 and len(messages) == 1 and messages[0]["role"] == "user"
              and p._digest(dict(system=system, user=messages[0]["content"])) == prompt_hash, "request drift")
        return model(name, system, messages, **options)
    seat = task.evaluated_seat
    agent = p.build_social_tom_agent(method_id="A", benchmark="hanabi", seat_name=seat, episode_key="display",
                                     call_model=checked, model=base.MODEL, reasoning_effort=base.EFFORT,
                                     budget_policy=task.budget_policy, semaphore=None)
    with base.decision_scope(visible.decision, visible.view.round_no):
        res = agent.decide_turn(adapter=Display(table), state=deepcopy(visible), seat_name=seat,
                                turn_idx=visible.decision, tag_prefix="display")
    check(res.budget["model_calls"] == 1 and not res.budget["tool_calls"] and not res.repair_attempted,
          "not single shot")
    return dict(**task.manifest_entry(), prompt_sha256=prompt_hash,
                action=res.action.payload if res.action and not res.used_fallback else None,
                submitted=res.raw_text, error_category=res.error_category,
                finish_reason=res.call_records[0]["finish_reason"], elapsed_s=round(monotonic()-begin, 3),
                **{k: res.budget[k] for k in ("input_tokens", "output_tokens", "reasoning_tokens", "model_calls")})


def launch(plan_factory, run_dir, here):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    live = parser.parse_args().live
    if (run_dir / "frozen_manifest.json").exists():
        print("Frozen. No additional requests.")
        return
    prefix, tables, tasks, m, inputs = plan_factory()
    preview = run_dir / "preview_manifest.json"
    if not live:
        legal = prefix.visible.view.extra_visible["legal_moves"]
        for task in tasks:
            for action in [*legal, None]:
                def fake(*a, **kw):
                    return dict(text=json.dumps(action) if action else "", finish_reason="stop" if action else "length",
                                usage=dict(input_tokens=1, output_tokens=1))
                record = sample(task, prefix.visible, tables[task.arm], m, fake)
                check(record["action"] == action, "validator mismatch")
        p.save_snapshot(preview, m)
        p.save_snapshot(here / "inputs.json", inputs)
        print(len(tasks) * (len(legal)+1), "offline prompt and parser checks. No model calls.")
        return
    check(m == read(preview) and inputs == read(here / "inputs.json"), "preflight drift")
    credentials, profiles = p.load_gateway_credentials_checked(tasks)
    profile, = profiles
    billing = p.load_billing(ROOT, credentials, evaluated_credentials=tuple(profiles))
    def worker(task, scheduler):
        with one_request(), p.ToolChat(profile) as chat:
            result = sample(task, prefix.visible, tables[task.arm], m, chat)
            print(task.repeat, task.arm_alias, result["action"], flush=True)
            return result
    status = p.execute_batch(tasks=tasks, run_dir=run_dir, frozen=m, prepare=lambda _: None, worker=worker,
                             prices=p.load_prices(ROOT), billing_provider=billing, initial_concurrency=1,
                             max_concurrency=1, docker_concurrency=1, show_progress=False, secrets=(profile.api_key,),
                             **LIMITS)
    print({k: status[k] for k in ("state", "completed_now", "pending", "error_count", "stop_reason")})
    return int(status["state"] != "completed")


def main():
    return launch(plan, RUN, HERE)


if __name__ == "__main__":
    raise SystemExit(main())
