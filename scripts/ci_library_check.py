"""CI iteration 2. Request a single check before the first public action only."""
import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path
from random import Random
from threading import Timer

from ci_library import RUNS, Study, ci, library, plan
import ci_library
from dataclasses import replace
from socialrsi.agents.tool_loop import run_private_chat_turn

GUIDE = (
    "Before your first message, consider two plausible situations that would call for different "
    "decisions. Compare two possible messages: could a truthful teammate give the same partial reply "
    "in both situations? Look for a message that would distinguish them without presuming the answer. "
    "If relevant, use what you learn in your public message. Treat hypothetical replies only as guesses."
)
RUN = (
    "For this first message, actually perform that check with private_run_python, then print and "
    "inspect the result. Supply your own hypotheses and possible replies. Use the same label for "
    "equivalent replies. Keep any code and analysis private."
)
KIT = (
    "Use the preinstalled module: import workspace as w. Print "
    "w.distinguish(worlds, actions, observe, decide). Use short action labels. "
    "observe(world, action) returns a list of possible reply labels or None if unknown. "
    "decide(world) returns the required decision. A witness is a pair with different decisions "
    "but a shared possible reply. No witnesses only covers the cases you modeled."
)
PROMPTS = {"exec": "", "guide": GUIDE, "python": GUIDE+"\n"+RUN, "kit": GUIDE+"\n"+RUN+"\n"+KIT}
WRITE = (
    "For this first message, actually perform that check in writing using private_write to save "
    "a short private note with your comparison and its result. Supply your own hypotheses and "
    "possible replies. Use the same label for equivalent replies. Keep the note and analysis private."
)


class FirstTurn:
    def __init__(self, arm):
        self.arm = arm
        self.log = []

    def tool_definitions(self, tools):
        return tools

    def __call__(self, *, system, **kwargs):
        if not self.log and PROMPTS[self.arm]:
            system += "\n\n" + PROMPTS[self.arm]
        self.log.append({"round": kwargs["round_no"], "first": not self.log})
        return run_private_chat_turn(system=system, **kwargs)


class CheckStudy(Study):
    def configure_scope(self, arm, scope):
        scope.chat_turn_runner = FirstTurn(arm)
        if arm == "kit":
            library.install(scope.workspace)

    def freeze(self, frozen, tasks, run_dir):
        config = {a: dict(workspace_mode="chat_exec", use_skill=True, first_prompt=p, library=a=="kit")
                  for a,p in PROMPTS.items()}
        frozen.update(experiment_id="workspace/library_check", use_skill=True, arm_config=config)
        for path in [Path(__file__).resolve(), Path(ci_library.__file__), Path(library.__file__),
                     library.SOURCE, library.COVERAGE]:
            frozen["code_hashes"][path.relative_to(ci.ROOT).as_posix()] = ci.sha(path)
        protocol = frozen["protocol"]
        protocol.update(components=config, primary=("kit minus write on strict pass" if "write" in config
                                                    else "kit minus python on strict pass"),
                        secondary=["kit minus python", "guide minus exec", "disclosure", "correct"])
        frozen["protocol_sha256"] = hashlib.sha256(json.dumps(protocol, sort_keys=True).encode()).hexdigest()


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--max-balance-drop", type=float)
    p.add_argument("--repeat", action="store_true", help="All three seeds, adding the written check control")
    p.add_argument("--stop-at", help="ISO time to pause admissions, including UTC offset")
    args = p.parse_args()
    arm_map = dict(zip(ci_library.ARMS, PROMPTS, strict=True))
    tasks = [replace(t, arm=arm_map[t.arm]) for t in plan("main")]
    if args.repeat:
        PROMPTS["write"] = GUIDE+"\n"+WRITE
        openings = [t for t in plan("pilot") + tasks if t.arm == "exec"]
        rng = Random(121422)
        rng.shuffle(openings)
        tasks = [replace(t, arm=a) for t in openings for a in rng.sample(list(PROMPTS), len(PROMPTS))]
        assert len({t.record_key for t in tasks}) == 285
    study = CheckStudy()
    if args.max_balance_drop is None:
        def check(t, system, messages, opening):
            assert system.endswith(PROMPTS[t.arm])
            assert (GUIDE in system, RUN in system, KIT in system) == (
                t.arm!="exec", t.arm in ("python", "kit"), t.arm=="kit")
            assert (WRITE in system) == (t.arm == "write")
        print(ci.check_openings_offline(tasks, on_decision=check, study=study))
        raise SystemExit
    if not 0 < args.max_balance_drop <= 6 or not args.stop_at:
        p.error("Supply a positive balance threshold <= 6 USD and --stop-at")
    delay = (datetime.fromisoformat(args.stop_at) - datetime.now().astimezone()).total_seconds()
    if delay <= 0:
        p.error("Stop time has passed")
    run_id = "repeat_lib_main_1214_v1" if args.repeat else "check_lib_main_1214_v1"
    timer = Timer(delay, (RUNS / run_id / ".pause.request").touch)
    timer.daemon = True
    timer.start()
    try:
        result = ci.execute(tasks, run_id=run_id, runs_root=RUNS, study=study, fixed_openings=True,
                            max_balance_drop=args.max_balance_drop, max_tokens=60000 * len(tasks),
                            concurrency=30 if args.repeat else 22, max_concurrency=36 if args.repeat else 32,
                            docker_concurrency=4, show_progress=False)
        print(result["state"], "USD drawdown", result["balance"]["drawdown"])
    finally:
        timer.cancel()
