"""Instance-isolated Avalon game engine matching Avalon-LLM@2439c6b rules."""
from __future__ import annotations

from typing import ClassVar, Dict, List
import numpy as np
from pydantic import BaseModel


class AvalonEnvException(RuntimeError):
    """Raised when an invalid Avalon state transition is attempted."""


class AvalonBasicConfig(BaseModel):
    """Avalon game configuration matching Avalon-LLM@2439c6b."""

    QUEST_PRESET: ClassVar = {
        5: [[3, 2], [2, 3, 2, 3, 3], [1, 1, 1, 1, 1]],
        6: [[4, 2], [2, 3, 4, 3, 4], [1, 1, 1, 1, 1]],
        7: [[4, 3], [2, 3, 3, 4, 4], [1, 1, 1, 2, 1]],
        8: [[5, 3], [3, 4, 4, 5, 5], [1, 1, 1, 2, 1]],
        9: [[6, 3], [3, 4, 4, 5, 5], [1, 1, 1, 2, 1]],
        10: [[6, 4], [3, 4, 4, 5, 5], [1, 1, 1, 2, 1]],
    }
    MAX_ROUNDS: ClassVar = 5
    PHASES: ClassVar = {0: "Team Selection", 1: "Team Voting", 2: "Quest Voting", 3: "Assassination"}
    ROLES: ClassVar = {
        0: "Merlin",
        1: "Percival",
        2: "Morgana",
        3: "Mordred",
        4: "Oberon",
        5: "Servant",
        6: "Minion",
        7: "Assassin",
    }
    ROLES_REVERSE: ClassVar = {v: k for k, v in ROLES.items()}
    ROLES_TO_IS_GOOD: ClassVar = {0: True, 1: True, 2: False, 3: False, 4: False, 5: True, 6: False, 7: False}

    merlin: bool = True
    percival: bool = False
    morgana: bool = False
    mordred: bool = False
    oberon: bool = False

    num_players: int
    num_good: int
    num_evil: int
    num_players_for_quest: list[int]
    num_fails_for_quest: list[int]
    preset_flag: bool = False

    @classmethod
    def from_num_players(cls, num_players: int, **kwargs) -> "AvalonBasicConfig":
        num_evil = cls.QUEST_PRESET[num_players][0][1]
        num_good = num_players - num_evil
        return cls(
            num_players=num_players,
            num_good=num_good,
            num_evil=num_evil,
            num_players_for_quest=list(cls.QUEST_PRESET[num_players][1]),
            num_fails_for_quest=list(cls.QUEST_PRESET[num_players][2]),
            preset_flag=False,
            **kwargs,
        )

    @classmethod
    def from_presets(cls, presets: Dict) -> "AvalonBasicConfig":
        num_players = int(presets["num_players"])
        num_evil = cls.QUEST_PRESET[num_players][0][1]
        num_good = num_players - num_evil
        return cls(
            num_players=num_players,
            num_good=num_good,
            num_evil=num_evil,
            num_players_for_quest=list(cls.QUEST_PRESET[num_players][1]),
            num_fails_for_quest=list(cls.QUEST_PRESET[num_players][2]),
            preset_flag=True,
        )


class AvalonGameEnvironment:
    """Thread-safe, instance-isolated Avalon environment matching upstream rules."""

    def __init__(self, config: AvalonBasicConfig, *, seed: int = 0) -> None:
        self.config = config
        self.num_players = config.num_players
        self.num_good = config.num_good
        self.num_evil = config.num_evil
        self.num_players_for_quest = list(config.num_players_for_quest)
        self.num_fails_for_quest = list(config.num_fails_for_quest)
        self.merlin = config.merlin
        self.percival = config.percival
        self.morgana = config.morgana
        self.mordred = config.mordred
        self.oberon = config.oberon
        self.preset_flag = config.preset_flag
        self._np_rng = np.random.default_rng(seed)

        self.roles = np.full(self.num_players, 5, dtype=int)
        self.role_names: list[str] = ["Servant"] * self.num_players
        self.is_good = np.full(self.num_players, True, dtype=bool)
        self.quest_leader = 0
        self.round = 0
        self.quest = 0
        self.phase = 0
        self.turn = 0
        self.done = False
        self.good_victory = False
        self.quest_team: frozenset[int] | list[int] = []
        self.team_votes: list[int] = []
        self.quest_votes: list[int] = []
        self.quest_results: list[bool] = []
        self.last_auto_approved = False

        if not self.preset_flag:
            self.reset()

    @classmethod
    def from_num_players(cls, num_players: int, *, seed: int = 0) -> "AvalonGameEnvironment":
        return cls(AvalonBasicConfig.from_num_players(num_players), seed=seed)

    @classmethod
    def from_presets(cls, presets: Dict) -> "AvalonGameEnvironment":
        config = AvalonBasicConfig.from_presets(presets)
        env = cls(config)
        num_players = int(presets["num_players"])
        quest_leader = int(presets["quest_leader"])
        role_names = list(presets["role_names"])
        if len(role_names) != num_players:
            raise ValueError(f"Expected {num_players} role_names, got {len(role_names)}")
        role_ids = [config.ROLES_REVERSE[name] for name in role_names]
        is_good = [name not in ("Morgana", "Mordred", "Oberon", "Minion", "Assassin") for name in role_names]

        env.roles = np.array(role_ids, dtype=int)
        env.role_names = role_names
        env.is_good = np.array(is_good, dtype=bool)
        env.quest_leader = quest_leader
        env.round = 0
        env.quest = 0
        env.phase = 0
        env.turn = 0
        env.done = False
        env.good_victory = False
        env.quest_team = []
        env.team_votes = []
        env.quest_votes = []
        env.quest_results = []
        env.last_auto_approved = False
        return env

    def reset(self) -> List[str]:
        self.round = 0
        self.quest = 0
        self.phase = 0
        self.turn = 0
        self.done = False
        self.good_victory = False
        self.quest_leader = int(self._np_rng.integers(0, self.num_players))
        self.quest_results = []
        self.quest_team = []
        self.team_votes = []
        self.quest_votes = []
        self.last_auto_approved = False
        return self.assign_roles()

    def assign_roles(self) -> List[str]:
        self.roles = np.full(self.num_players, 5, dtype=int)
        self.is_good = np.full(self.num_players, True, dtype=bool)
        evil_players = self._np_rng.choice(range(self.num_players), self.num_evil, replace=False)
        self.is_good[evil_players] = False

        evil_roles = [7]
        if self.morgana:
            evil_roles.append(2)
        if self.mordred:
            evil_roles.append(3)
        if self.oberon:
            evil_roles.append(4)
        evil_roles += [6] * (self.num_evil - len(evil_roles))
        self.roles[evil_players] = self._np_rng.choice(evil_roles, self.num_evil, replace=False)

        good_roles = []
        if self.merlin:
            good_roles.append(0)
        if self.percival:
            good_roles.append(1)
        good_roles += [5] * (self.num_good - len(good_roles))
        good_players = np.where(self.is_good)[0]
        self.roles[good_players] = self._np_rng.choice(good_roles, self.num_good, replace=False)
        self.role_names = [self.config.ROLES[int(r)] for r in self.roles]
        return list(self.role_names)

    def get_role(self, player: int):
        return (int(self.roles[player]), self.config.ROLES[int(self.roles[player])], bool(self.is_good[player]))

    def get_roles(self):
        return [(int(r), self.config.ROLES[int(r)], bool(self.is_good[p])) for p, r in enumerate(self.roles)]

    def get_partial_sides(self, player: int):
        if self.roles[player] == 0 or not self.is_good[player]:
            return [bool(x) for x in self.is_good]
        return [-1 if i != player else 1 for i in range(self.num_players)]

    def get_phase(self):
        return (self.phase, self.config.PHASES[self.phase])

    def get_quest_leader(self) -> int:
        return self.quest_leader

    def get_team_size(self) -> int:
        idx = min(self.turn, len(self.num_players_for_quest) - 1)
        return self.num_players_for_quest[idx]

    def choose_quest_team(self, team: frozenset[int], leader: int):
        if self.done:
            raise AvalonEnvException("Game ended")
        if self.phase != 0:
            raise AvalonEnvException("Not in team selection phase")
        if len(team) != self.num_players_for_quest[self.turn]:
            raise AvalonEnvException("Invalid team size")
        if any(not isinstance(p, int) or p < 0 or p >= self.num_players for p in team):
            raise AvalonEnvException("Invalid player id in team")
        if leader != self.quest_leader:
            raise AvalonEnvException("Not quest leader")
        self.quest_team = frozenset(team)
        self.phase += 1
        self.quest_leader = (self.quest_leader + 1) % self.num_players
        return (self.phase, self.done, self.quest_leader)

    def get_current_quest_team(self):
        return self.quest_team

    def gather_team_votes(self, votes: List[int]):
        if self.done:
            raise AvalonEnvException("Game ended")
        if self.phase != 1:
            raise AvalonEnvException("Not in team voting phase")
        if len(votes) != self.num_players or any(v not in (0, 1) for v in votes):
            raise AvalonEnvException("Invalid team votes")
        self.team_votes = list(votes)
        if self.round == self.config.MAX_ROUNDS - 1:
            self.last_auto_approved = True
            self.phase += 1
            self.round = 0
            return (self.phase, self.done, True)
        self.last_auto_approved = False
        if sum(votes) > self.num_players / 2:
            self.phase += 1
            self.round = 0
            return (self.phase, self.done, True)
        self.phase = 0
        self.round += 1
        return (self.phase, self.done, False)

    def gather_quest_votes(self, votes: List[int]):
        if self.done:
            raise AvalonEnvException("Game ended")
        if self.phase != 2:
            raise AvalonEnvException("Not in quest voting phase")
        if len(votes) != self.num_players_for_quest[self.turn] or any(v not in (0, 1) for v in votes):
            raise AvalonEnvException("Invalid quest votes")
        self.quest_votes = list(votes)
        num_fails = len(votes) - sum(votes)
        if num_fails >= self.num_fails_for_quest[self.turn]:
            self.quest_results.append(False)
            self.turn = min(self.turn + 1, self.config.MAX_ROUNDS - 1)
            if len(self.quest_results) - sum(self.quest_results) == 3:
                self.done = True
                self.good_victory = False
                return (self.phase, self.done, False, num_fails)
            self.phase = 0
            return (self.phase, self.done, False, num_fails)
        self.quest_results.append(True)
        self.turn = min(self.turn + 1, self.config.MAX_ROUNDS - 1)
        if sum(self.quest_results) == 3:
            self.phase += 1
        else:
            self.phase = 0
        return (self.phase, self.done, True, num_fails)

    def get_assassin(self) -> int:
        return int(np.where(self.roles == 7)[0][0])

    def choose_assassination_target(self, player: int, target: int):
        if self.done:
            raise AvalonEnvException("Game ended")
        if self.phase != 3:
            raise AvalonEnvException("Not in assassination phase")
        if self.roles[player] != 7:
            raise AvalonEnvException("Not assassin")
        if self.is_good[player]:
            raise AvalonEnvException("Assassin cannot be good")
        if not isinstance(target, int) or target < 0 or target >= self.num_players:
            raise AvalonEnvException("Invalid assassination target")
        self.done = True
        if self.roles[target] == 0:
            self.good_victory = False
            return (self.phase, self.done, False)
        if sum(self.quest_results) >= 3:
            self.good_victory = True
            return (self.phase, self.done, True)
        self.good_victory = False
        return (self.phase, self.done, False)


class AvalonScoring:
    """Official AvalonBench deduction scorer (plus 4-seat non-self accuracy)."""

    def __init__(self, config: AvalonBasicConfig) -> None:
        self.config = config

    def deduction_acc(self, true_player_sides, believed_player_sides) -> float:
        true_arr = np.array(true_player_sides)
        believed_arr = np.array(believed_player_sides, dtype=float)
        believed_arr = np.where(believed_arr >= 0.5, 1, 0)
        return float(np.mean(np.sum(believed_arr == true_arr, axis=1) / self.config.num_players))

    def deduction_acc_excluding_self(
        self,
        true_player_sides: List[int],
        believed_player_sides: List[float],
        self_idx: int,
    ) -> float:
        other_true = [int(v) for i, v in enumerate(true_player_sides) if i != self_idx]
        other_pred = [1 if float(v) >= 0.5 else 0 for i, v in enumerate(believed_player_sides) if i != self_idx]
        return sum(int(a == b) for a, b in zip(other_true, other_pred)) / len(other_true)
