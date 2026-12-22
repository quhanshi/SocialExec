"""P64. A single synthesis call per program. No games or evaluator imports in prompts."""
import argparse
import ast
from dataclasses import asdict, dataclass
from functools import partial
from hashlib import sha256
import json
import os
from pathlib import Path
import re

from socialrsi.adapters.models.config import DEFAULT_MODEL
from socialrsi.env import DEFAULT_MAX_OUTPUT_TOKENS
from socialrsi.experiments.resources import ROOT, sha256_file
from socialrsi.experiments import social_tom_suite as suite
from socialrsi.runtime.scheduler import AdaptivePoolScheduler
from socialrsi.runtime.storage import save_snapshot

HERE = Path(__file__).resolve().parent
RUN = ROOT / "runs/socialexec_p64/synthesis"
SYSTEM = """Write a strong reusable Python 3.12 strategy for the described game. Maximize the specified score against an unknown other player. Choose your own algorithm. Return only a complete Python source file. Do not provide a discussion or a test driver.
Define decide(obs, memory) returning a single legal action as a Python dict. obs is a fresh JSON-compatible dict from your seat at the moment you must act. memory is a dict, initially empty and retained only across your decisions in this game. You may mutate it. Functions and imports are also retained within a game. Your program must handle every role, including the first and last turns, without interaction or a model. Use only Python standard library, one CPU, under 3 seconds per decision, under 256 MB. No I/O, filesystem, network, external processes, introspection, external data or printing. If using randomness use the random module already seeded by the caller. Do not seed it yourself."""
RULES = {
    "ct": """Two players negotiate chip allocations in Colored Trails. Each separately starts at (2,2) on the same zero-indexed 5x5 board. Moving one square orthogonally pays one chip of the destination color, including entry to the goal. Stop anywhere. Utility of a holding is the best reachable value of 100 times the decrease in Manhattan distance from start to your goal, plus 500 if at goal, plus 50 per remaining chip. Maximize your final utility minus your initial utility minus the number of negotiation actions by BOTH players combined. Each player's goal is private.
P0 acts first. Alternate proposals until acceptance, withdrawal or 100 actions. Only the last offer is binding. On acceptance each gets the specified holding. Withdrawal and timeout leave initial holdings unchanged. Return {"action":"propose","offer":[n0,n1,n2,n3,n4]} where the offer gives YOUR final counts, nonnegative integers bounded by the pool in each color. The other gets the complement. Or return {"action":"accept"} if can_accept, or {"action":"withdraw"}. Proposing your initial holdings means withdrawal (checked first). Matching the incoming holding means acceptance.
obs keys: player ("P0"/"P1"), board (row-major 5x5 array of color integers 0..4), color_names (in chip-vector order), own_goal ([row,column]), own_initial_chips, opponent_initial_chips, total_chip_pool (each a 5-int vector), own_initial_utility (int), incoming_offer_for_me (5-int vector or None), can_accept (bool), actions_elapsed, max_actions (ints), public_history (oldest first, entries with action_idx, player and offer_for_actor, the proposed holding for that actor).""",
    "rhs": """Repeated hide and seek is a simultaneous zero-sum game, 50 rounds. Both choose 0 or 1 simultaneously. The seeker gets +1 for equal choices and -1 for different choices. The hider gets the opposite payoff. Maximize your own total payoff. Both choices and the payoffs become visible only after the round. Return {"action":0} or {"action":1}.
obs keys: role ("seeker" or "hider"), round_no (1-based current round), completed_rounds, max_rounds, cumulative_payoff, history (oldest first, initially empty, entries with round, my_choice, opponent_choice, my_payoff, all integers).""",
    "hanabi": """Standard cooperative two-player Hanabi. Maximize the sum of the five fireworks counts. If all 3 lives are lost the score is zero. Five colors R,Y,G,W,B, ranks indexed 0..4 (printed 1..5), for each color 3,2,2,2,1 copies respectively. Up to five cards per player, oldest index 0. You see the other hand but not your own. Alternate actions. A play succeeds exactly if the card rank equals the current fireworks count of its color, increasing that count by one. Completing a color restores one information token up to the cap of eight. Misplaying discards the card and costs a life. Discarding restores one token and is forbidden at the cap. Draw at the right after play/discard if the deck is nonempty. Once the last card is drawn each player gets one final turn. A hint costs one token and marks ALL cards of one rank or one color in the partner's hand, excluding it on the other cards. No other communication. Return a dict exactly equal to one element of obs["legal_moves"].
obs keys: observer_player ("P0" or "P1"), current_player, rank_copies (list of 5 ints), life_tokens, information_tokens, deck_size, fireworks (color string to count), discard_pile, partner_hand (both lists of cards {"color":str,"rank":int}), own_card_knowledge and partner_card_knowledge (lists by slot, each with color and rank or None when unknown, plausible_colors list of strings, plausible_ranks list of ints), recent_public_moves (up to six, oldest first, each with turn, player, action_type, move, summary), legal_moves (list of dicts), legal_moves_as_int. Moves have action_type "PLAY" or "DISCARD" with card_index, or "REVEAL_COLOR" with color or "REVEAL_RANK" with rank, both hints have target_offset 1.""",
}


@dataclass(frozen=True)
class Draft:
    benchmark: str
    sample: int
    model: str = DEFAULT_MODEL
    reasoning_effort: str = "low"
    max_tokens: int = DEFAULT_MAX_OUTPUT_TOKENS

    @property
    def record_key(self):
        return f"{self.benchmark}-{self.sample:02d}"


def source_from(text):
    match = re.fullmatch(r"\s*\x60{3}(?:python|py)?\s*\n(.*?)\n\x60{3}\s*", text, re.S | re.I)
    return match[1] if match else text


def digest(source):
    return sha256(source.encode("utf-8")).hexdigest()


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--live", action="store_true", help="submit the nine registered requests")
    args = cli.parse_args()
    os.environ["SOCIALEXEC_STREAM"] = "0"
    tasks = [Draft(game, i) for i in range(1, 4) for game in RULES]
    prompts = {"system": SYSTEM, "games": RULES}
    manifest = dict(experiment_id="workspace/p64", protocol_version="synthesis_v1",
                    tasks=[dict(**asdict(t), record_key=t.record_key) for t in tasks], prompts=prompts,
                    generator_sha256=sha256_file(Path(__file__)), plan_sha256=sha256_file(HERE/"PLAN.md"))
    if tasks[0].model != "deepseek-v4.1-flash-1214" or tasks[0].max_tokens != 32768:
        raise RuntimeError("Model configuration changed since preregistration")
    target = HERE/"prompts.json"
    if not args.live:
        save_snapshot(target, manifest)
        print("Preview", len(tasks), tasks[0].model, tasks[0].max_tokens, target)
        return
    if json.loads(target.read_text(encoding="utf-8")) != manifest:
        raise RuntimeError("Preview and synthesis no longer match")
    creds, profiles = suite.load_gateway_credentials_checked(tasks)
    profile, = profiles

    def worker(task, scheduler):
        outfile = RUN/"responses"/(task.record_key+".json")
        if outfile.exists():
            ans = json.loads(outfile.read_text(encoding="utf-8"))
        else:
            with suite.ToolChat(profile) as chat:
                resp = chat(task.model, SYSTEM, [{"role":"user","content":RULES[task.benchmark]}],
                            reasoning_effort=task.reasoning_effort, max_tokens=task.max_tokens,
                            _role="evaluated", tag=task.record_key)
            ans = {k:resp[k] for k in ("text", "usage", "finish_reason")}
            save_snapshot(outfile, ans)
        raw = ans["text"]
        source = source_from(raw)
        try:
            ast.parse(source)
            syntax = "ok"
        except SyntaxError as exc:
            syntax = f"{exc.msg} at line {exc.lineno}"
        entry = dict(record_key=task.record_key, **asdict(task), sha256=digest(source), syntax=syntax,
                     raw_sha256=digest(raw), model_calls=1, finish_reason=ans["finish_reason"],
                     usage=ans["usage"], prompt_sha256=digest(SYSTEM+"\n"+RULES[task.benchmark]))
        save_snapshot(HERE/"programs"/(task.record_key+".json"),
                      dict(format="socialrsi.frozen.v1", **entry, source=source))
        print(task.record_key, syntax, ans["finish_reason"], len(source), entry["sha256"][:12], flush=True)
        return suite._with_request_cost(entry)

    res = suite.execute_batch(tasks=tasks, run_dir=RUN, frozen=manifest, prepare=lambda _:None,
        worker=worker, prices=suite.load_prices(ROOT),
        billing_provider=suite.load_billing(ROOT, creds, evaluated_credentials=tuple(profiles)),
        secrets=(profile.api_key,), initial_concurrency=9, max_concurrency=9,
        docker_concurrency=1, show_progress=False, max_tokens=360000, max_balance_drop="1.50",
        scheduler_factory=partial(AdaptivePoolScheduler,max_task_retries=0))
    print(res["state"], res.get("stop_reason"), res.get("usage"), flush=True)
    if res["state"] != "completed" or res.get("error_count"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
