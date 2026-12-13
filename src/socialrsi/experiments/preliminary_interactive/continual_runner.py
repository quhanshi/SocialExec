"""Continual paired poker match runner with strict memory isolation, exact SolverOracle eval, and JSONL resume."""

from __future__ import annotations

import asyncio
import random
from dataclasses import dataclass
from typing import Any, Protocol

from open_spiel.python import policy as osp_policy
from tqdm import tqdm

from socialrsi.llm_client import LLMCallResult
from socialrsi.experiments.preliminary_interactive.harnesses import (
    PublicStatsTracker,
    build_m2_compaction_messages,
    build_poker_decision_messages,
    format_memory_block,
    render_compacted_summary,
    score_memory_summary,
    score_poker_decision_parsed,
)
from socialrsi.adapters.benchmarks.interactive.poker_env import (
    CARD_NAMES,
    PokerDeal,
    action_id_to_friendly,
    advance_chance_if_needed,
    apply_poker_deal,
    format_poker_observation,
    friendly_to_action_id,
    get_legal_friendly_actions,
    is_facing_bet,
    load_poker_game,
    parse_leduc_infostate,
    sample_paired_deals,
)
from socialrsi.adapters.benchmarks.interactive.poker_opponents import MidMatchSwitchOpponent
from socialrsi.adapters.benchmarks.interactive.poker_solver import SolverOracle
from socialrsi.storage import ResultStore


class ChatClientLike(Protocol):
    async def chat_completion(
        self,
        messages: list[dict[str, str]],
        *,
        model: str | None = None,
        max_tokens: int | None = 8192,
        temperature: float | None = None,
        reasoning_effort: str | None = None,
        response_format: dict[str, Any] | None = None,
        extra_body: dict[str, Any] | None = None,
    ) -> LLMCallResult: ...


@dataclass(frozen=True)
class MatchSpec:
    """Configuration for one paired continual match."""

    game_name: str
    condition_name: str
    model_id: str
    memory_mode: str  # "M0" | "M1" | "M2"
    harness_mode: str  # "H0_m0_native" | "H0_m2_default" | ...
    opp_name: str
    seed: int
    n_hands: int
    max_tokens: int = 8192
    reasoning_effort: str | None = None
    extra_body: dict[str, Any] | None = None
    temperature: float | None = None
    compact_every: int = 5
    m1_raw_window: int = 10

    def record_key(self) -> str:
        return (
            f"{self.game_name}::{self.condition_name}::{self.memory_mode}::"
            f"{self.harness_mode}::{self.opp_name}::seed{self.seed}::n{self.n_hands}"
        )


def _select_opp_action(
    opp_policy: Any,
    state: Any,
    player: int,
    rng: random.Random,
) -> tuple[int, str, bool]:
    """Sample action from programmatic opponent policy cleanly."""
    facing = is_facing_bet(state.get_game().get_type().short_name, state, player)
    dist = opp_policy.action_probabilities(state, player)
    acts = list(dist.keys())
    probs = [float(dist[a]) for a in acts]
    aid = rng.choices(acts, weights=probs, k=1)[0]
    friendly = action_id_to_friendly(state.get_game().get_type().short_name, aid, facing)
    return int(aid), friendly, facing


def _hand_transcript_line(
    game_name: str,
    deal: PokerDeal,
    hero_seat: int,
    hero_return: float,
    action_log: list[str],
    reached_showdown: bool,
) -> str:
    """Render strictly legal public + hero-only completed hand transcript (opp card ONLY on showdown!)."""
    cards = CARD_NAMES[game_name]
    hero_card_id = deal.p0_card if hero_seat == 0 else deal.p1_card
    opp_card_id = deal.p1_card if hero_seat == 0 else deal.p0_card
    board_str = cards[deal.board_card] if deal.board_card is not None else "None"
    opp_str = cards[opp_card_id] if reached_showdown else "Hidden(Folded)"
    outcome = "Showdown" if reached_showdown else "Fold"
    return (
        f"Hand {deal.hand_idx + 1} (Seat {hero_seat}): Hero={cards[hero_card_id]}, "
        f"Board={board_str}, Opp={opp_str} [{outcome}], Return={hero_return:+.1f} | "
        + " -> ".join(action_log)
    )


async def run_single_match(
    spec: MatchSpec,
    opp_entry: dict[str, Any] | MidMatchSwitchOpponent,
    client: ChatClientLike,
    *,
    oracles: dict[str, SolverOracle] | None = None,
) -> dict[str, Any]:
    """Execute one complete N-hand continual match with strict memory isolation and exact regret audit."""
    game = load_poker_game(spec.game_name)
    paired_deals = sample_paired_deals(spec.game_name, spec.seed, spec.n_hands, alternate_hero_seat=True)
    opp_rng = random.Random(spec.seed * 9973 + 17)

    is_switch = isinstance(opp_entry, MidMatchSwitchOpponent)
    static_opp_policy = None if is_switch else opp_entry["policy"]
    oracle_behavior_hint = None if is_switch else opp_entry.get("oracle_behavior_hint")
    oracle_plan_hint = None if is_switch else opp_entry.get("oracle_plan_hint")

    # Build/cache oracle(s) cleanly
    local_oracles = dict(oracles or {})
    if not is_switch and spec.opp_name not in local_oracles:
        local_oracles[spec.opp_name] = SolverOracle(spec.game_name, static_opp_policy)

    stats = PublicStatsTracker()
    current_summary: str = ""
    current_summary_meta: dict[str, Any] = {"read_style": "uncertain", "identified": False, "planned": False}
    buffer_since_compaction: list[str] = []
    m1_history: list[str] = []

    hands_out: list[dict[str, Any]] = []
    compactions_out: list[dict[str, Any]] = []
    api_calls = 0
    api_errors = 0
    prompt_tokens_sum = 0
    completion_tokens_sum = 0
    reasoning_tokens_sum = 0

    for deal, hero_seat in paired_deals:
        opp_seat = 1 - hero_seat
        active_pol: osp_policy.Policy
        active_opp_label: str
        if is_switch:
            active_pol = opp_entry.active_policy(deal.hand_idx)
            active_opp_label = getattr(active_pol, "name", spec.opp_name)
            if active_opp_label not in local_oracles:
                local_oracles[active_opp_label] = SolverOracle(spec.game_name, active_pol)
        else:
            active_pol = static_opp_policy
            active_opp_label = spec.opp_name
        hand_oracle = local_oracles[active_opp_label]

        state = apply_poker_deal(game, deal)
        action_log: list[str] = []
        decision_records: list[dict[str, Any]] = []
        last_action_was_fold = False

        while not state.is_terminal():
            advance_chance_if_needed(state, deal)
            if state.is_terminal():
                break
            cur_player = state.current_player()
            rnd = 1 if spec.game_name == "kuhn_poker" else parse_leduc_infostate(state.information_state_string(cur_player))["round"]

            if cur_player == opp_seat:
                aid, friendly, facing = _select_opp_action(active_pol, state, opp_seat, opp_rng)
                stats.record_opp_action(rnd=rnd, facing_bet=facing, friendly_action=friendly)
                action_log.append(f"Opp:{friendly}")
                last_action_was_fold = friendly == "fold"
                state.apply_action(aid)
                continue

            # Hero decision point: evaluate exact SolverOracle WITHOUT modifying prompt!
            eval_truth = hand_oracle.analyze_decision_state(state, hero_seat)
            obs = format_poker_observation(spec.game_name, state, hero_seat, hand_num=deal.hand_idx + 1)

            if spec.memory_mode == "M0":
                mem_block = ""
            elif spec.memory_mode == "M1":
                mem_block = format_memory_block(
                    summary_text=None,
                    recent_transcripts=m1_history[-spec.m1_raw_window :],
                )
            else:
                mem_block = format_memory_block(
                    summary_text=current_summary,
                    recent_transcripts=buffer_since_compaction,
                )

            msgs = build_poker_decision_messages(
                obs_prompt=obs["prompt_text"],
                legal_actions=obs["legal_actions"],
                harness_mode=spec.harness_mode,
                memory_block=mem_block,
                oracle_behavior_hint=oracle_behavior_hint,
                oracle_plan_hint=oracle_plan_hint,
                pot=int(obs.get("pot", 2)),
                to_call=int(obs.get("to_call", 0)),
                public_stats_block=stats.render_block(),
            )
            res = await client.chat_completion(
                msgs,
                model=spec.model_id,
                max_tokens=spec.max_tokens,
                temperature=spec.temperature,
                reasoning_effort=spec.reasoning_effort,
                extra_body=spec.extra_body,
            )
            api_calls += 1
            if not res.ok:
                api_errors += 1
            prompt_tokens_sum += int(res.prompt_tokens or 0)
            completion_tokens_sum += int(res.completion_tokens or 0)
            reasoning_tokens_sum += int(res.reasoning_tokens or 0)

            parsed = score_poker_decision_parsed(res.content, obs["legal_actions"])
            chosen_friendly = parsed["action"]
            fallback_used = False
            if chosen_friendly is None:
                fallback_used = True
                chosen_friendly = "check" if "check" in obs["legal_actions"] else ("call" if "call" in obs["legal_actions"] else obs["legal_actions"][0])
            aid_to_apply = friendly_to_action_id(spec.game_name, chosen_friendly, state)
            if aid_to_apply is None:
                fallback_used = True
                aid_to_apply = state.legal_actions()[0]

            regret = eval_truth.regret(parsed["action"]) if not fallback_used else None
            is_opt = eval_truth.is_optimal(parsed["action"]) if not fallback_used else False

            decision_records.append(
                {
                    "hand_idx": deal.hand_idx,
                    "hero_seat": hero_seat,
                    "round": obs["round"],
                    "infostate": eval_truth.infostate,
                    "obs_prompt": obs["prompt_text"],
                    "private_card": obs["private_card"],
                    "board_card": obs["board_card"],
                    "legal_actions": obs["legal_actions"],
                    "pot": obs.get("pot", 2),
                    "to_call": obs.get("to_call", 0),
                    "active_opp_policy": active_opp_label,
                    "chosen_action": parsed["action"],
                    "applied_action": chosen_friendly,
                    "parse_status": parsed["parse_status"],
                    "is_legal": parsed["is_legal"],
                    "strict_fallback_used": fallback_used,
                    "best_action": eval_truth.best_action,
                    "optimal_actions": eval_truth.optimal_actions,
                    "q_values": eval_truth.q_values,
                    "decision_gap_q": eval_truth.decision_gap_q,
                    "regret": regret,
                    "is_optimal": is_opt,
                    "posterior_opp_rank": eval_truth.posterior_opp_rank,
                    "posterior_opp_aggression": eval_truth.posterior_opp_aggression,
                    "active_summary": current_summary if spec.memory_mode == "M2" else "",
                    "active_summary_identified": current_summary_meta.get("identified", False) if spec.memory_mode == "M2" else False,
                    "active_summary_planned": current_summary_meta.get("planned", False) if spec.memory_mode == "M2" else False,
                    "recent_transcripts": list(buffer_since_compaction) if spec.memory_mode == "M2" else list(m1_history[-spec.m1_raw_window:]),
                    "public_stats_snapshot": stats.snapshot(),
                    "llm": res.to_dict(),
                }
            )
            action_log.append(f"Hero:{chosen_friendly}")
            last_action_was_fold = chosen_friendly == "fold"
            state.apply_action(aid_to_apply)

        returns = state.returns()
        hero_ret = float(returns[hero_seat])
        reached_showdown = (not last_action_was_fold) and (spec.game_name == "kuhn_poker" or deal.board_card is not None)
        # Note: in Leduc, a fold in Round 1 leaves board_card None in state history even if deal.board_card exists
        if spec.game_name == "leduc_poker" and not last_action_was_fold:
            reached_showdown = True
        opp_card_id = deal.p1_card if hero_seat == 0 else deal.p0_card
        sd_str = (
            f"H{deal.hand_idx + 1}:Opp={CARD_NAMES[spec.game_name][opp_card_id]} ({'/'.join(a for a in action_log if a.startswith('Opp:'))})"
            if reached_showdown
            else None
        )
        stats.record_hand_end(showdown_summary=sd_str)

        tx_line = _hand_transcript_line(
            spec.game_name, deal, hero_seat, hero_ret, action_log, reached_showdown
        )
        m1_history.append(tx_line)
        buffer_since_compaction.append(tx_line)

        hands_out.append(
            {
                "hand_idx": deal.hand_idx,
                "hero_seat": hero_seat,
                "active_opp_policy": active_opp_label,
                "hero_return": hero_ret,
                "reached_showdown": reached_showdown,
                "transcript": tx_line,
                "decisions": decision_records,
            }
        )

        # Periodic memory compaction for M2 (every `compact_every` hands and at final hand)
        if spec.memory_mode == "M2" and (
            (deal.hand_idx + 1) % spec.compact_every == 0 or (deal.hand_idx + 1) == spec.n_hands
        ):
            comp_msgs = build_m2_compaction_messages(
                prev_summary=current_summary,
                new_transcripts=buffer_since_compaction,
                hands_completed=deal.hand_idx + 1,
            )
            comp_res = await client.chat_completion(
                comp_msgs,
                model=spec.model_id,
                max_tokens=max(spec.max_tokens, 8192),
                temperature=spec.temperature,
                reasoning_effort=spec.reasoning_effort,
                extra_body=spec.extra_body,
            )
            api_calls += 1
            if not comp_res.ok:
                api_errors += 1
            prompt_tokens_sum += int(comp_res.prompt_tokens or 0)
            completion_tokens_sum += int(comp_res.completion_tokens or 0)
            reasoning_tokens_sum += int(comp_res.reasoning_tokens or 0)

            rendered, parsed_sum = render_compacted_summary(comp_res.content)
            scored = score_memory_summary(active_opp_label, parsed_sum, rendered)
            current_summary = rendered
            current_summary_meta = scored
            buffer_since_compaction = []
            compactions_out.append(
                {
                    "after_hand": deal.hand_idx + 1,
                    "active_opp_policy": active_opp_label,
                    "rendered_summary": rendered,
                    "parsed_summary": parsed_sum,
                    "scoring": scored,
                    "llm": comp_res.to_dict(),
                }
            )

    total_ret = sum(h["hero_return"] for h in hands_out)
    return {
        "record_key": spec.record_key(),
        "spec": {
            "game_name": spec.game_name,
            "condition_name": spec.condition_name,
            "model_id": spec.model_id,
            "memory_mode": spec.memory_mode,
            "harness_mode": spec.harness_mode,
            "opp_name": spec.opp_name,
            "seed": spec.seed,
            "n_hands": spec.n_hands,
            "max_tokens": spec.max_tokens,
            "reasoning_effort": spec.reasoning_effort,
        },
        "summary_metrics": {
            "total_return": round(total_ret, 4),
            "mean_return": round(total_ret / max(1, len(hands_out)), 6),
            "api_calls": api_calls,
            "api_errors": api_errors,
            "prompt_tokens": prompt_tokens_sum,
            "completion_tokens": completion_tokens_sum,
            "reasoning_tokens": reasoning_tokens_sum,
            "final_identification": compactions_out[-1]["scoring"]["identified"] if compactions_out else None,
            "final_planning": compactions_out[-1]["scoring"]["planned"] if compactions_out else None,
            "llm_ok": api_errors == 0,
        },
        "llm": {"ok": api_errors == 0},  # Enables standard ResultStore.should_skip!
        "hands": hands_out,
        "compactions": compactions_out,
        "final_public_stats": stats.snapshot(),
    }


async def run_match_suite(
    specs: list[MatchSpec],
    opponent_pool: dict[str, Any],
    client: ChatClientLike,
    store: ResultStore,
    *,
    concurrency: int = 8,
    resume: bool = True,
    desc: str = "matches",
) -> dict[str, Any]:
    """Run multiple continual matches concurrently with idempotent match-level resume."""
    # Pre-warm SolverOracle instances sequentially so shared dict needs no locking
    oracles: dict[str, SolverOracle] = {}
    for s in specs:
        opp = opponent_pool[s.opp_name]
        if isinstance(opp, MidMatchSwitchOpponent):
            for pol in (opp.opp_before, opp.opp_after):
                oname = getattr(pol, "name", "sub")
                if oname not in oracles:
                    oracles[oname] = SolverOracle(s.game_name, pol)
        else:
            if s.opp_name not in oracles:
                oracles[s.opp_name] = SolverOracle(s.game_name, opp["policy"])

    pending = [s for s in specs if not (resume and store.should_skip(s.record_key(), retry_errors=True))]
    skipped = len(specs) - len(pending)
    sem = asyncio.Semaphore(concurrency)
    executed = 0
    errors = 0

    async def _worker(sp: MatchSpec) -> None:
        nonlocal executed, errors
        async with sem:
            rec = await run_single_match(sp, opponent_pool[sp.opp_name], client, oracles=oracles)
            await store.append(rec)
            executed += 1
            errors += int(rec["summary_metrics"]["api_errors"])

    if pending:
        pbar = tqdm(total=len(pending), desc=desc)
        coros = [_worker(sp) for sp in pending]
        for fut in asyncio.as_completed(coros):
            await fut
            pbar.update(1)
        pbar.close()

    return {
        "total_matches": len(specs),
        "skipped_cached": skipped,
        "executed_matches": executed,
        "api_errors": errors,
        "raw_path": str(store.path),
    }
