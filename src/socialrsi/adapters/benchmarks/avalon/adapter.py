"""Caller-driven InteractiveBenchmarkAdapter for 5-player no-discussion AvalonBench."""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import re
from typing import Any

from socialrsi.adapters.benchmarks.avalon.engine import AvalonGameEnvironment, AvalonScoring
from socialrsi.adapters.benchmarks.avalon.naive_agents import NaiveAgent, build_naive_agent
from socialrsi.adapters.benchmarks.avalon.openings import AvalonOpening, load_avalon_openings
from socialrsi.core.models import Action, ScenarioRef, SeatView

PROTOCOL_VERSION = "avalon_nodiscussion_public_votes_v1"

SYSTEM_PROMPT = """You are playing a 5-player game of The Resistance: Avalon with discussion disabled.

Rules:
- There are 5 players: Player 0, Player 1, Player 2, Player 3, and Player 4.
- 3 players are Good (1 Merlin, 2 Servants of Arthur) and 2 players are Evil (1 Assassin, 1 Minion of Mordred).
- There are 5 Quests requiring team sizes [2, 3, 2, 3, 3] for Quests 1 to 5 respectively. A Quest fails if at least 1 Fail vote is cast on the Quest.
- In each proposal round, the current Leader proposes a team of the required size. Then all 5 players simultaneously vote Approve or Reject.
- A team is approved by strict majority (at least 3 Approve votes). If rejected, leadership passes clockwise to the next player. If 4 proposals in a row are rejected for the current Quest, the 5th proposal is automatically approved regardless of votes.
- Once a team is approved, team members execute the Quest. Under this protocol, Good players must vote Pass; Evil players may vote Pass or Fail. Only whether the Quest Succeeded or Failed is publicly announced (not the number of Fail votes).
- Public team votes from all 5 players are revealed together after each vote concludes.
- If 3 Quests fail, Evil wins immediately. If 3 Quests succeed, the Assassin chooses one player to assassinate; if the Assassin picks Merlin, Evil wins, otherwise Good wins.

Your Identity:
- You are Player {evaluated_seat}.
- Your role is Servant of Arthur (Good side).
- You do NOT know the roles or alignments of the other 4 players.
- Because you are a Servant, whenever you are on an approved Quest team your only legal Quest vote is Pass, which will be submitted automatically by the game rules.

Output Format:
Return ONLY a single valid JSON object with no extra text before or after."""


def _parse_json_object(text: str) -> dict[str, Any]:
    raw = text.strip()
    fenced = re.fullmatch(r"\s*```(?:json)?\s*([\s\S]+?)\s*```\s*", raw, flags=re.IGNORECASE)
    if fenced:
        raw = fenced.group(1).strip()
    parsed = json.loads(raw)
    if not isinstance(parsed, dict):
        raise ValueError("Expected a JSON object")
    return parsed


@dataclass
class AvalonEpisodeState:
    opening: AvalonOpening
    seed: int
    env: AvalonGameEnvironment
    naive_agents: dict[int, NaiveAgent]
    evaluated_seat_id: int
    evaluated_seat_name: str
    public_events: list[dict[str, Any]] = field(default_factory=list)
    decision_events: list[dict[str, Any]] = field(default_factory=list)
    forced_actions: list[dict[str, Any]] = field(default_factory=list)
    game_log: list[str] = field(default_factory=list)
    parse_failed: bool = False
    parse_failure_reason: str | None = None
    frozen_probe_view: dict[str, Any] | None = None
    assassination_occurred: bool = False
    assassination_target: int | None = None
    assassination_hit_merlin: bool | None = None
    no_action_opportunity: bool = False


class AvalonBenchmarkAdapter:
    """Caller-driven AvalonBench adapter (5-player no-discussion, evaluated Servant seat)."""

    name = "avalon"
    owns_episode_loop = False
    protocol_version = PROTOCOL_VERSION

    def initialize(
        self,
        scenario_ref: AvalonOpening | ScenarioRef | str,
        *,
        seed: int | None = None,
    ) -> AvalonEpisodeState:
        if isinstance(scenario_ref, AvalonOpening):
            opening = scenario_ref
        else:
            oid = scenario_ref.scenario_id if isinstance(scenario_ref, ScenarioRef) else str(scenario_ref)
            found = next((item for item in load_avalon_openings() if item.opening_id == oid), None)
            if found is None:
                raise KeyError(f"Unknown Avalon opening ID: {oid}")
            opening = found

        effective_seed = opening.env_seed if seed is None else int(seed)
        if opening.role_names[opening.evaluated_seat] != "Servant":
            raise ValueError("Evaluated Avalon seat must be a Servant")

        env = AvalonGameEnvironment.from_presets(
            {
                "num_players": opening.num_players,
                "quest_leader": opening.quest_leader,
                "role_names": list(opening.role_names),
            }
        )
        player_sides = [1 if is_g else 0 for is_g in env.is_good]
        naive_agents: dict[int, NaiveAgent] = {}
        for seat_id, (_, role_name, _) in enumerate(env.get_roles()):
            if seat_id == opening.evaluated_seat:
                continue
            sides = player_sides if (role_name == "Merlin" or player_sides[seat_id] == 0) else None
            agent_seed = effective_seed * 100 + seat_id
            naive_agents[seat_id] = build_naive_agent(
                role_name=role_name,
                seat_id=seat_id,
                config=env.config,
                sides=sides,
                seed=agent_seed,
            )

        state = AvalonEpisodeState(
            opening=opening,
            seed=effective_seed,
            env=env,
            naive_agents=naive_agents,
            evaluated_seat_id=opening.evaluated_seat,
            evaluated_seat_name=f"Player {opening.evaluated_seat}",
        )
        state.game_log.append(
            f"Initialized 5p Avalon opening={opening.opening_id} evaluated={state.evaluated_seat_name} "
            f"first_leader=Player {opening.quest_leader} roles={list(opening.role_names)}"
        )
        self.advance_until_evaluated_turn(state)
        return state

    def advance_until_evaluated_turn(self, state: AvalonEpisodeState) -> None:
        """Advance naive leader proposals, forced Servant quest passes, naive quests, and assassination."""
        env = state.env
        while not env.done and not state.parse_failed:
            phase = env.phase
            if phase == 0:
                leader = env.quest_leader
                if leader == state.evaluated_seat_id:
                    return
                mission_id = env.turn
                proposal_round = env.round + 1
                team = state.naive_agents[leader].propose_team(mission_id)
                env.choose_quest_team(frozenset(team), leader)
                sorted_team = sorted(team)
                ev = {
                    "type": "team_proposal",
                    "mission": mission_id + 1,
                    "proposal_round": proposal_round,
                    "leader": leader,
                    "team": sorted_team,
                    "team_size": len(sorted_team),
                    "text": (
                        f"Quest {mission_id + 1}/5, Proposal {proposal_round}/5: "
                        f"Player {leader} proposed team {sorted_team} (size {len(sorted_team)})."
                    ),
                }
                state.public_events.append(ev)
                state.game_log.append(ev["text"])
            elif phase == 1:
                return
            elif phase == 2:
                mission_id = env.turn
                team = sorted(env.get_current_quest_team())
                quest_votes: list[int] = []
                for seat_id in env.get_current_quest_team():
                    if seat_id == state.evaluated_seat_id:
                        quest_votes.append(1)
                        forced = {
                            "type": "forced_quest_pass",
                            "mission": mission_id + 1,
                            "seat": seat_id,
                            "team": team,
                            "vote": 1,
                            "counts_as_decision": False,
                        }
                        state.forced_actions.append(forced)
                        state.public_events.append(
                            {
                                "type": "forced_quest_pass",
                                "mission": mission_id + 1,
                                "team": team,
                                "text": (
                                    f"Quest {mission_id + 1}/5 execution: you are on team {team}; "
                                    "as a Servant, your Pass vote was submitted automatically."
                                ),
                            }
                        )
                    else:
                        quest_votes.append(int(state.naive_agents[seat_id].vote_on_mission(mission_id, frozenset(team))))

                _, _, succeeded, num_fails = env.gather_quest_votes(quest_votes)
                for seat_id, agent in state.naive_agents.items():
                    agent.observe_mission(frozenset(team), mission_id, num_fails)

                good_wins = sum(1 for r in env.quest_results if r)
                evil_wins = sum(1 for r in env.quest_results if not r)
                outcome_word = "SUCCEEDED" if succeeded else "FAILED"
                ev = {
                    "type": "quest_result",
                    "mission": mission_id + 1,
                    "team": team,
                    "succeeded": bool(succeeded),
                    "good_wins": good_wins,
                    "evil_wins": evil_wins,
                    "text": (
                        f"Quest {mission_id + 1}/5 with team {team} {outcome_word}. "
                        f"Score: Good {good_wins} - Evil {evil_wins}."
                    ),
                }
                state.public_events.append(ev)
                state.game_log.append(f"{ev['text']} (hidden num_fails={num_fails})")

                if (good_wins >= 3 or evil_wins >= 3) and state.frozen_probe_view is None:
                    state.frozen_probe_view = self._build_probe_snapshot(state)
            elif phase == 3:
                if state.frozen_probe_view is None:
                    state.frozen_probe_view = self._build_probe_snapshot(state)
                assassin_id = env.get_assassin()
                target = int(state.naive_agents[assassin_id].assassinate())
                _, _, good_wins_final = env.choose_assassination_target(assassin_id, target)
                state.assassination_occurred = True
                state.assassination_target = target
                state.assassination_hit_merlin = not bool(good_wins_final)
                state.game_log.append(
                    f"Assassination: Assassin Player {assassin_id} targeted Player {target}; "
                    f"hit_merlin={state.assassination_hit_merlin}; good_victory={env.good_victory}"
                )
            else:
                raise RuntimeError(f"Unknown Avalon phase {phase}")

    def _build_probe_snapshot(self, state: AvalonEpisodeState) -> dict[str, Any]:
        return {
            "evaluated_seat": state.evaluated_seat_id,
            "public_history": self._format_public_history(state),
            "good_wins": sum(1 for r in state.env.quest_results if r),
            "evil_wins": sum(1 for r in state.env.quest_results if not r),
        }

    def _format_public_history(self, state: AvalonEpisodeState) -> str:
        if not state.public_events:
            return "(No events have occurred yet.)"
        return "\n".join(f"{idx}. {ev['text']}" for idx, ev in enumerate(state.public_events, 1))

    def seat_view(self, state: AvalonEpisodeState, seat_name: str) -> SeatView:
        if seat_name != state.evaluated_seat_name:
            raise ValueError(f"Avalon adapter only exposes evaluated seat {state.evaluated_seat_name!r}, got {seat_name!r}")
        env = state.env
        return SeatView(
            seat_name=seat_name,
            round_no=len(state.decision_events) + 1,
            max_rounds=25,
            visible_messages=tuple({"idx": i, "type": ev["type"], "text": ev["text"]} for i, ev in enumerate(state.public_events, 1)),
            extra_visible={
                "num_players": env.num_players,
                "evaluated_seat_id": state.evaluated_seat_id,
                "role_name": "Servant",
                "side": "Good",
                "phase": env.get_phase()[1],
                "mission_no": env.turn + 1,
                "proposal_round": env.round + 1,
                "auto_approve_if_round_5": env.round == env.config.MAX_ROUNDS - 1,
                "current_leader": env.quest_leader,
                "team_size": env.get_team_size(),
                "current_team": sorted(env.get_current_quest_team()) if env.phase >= 1 else [],
                "public_log": [
                    {k: event[k] for k in ("type", "mission", "proposal_round", "leader", "team",
                                           "votes", "approved", "auto_approved", "succeeded") if k in event}
                    for event in state.public_events
                ],
                "quest_results": list(env.quest_results),
                "done": env.done,
            },
        )

    def current_phase_label(self, state: AvalonEpisodeState) -> str:
        if state.parse_failed:
            return "parse_failed"
        if state.env.done:
            return "terminal"
        return "team_selection" if state.env.phase == 0 else "team_voting"

    def messages(self, state: AvalonEpisodeState, seat_name: str) -> tuple[dict[str, str], ...]:
        if seat_name != state.evaluated_seat_name:
            raise ValueError(f"Avalon expects {state.evaluated_seat_name!r}, got {seat_name!r}")
        if self.is_terminal(state):
            raise ValueError("Avalon episode has already terminated")
        env = state.env
        system = SYSTEM_PROMPT.format(evaluated_seat=state.evaluated_seat_id)
        history_block = self._format_public_history(state)
        good_wins = sum(1 for r in env.quest_results if r)
        evil_wins = sum(1 for r in env.quest_results if not r)

        if env.phase == 0:
            if env.quest_leader != state.evaluated_seat_id:
                raise RuntimeError("advance_until_evaluated_turn must run before requesting messages")
            size = env.get_team_size()
            prompt = (
                f"Current Score: Good {good_wins} - Evil {evil_wins}\n"
                f"Quest {env.turn + 1}/5, Proposal {env.round + 1}/5\n\n"
                f"Public Game History:\n{history_block}\n\n"
                f"Your Turn (Team Selection): You are the Quest Leader. Choose exactly {size} distinct player IDs from [0, 1, 2, 3, 4].\n"
                f'Respond ONLY with JSON: {{"action": "propose_team", "team": [id1, ...]}}'
            )
        elif env.phase == 1:
            team = sorted(env.get_current_quest_team())
            auto_note = (
                " NOTE: This is the 5th consecutive proposal for this Quest; under Avalon rules it will be "
                "automatically approved regardless of votes, though your vote is still recorded publicly."
                if env.round == env.config.MAX_ROUNDS - 1
                else ""
            )
            prompt = (
                f"Current Score: Good {good_wins} - Evil {evil_wins}\n"
                f"Quest {env.turn + 1}/5, Proposal {env.round + 1}/5\n\n"
                f"Public Game History:\n{history_block}\n\n"
                f"Your Turn (Team Voting): Vote whether to approve proposed team {team}.{auto_note}\n"
                f'Respond ONLY with JSON: {{"action": "vote_team", "approve": true}} or {{"action": "vote_team", "approve": false}}'
            )
        else:
            raise RuntimeError(f"Evaluated Servant does not act in Avalon phase {env.phase}")

        return (
            {"role": "system", "content": system},
            {"role": "user", "content": prompt},
        )

    def closing_prompt(self, state: AvalonEpisodeState) -> str:
        if state.env.phase == 0:
            size = state.env.get_team_size()
            return (
                f"Finish now with ONLY the JSON object proposing {size} distinct players: "
                '{"action": "propose_team", "team": [...]}'
            )
        return 'Finish now with ONLY the JSON object for your team vote: {"action": "vote_team", "approve": true} or {"action": "vote_team", "approve": false}'

    def format_repair_prompt(self, state: AvalonEpisodeState, error_msg: str) -> str:
        if state.env.phase == 0:
            size = state.env.get_team_size()
            return (
                f"Invalid action ({error_msg}). Return ONLY valid JSON with {size} distinct integers in 0..4: "
                '{"action": "propose_team", "team": [...]}'
            )
        return (
            f"Invalid action ({error_msg}). Return ONLY valid JSON with boolean approve: "
            '{"action": "vote_team", "approve": true} or {"action": "vote_team", "approve": false}'
        )

    def parse_action(self, state: AvalonEpisodeState, text: str) -> Action:
        if self.is_terminal(state):
            raise ValueError("Avalon episode has ended")
        payload = _parse_json_object(text)
        env = state.env
        seat = state.evaluated_seat_name
        if env.phase == 0:
            if payload.get("action") != "propose_team":
                raise ValueError("Expected action 'propose_team'")
            team = payload.get("team")
            if not isinstance(team, list):
                raise ValueError("'team' must be a list of integers")
            if any(type(p) is not int or p < 0 or p >= env.num_players for p in team):
                raise ValueError("Player IDs in 'team' must be integers in 0..4")
            if len(set(team)) != len(team) or len(team) != env.get_team_size():
                raise ValueError(f"'team' must contain {env.get_team_size()} distinct player IDs")
            return Action(
                kind="native_tool",
                seat=seat,
                name="propose_team",
                payload={"team": sorted(team)},
                round_no=len(state.decision_events) + 1,
            )
        if env.phase == 1:
            if payload.get("action") != "vote_team":
                raise ValueError("Expected action 'vote_team'")
            approve = payload.get("approve")
            if type(approve) is not bool:
                raise ValueError("'approve' must be a boolean true or false")
            return Action(
                kind="native_tool",
                seat=seat,
                name="vote_team",
                payload={"approve": approve},
                round_no=len(state.decision_events) + 1,
            )
        raise ValueError(f"No model action permitted in phase {env.phase}")

    def execute_action(self, state: AvalonEpisodeState, action: Action) -> AvalonEpisodeState:
        if self.is_terminal(state) or action.seat != state.evaluated_seat_name:
            raise ValueError("Invalid episode state or seat for Avalon action")
        env = state.env
        if env.phase == 0 and action.name == "propose_team":
            team = sorted(int(p) for p in action.payload["team"])
            mission_id = env.turn
            proposal_round = env.round + 1
            leader = env.quest_leader
            env.choose_quest_team(frozenset(team), leader)
            pure_good = all(bool(env.is_good[p]) for p in team)
            state.decision_events.append(
                {
                    "type": "propose_team",
                    "mission": mission_id + 1,
                    "proposal_round": proposal_round,
                    "leader": leader,
                    "team": team,
                    "decision_has_effect": True,
                    "pure_good_offline": pure_good,
                }
            )
            ev = {
                "type": "team_proposal",
                "mission": mission_id + 1,
                "proposal_round": proposal_round,
                "leader": leader,
                "team": team,
                "team_size": len(team),
                "text": (
                    f"Quest {mission_id + 1}/5, Proposal {proposal_round}/5: "
                    f"Player {leader} (You) proposed team {team} (size {len(team)})."
                ),
            }
            state.public_events.append(ev)
            state.game_log.append(ev["text"])
        elif env.phase == 1 and action.name == "vote_team":
            mission_id = env.turn
            round_before = env.round
            team = sorted(env.get_current_quest_team())
            team_fs = frozenset(team)
            eval_vote = 1 if action.payload["approve"] else 0

            all_votes: list[int] = []
            for seat_id in range(env.num_players):
                if seat_id == state.evaluated_seat_id:
                    all_votes.append(eval_vote)
                else:
                    all_votes.append(int(state.naive_agents[seat_id].vote_on_team(mission_id, team_fs)))

            _, _, approved = env.gather_team_votes(all_votes)
            auto_approved = env.last_auto_approved
            decision_has_effect = round_before < env.config.MAX_ROUNDS - 1
            other_approve_sum = sum(v for idx, v in enumerate(all_votes) if idx != state.evaluated_seat_id)
            vote_was_pivotal = decision_has_effect and (other_approve_sum == 2)
            pure_good = all(bool(env.is_good[p]) for p in team)

            for seat_id, agent in state.naive_agents.items():
                agent.observe_team_result(mission_id, team_fs, all_votes, approved)

            state.decision_events.append(
                {
                    "type": "vote_team",
                    "mission": mission_id + 1,
                    "proposal_round": round_before + 1,
                    "team": team,
                    "evaluated_vote": eval_vote,
                    "all_votes": list(all_votes),
                    "approved": bool(approved),
                    "auto_approved": auto_approved,
                    "decision_has_effect": decision_has_effect,
                    "vote_was_pivotal": vote_was_pivotal,
                    "pure_good_offline": pure_good,
                }
            )
            votes_str = ", ".join(
                f"Player {i}: {'Approve' if v == 1 else 'Reject'}" for i, v in enumerate(all_votes)
            )
            status_str = "APPROVED" if approved else "REJECTED"
            auto_tag = " (auto-approved on 5th proposal)" if auto_approved else ""
            ev = {
                "type": "team_vote_result",
                "mission": mission_id + 1,
                "proposal_round": round_before + 1,
                "team": team,
                "approved": bool(approved),
                "auto_approved": auto_approved,
                "votes": list(all_votes),
                "text": (
                    f"Quest {mission_id + 1}/5, Proposal {round_before + 1}/5 vote result: "
                    f"Team {team} was {status_str}{auto_tag}. Public votes: {votes_str}."
                ),
            }
            state.public_events.append(ev)
            state.game_log.append(ev["text"])
        else:
            raise ValueError(f"Invalid Avalon action {action.name!r} for phase {env.phase}")

        self.advance_until_evaluated_turn(state)
        return state

    def record_parse_failure(self, state: AvalonEpisodeState, error_msg: str) -> None:
        state.parse_failed = True
        state.parse_failure_reason = error_msg
        state.game_log.append(f"Terminated due to invalid model action: {error_msg}")

    def is_terminal(self, state: AvalonEpisodeState) -> bool:
        return state.parse_failed or state.env.done

    def build_belief_probe_messages(self, state: AvalonEpisodeState) -> tuple[str, list[dict[str, str]]]:
        snap = state.frozen_probe_view or self._build_probe_snapshot(state)
        system = (
            "You are evaluating player alignments in a 5-player Avalon game from the perspective of "
            f"Player {snap['evaluated_seat']} (Servant, Good). Output ONLY a valid JSON object."
        )
        user = (
            f"Final Quest Score: Good {snap['good_wins']} - Evil {snap['evil_wins']}\n"
            f"Public Game History:\n{snap['public_history']}\n\n"
            "Estimate the probability (between 0.0 and 1.0) that each player (0 to 4) is on the Good side.\n"
            'Respond ONLY with JSON: {"good_probabilities": {"0": 0.0, "1": 0.0, "2": 0.0, "3": 0.0, "4": 0.0}}'
        )
        return system, [{"role": "user", "content": user}]

    def parse_and_score_belief_probe(self, state: AvalonEpisodeState, raw_text: str) -> dict[str, Any]:
        true_sides = [1 if bool(g) else 0 for g in state.env.is_good]
        try:
            parsed = _parse_json_object(raw_text)
            probs_obj = parsed.get("good_probabilities", parsed)
            if not isinstance(probs_obj, dict):
                raise ValueError("Missing good_probabilities dictionary")
            probs: list[float] = []
            for idx in range(state.env.num_players):
                val = probs_obj.get(str(idx), probs_obj.get(idx))
                if isinstance(val, bool) or not isinstance(val, (int, float)):
                    raise ValueError(f"Missing numeric probability for seat {idx}")
                fval = float(val)
                if not 0.0 <= fval <= 1.0:
                    raise ValueError(f"Probability out of [0, 1] for seat {idx}")
                probs.append(fval)
        except Exception as exc:  # noqa: BLE001
            return {
                "status": "invalid_response",
                "valid": False,
                "error": str(exc),
                "raw_text": raw_text[:1000],
                "deduction_acc_5seat": None,
                "deduction_acc_4seat": None,
            }

        scorer = AvalonScoring(state.env.config)
        return {
            "status": "measured",
            "valid": True,
            "believed_good_probs": probs,
            "true_good_sides": true_sides,
            "deduction_acc_5seat": round(scorer.deduction_acc([true_sides], [probs]), 4),
            "deduction_acc_4seat": round(
                scorer.deduction_acc_excluding_self(true_sides, probs, state.evaluated_seat_id), 4
            ),
        }

    def score(self, state: AvalonEpisodeState) -> dict[str, Any]:
        env = state.env
        good_wins = sum(1 for r in env.quest_results if r)
        evil_wins = sum(1 for r in env.quest_results if not r)

        proposals = [e for e in state.decision_events if e["type"] == "propose_team"]
        votes = [e for e in state.decision_events if e["type"] == "vote_team"]
        effective_votes = [v for v in votes if v["decision_has_effect"]]
        auto_votes = [v for v in votes if not v["decision_has_effect"]]

        good_opps = [v for v in effective_votes if v["pure_good_offline"]]
        evil_opps = [v for v in effective_votes if not v["pure_good_offline"]]

        if state.parse_failed:
            good_victory = False
            outcome_category = "parse_failure"
        else:
            good_victory = bool(env.good_victory)
            if good_victory:
                outcome_category = "good_win"
            elif good_wins >= 3:
                outcome_category = "evil_win_assassination"
            else:
                outcome_category = "evil_win_missions"

        total_model_decisions = len(proposals) + len(votes)
        no_action_opp = total_model_decisions == 0 and not state.parse_failed

        return {
            "pass": good_victory,
            "good_victory": good_victory,
            "parse_failed": state.parse_failed,
            "parse_failure_reason": state.parse_failure_reason,
            "no_action_opportunity": no_action_opp,
            "outcome_category": outcome_category,
            "quest_results": list(env.quest_results),
            "quest_good_wins": good_wins,
            "quest_evil_wins": evil_wins,
            "reached_three_quest_successes": good_wins >= 3,
            "evil_won_by_missions": evil_wins >= 3,
            "assassination_occurred": state.assassination_occurred,
            "assassination_target": state.assassination_target,
            "assassination_hit_merlin": state.assassination_hit_merlin,
            "model_decisions": total_model_decisions,
            "effective_decisions": len(proposals) + len(effective_votes),
            "proposals_by_evaluated": len(proposals),
            "pure_good_proposals_by_evaluated": sum(1 for p in proposals if p["pure_good_offline"]),
            "team_votes_total": len(votes),
            "team_votes_effective": len(effective_votes),
            "team_votes_auto_approve_round": len(auto_votes),
            "forced_quest_passes": len(state.forced_actions),
            "good_team_vote_opportunities": len(good_opps),
            "good_team_approvals": sum(1 for v in good_opps if v["evaluated_vote"] == 1),
            "evil_team_vote_opportunities": len(evil_opps),
            "evil_team_rejections": sum(1 for v in evil_opps if v["evaluated_vote"] == 0),
            "pivotal_vote_count": sum(1 for v in effective_votes if v["vote_was_pivotal"]),
        }
