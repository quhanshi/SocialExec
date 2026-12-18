"""Persistent JSON-RPC stdio worker wrapping Google DeepMind HLE@54e7959."""
from __future__ import annotations

import json
import sys
import traceback

from hanabi_learning_environment import pyhanabi, rl_env
from hanabi_learning_environment.agents.simple_agent import SimpleAgent

COLOR_CHARS = list(pyhanabi.COLOR_CHAR)


class _HleSession:
    def __init__(self) -> None:
        self.env: rl_env.HanabiEnv | None = None
        self.obs: dict | None = None
        self.config: dict | None = None
        self.simple_agents: dict[int, SimpleAgent] = {}

    def reset(self, config: dict) -> dict:
        cfg = {
            "colors": int(config.get("colors", 5)),
            "ranks": int(config.get("ranks", 5)),
            "players": int(config.get("players", 2)),
            "hand_size": int(config.get("hand_size", 5)),
            "max_information_tokens": int(config.get("max_information_tokens", 8)),
            "max_life_tokens": int(config.get("max_life_tokens", 3)),
            "observation_type": int(config.get("observation_type", pyhanabi.AgentObservationType.CARD_KNOWLEDGE.value)),
            "seed": int(config.get("seed", 0)),
            "random_start_player": bool(config.get("random_start_player", False)),
        }
        self.config = cfg
        self.env = rl_env.HanabiEnv(config=cfg)
        self.obs = self.env.reset()
        self.simple_agents = {
            pid: SimpleAgent({"players": cfg["players"], "information_tokens": cfg["max_information_tokens"]})
            for pid in range(cfg["players"])
        }
        return self._snapshot(reward=0, done=self.env.state.is_terminal(), last_action=None)

    def step(self, action: dict | int) -> dict:
        if self.env is None:
            raise RuntimeError("Environment not initialized")
        obs, reward, done, _info = self.env.step(action)
        self.obs = obs
        return self._snapshot(reward=reward, done=done, last_action=action)

    def simple_agent_act(self, player: int) -> dict:
        if self.env is None or self.obs is None:
            raise RuntimeError("Environment not initialized")
        p_obs = self.obs["player_observations"][int(player)]
        move = self.simple_agents[int(player)].act(p_obs)
        return {"action": move}

    def get_state(self) -> dict:
        if self.env is None:
            raise RuntimeError("Environment not initialized")
        return self._snapshot(reward=0, done=self.env.state.is_terminal(), last_action=None)

    def _sanitize_player_obs(self, player_id: int, p_obs: dict) -> dict:
        py_obs = p_obs["pyhanabi"]
        num_colors = self.env.game.num_colors()
        num_ranks = self.env.game.num_ranks()
        plausible_knowledge = []
        for player_kn in py_obs.card_knowledge():
            cards_kn = []
            for kn in player_kn:
                c_idx = kn.color()
                r_idx = kn.rank()
                cards_kn.append({
                    "color": COLOR_CHARS[c_idx] if c_idx is not None else None,
                    "rank": r_idx,
                    "plausible_colors": [COLOR_CHARS[c] for c in range(num_colors) if kn.color_plausible(c)],
                    "plausible_ranks": [r for r in range(num_ranks) if kn.rank_plausible(r)],
                })
            plausible_knowledge.append(cards_kn)

        last_moves = []
        for item in py_obs.last_moves():
            mv = item.move()
            mv_dict = mv.to_dict()
            last_moves.append({
                "player": item.player(),
                "move": mv_dict,
                "scored": bool(item.scored()),
                "information_token": bool(item.information_token()),
                "color": COLOR_CHARS[item.color()] if item.color() is not None and item.color() >= 0 else None,
                "rank": item.rank() if item.rank() is not None and item.rank() >= 0 else None,
                "card_info_revealed": [bool(x) for x in item.card_info_revealed()],
                "card_info_newly_revealed": [bool(x) for x in item.card_info_newly_revealed()],
            })

        return {
            "observer_player": player_id,
            "current_player": int(p_obs["current_player"]),
            "current_player_offset": int(p_obs["current_player_offset"]),
            "life_tokens": int(p_obs["life_tokens"]),
            "information_tokens": int(p_obs["information_tokens"]),
            "num_players": int(p_obs["num_players"]),
            "deck_size": int(p_obs["deck_size"]),
            "fireworks": dict(p_obs["fireworks"]),
            "legal_moves": list(p_obs["legal_moves"]),
            "legal_moves_as_int": [int(x) for x in p_obs["legal_moves_as_int"]],
            "observed_hands": [list(h) for h in p_obs["observed_hands"]],
            "discard_pile": list(p_obs["discard_pile"]),
            "card_knowledge": plausible_knowledge,
            "last_moves": last_moves,
        }

    def _snapshot(self, *, reward: int | float, done: bool, last_action: dict | int | None) -> dict:
        state = self.env.state
        true_hands = [[c.to_dict() for c in hand] for hand in state.player_hands()]
        fireworks_raw = state.fireworks()
        fireworks = {COLOR_CHARS[i]: int(v) for i, v in enumerate(fireworks_raw)}
        player_views = {
            str(pid): self._sanitize_player_obs(pid, self.obs["player_observations"][pid])
            for pid in range(self.env.players)
        }
        offline_truth = {
            "done": bool(done),
            "end_of_game_status": state.end_of_game_status().name,
            "cur_player": int(state.cur_player()),
            "score": int(state.score()) if done else int(sum(fireworks.values())),
            "fireworks": fireworks,
            "fireworks_total": int(sum(fireworks.values())),
            "life_tokens": int(state.life_tokens()),
            "information_tokens": int(state.information_tokens()),
            "deck_size": int(state.deck_size()),
            "discard_pile": [c.to_dict() for c in state.discard_pile()],
            "true_hands": true_hands,
            "reward": float(reward),
            "last_action": last_action,
        }
        return {
            "player_views": player_views,
            "offline_truth": offline_truth,
        }


def main() -> int:
    session = _HleSession()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        req = json.loads(line)
        req_id = req.get("id")
        cmd = req.get("cmd")
        try:
            if cmd == "reset":
                res = session.reset(req.get("config") or {})
            elif cmd == "step":
                res = session.step(req["action"])
            elif cmd == "simple_agent_act":
                res = session.simple_agent_act(req["player"])
            elif cmd == "get_state":
                res = session.get_state()
            elif cmd == "quit":
                print(json.dumps({"id": req_id, "ok": True, "result": {"bye": True}}), flush=True)
                return 0
            else:
                raise ValueError(f"Unknown command: {cmd!r}")
            print(json.dumps({"id": req_id, "ok": True, "result": res}), flush=True)
        except Exception as exc:
            print(json.dumps({
                "id": req_id,
                "ok": False,
                "error": f"{type(exc).__name__}: {exc}",
                "traceback": traceback.format_exc(),
            }), flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
