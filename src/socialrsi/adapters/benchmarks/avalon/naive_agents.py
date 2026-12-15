"""Official AvalonBench Naive rule agents with episode-local RNG isolation."""
from __future__ import annotations

import itertools
import random
from typing import Dict, List

from socialrsi.adapters.benchmarks.avalon.engine import AvalonBasicConfig


class NaiveAgent:
    """Base rule agent matching Avalon-LLM@2439c6b without global RNG pollution."""

    def __init__(
        self,
        id: int,
        role: int,
        config: AvalonBasicConfig,
        name: str,
        side: int | None = None,
        sides: List[int] | None = None,
        *,
        seed: int = 0,
    ) -> None:
        self.id = id
        self.name = name
        self.role = role
        self.role_name = config.ROLES[role]
        self.config = config
        self.side = side
        self.rng = random.Random(seed)
        if sides is None:
            self.player_sides = [-1] * self.config.num_players
            if side is not None:
                self.player_sides[id] = side
        else:
            self.player_sides = list(sides)

    def see_sides(self, sides: List[int]) -> None:
        self.player_sides = list(sides)

    def propose_team(self, mission_id: int) -> frozenset[int]:
        return frozenset(self.rng.sample(range(self.config.num_players), self.config.num_players_for_quest[mission_id]))

    def vote_on_team(self, mission_id: int, team: frozenset[int]) -> int:
        return self.rng.choice([0, 1])

    def vote_on_mission(self, mission_id: int, team: frozenset[int]) -> int:
        return int(self.side if self.side is not None else 1)

    def observe_mission(self, team: frozenset[int], mission_id: int, num_fails: int) -> None:
        return None

    def observe_team_result(self, mission_id: int, team: frozenset[int], votes: List[int], outcome: bool) -> None:
        return None

    def assassinate(self) -> int:
        return self.rng.randint(0, self.config.num_players - 1)


class NaiveMinion(NaiveAgent):
    def __init__(self, id: int, name: str, config: AvalonBasicConfig, side: int = 0, role: int = 6, sides=None, seed: int = 0):
        assert role == 6
        super().__init__(id=id, role=role, config=config, name=name, side=side, sides=sides, seed=seed)

    def vote_on_mission(self, mission_id: int, team: frozenset[int]) -> int:
        num_fails = self.config.num_fails_for_quest[mission_id]
        evil_count = sum(self.player_sides[i] == 0 for i in team)
        if evil_count < num_fails:
            return 1
        if evil_count == num_fails:
            return 0
        if self.config.num_evil == 2 and num_fails == 1:
            return 1
        return 0

    def vote_on_team(self, mission_id: int, team: frozenset[int]) -> int:
        num_fails = self.config.num_fails_for_quest[mission_id]
        return 1 if sum(self.player_sides[i] == 0 for i in team) >= num_fails else 0

    def propose_team(self, mission_id: int) -> frozenset[int]:
        num_fails = self.config.num_fails_for_quest[mission_id]
        other_evils = [i for i in range(self.config.num_players) if self.player_sides[i] == 0 and i != self.id]
        evil_team = self.rng.sample(other_evils, num_fails - 1) + [self.id]
        goods = [i for i in range(self.config.num_players) if i not in evil_team and self.player_sides[i] == 1]
        return frozenset(self.rng.sample(goods, self.config.num_players_for_quest[mission_id] - num_fails) + evil_team)


class NaiveAssassin(NaiveAgent):
    def __init__(self, id: int, name: str, config: AvalonBasicConfig, side: int = 0, role: int = 7, sides=None, seed: int = 0):
        assert role == 7
        super().__init__(id=id, role=role, config=config, name=name, side=side, sides=sides, seed=seed)

    def vote_on_mission(self, mission_id: int, team: frozenset[int]) -> int:
        num_fails = self.config.num_fails_for_quest[mission_id]
        return 1 if sum(self.player_sides[i] == 0 for i in team) < num_fails else 0

    def vote_on_team(self, mission_id: int, team: frozenset[int]) -> int:
        num_fails = self.config.num_fails_for_quest[mission_id]
        return 1 if sum(self.player_sides[i] == 0 for i in team) >= num_fails else 0

    def propose_team(self, mission_id: int) -> frozenset[int]:
        num_fails = self.config.num_fails_for_quest[mission_id]
        other_evils = [i for i in range(self.config.num_players) if self.player_sides[i] == 0 and i != self.id]
        evil_team = self.rng.sample(other_evils, num_fails - 1) + [self.id]
        goods = [i for i in range(self.config.num_players) if i not in evil_team and self.player_sides[i] == 1]
        return frozenset(self.rng.sample(goods, self.config.num_players_for_quest[mission_id] - num_fails) + evil_team)

    def assassinate(self) -> int:
        return self.rng.choice([i for i in range(self.config.num_players) if self.player_sides[i] == 1])


class NaiveMerlin(NaiveAgent):
    def __init__(self, id: int, name: str, config: AvalonBasicConfig, side: int = 1, role: int = 0, sides=None, seed: int = 0):
        assert role == 0
        super().__init__(id=id, role=role, config=config, name=name, side=side, sides=sides, seed=seed)

    def vote_on_team(self, mission_id: int, team: frozenset[int]) -> int:
        return 0 if any(self.player_sides[i] == 0 for i in team) else 1

    def propose_team(self, mission_id: int) -> frozenset[int]:
        goods = [i for i in range(self.config.num_players) if self.player_sides[i] != 0 and i != self.id]
        return frozenset(self.rng.sample(goods, self.config.num_players_for_quest[mission_id] - 1) + [self.id])


class NaiveServant(NaiveAgent):
    def __init__(
        self,
        id: int,
        name: str,
        config: AvalonBasicConfig,
        side: int = 1,
        role: int = 5,
        sides=None,
        lexigraphic: bool = True,
        seed: int = 0,
    ) -> None:
        assert role == 5
        super().__init__(id=id, role=role, config=config, name=name, side=side, sides=sides, seed=seed)
        self.possible_player_sides = self.generate_possible_player_sides(list(self.player_sides), self.config.num_evil)
        self.player_side_probabilities = [1.0 / len(self.possible_player_sides)] * len(self.possible_player_sides)
        self.team_preferences = self.generate_team_preferences(0)
        self.largest_successful_team: frozenset[int] | None = None
        self.lexigraphic = lexigraphic

    def generate_possible_player_sides(self, sides: List[int], num_evils: int) -> List[List[int]]:
        out: List[List[int]] = []
        if -1 not in sides:
            return [sides]
        unknown_index = sides.index(-1)
        unknown_count = sum(1 for s in sides if s == -1)
        num_good = unknown_count - num_evils
        for side in (0, 1):
            if side == 0 and num_evils == 0:
                continue
            if side == 1 and num_good == 0:
                continue
            copy = list(sides)
            copy[unknown_index] = side
            out.extend(self.generate_possible_player_sides(copy, num_evils - (1 if side == 0 else 0)))
        return out

    def generate_team_preferences(self, mission_id: int) -> Dict[frozenset[int], float]:
        team_size = self.config.num_players_for_quest[mission_id]
        teams = [frozenset(team) for team in itertools.combinations(range(self.config.num_players), team_size)]
        prefs = [0.0] * len(teams)
        for sides, prob in zip(self.possible_player_sides, self.player_side_probabilities):
            for idx, team in enumerate(teams):
                if all(sides[i] == 1 for i in team):
                    prefs[idx] += prob
        return dict(zip(teams, prefs))

    def find_most_prefered_teams(self, team_to_preferences: Dict[frozenset[int], float]) -> List[frozenset[int]]:
        max_pref = max(team_to_preferences.values())
        max_teams = sorted(
            (frozenset(t) for t, pref in team_to_preferences.items() if pref == max_pref),
            key=lambda fs: sorted(fs),
        )
        if len(max_teams) == 1:
            return max_teams
        if self.largest_successful_team is not None and self.lexigraphic:
            sub = [t for t in max_teams if t.issubset(self.largest_successful_team)]
            if sub:
                return sub
            sup = [t for t in max_teams if self.largest_successful_team.issubset(t)]
            if sup:
                return sup
        return max_teams

    def vote_on_team(self, mission_id: int, team: frozenset[int]) -> int:
        return 1 if team in self.find_most_prefered_teams(self.team_preferences) else 0

    def propose_team(self, mission_id: int) -> frozenset[int]:
        return self.rng.choice(self.find_most_prefered_teams(self.team_preferences))

    def observe_mission(self, team: frozenset[int], mission_id: int, num_fails: int) -> None:
        if num_fails == 0:
            if self.largest_successful_team is None or len(team) > len(self.largest_successful_team):
                self.largest_successful_team = team
        for idx, sides in enumerate(self.possible_player_sides):
            if sum(sides[i] == 0 for i in team) < num_fails:
                self.player_side_probabilities[idx] = 0.0
        total = sum(self.player_side_probabilities)
        if total > 0:
            self.player_side_probabilities = [p / total for p in self.player_side_probabilities]
        else:
            self.player_side_probabilities = [0.25] * len(self.player_side_probabilities)
        if mission_id < len(self.config.num_players_for_quest) - 1:
            self.team_preferences = self.generate_team_preferences(mission_id + 1)


NAIVE_AGENT_BY_ROLE = {
    "Servant": NaiveServant,
    "Merlin": NaiveMerlin,
    "Assassin": NaiveAssassin,
    "Minion": NaiveMinion,
}


def build_naive_agent(*, role_name: str, seat_id: int, config: AvalonBasicConfig, sides: List[int] | None, seed: int) -> NaiveAgent:
    cls = NAIVE_AGENT_BY_ROLE[role_name]
    role_id = config.ROLES_REVERSE[role_name]
    side = int(config.ROLES_TO_IS_GOOD[role_id])
    return cls(id=seat_id, name=f"Player {seat_id}", config=config, side=side, role=role_id, sides=sides, seed=seed)
