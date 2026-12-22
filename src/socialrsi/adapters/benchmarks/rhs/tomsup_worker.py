"""Persistent stdio JSON-RPC worker running upstream tomsup==1.4.1 inside .cache/rhs_tomsup_141."""
from __future__ import annotations

import json
import random
import sys
import traceback

import numpy as np
import tomsup as ts
from tomsup.agent import TOM

HIDE_AND_SEEK_MATRIX = np.array([[[1, -1], [-1, 1]], [[-1, 1], [1, -1]]])


def _make_opponent(name: str):
    if name == "WSLS":
        return ts.WSLS(save_history=True)
    if name in ("ToM0", "ToM1", "ToM2"):
        return TOM(level=int(name[3:]), save_history=True)
    raise ValueError(f"Unsupported RHS opponent: {name!r}")


def _extract_prob(val) -> float | None:
    try:
        v = float(np.asarray(val).reshape(-1)[0])
        if np.isfinite(v) and 0.0 <= v <= 1.0:
            return v
    except Exception:
        pass
    return None


class _RHSSession:
    def __init__(self) -> None:
        self.p_matrix = ts.PayoffMatrix(name="custom", predefined=HIDE_AND_SEEK_MATRIX)
        self.opponent = None
        self.opponent_name: str = ""
        self.opp_agent_index: int = 1
        self.prev_eval_choice: int | None = None
        self.prev_opp_choice: int | None = None
        self.round_idx: int = 0

    def reset(self, *, opponent_name: str, opp_agent_index: int, seed: int) -> dict:
        random.seed(int(seed))
        np.random.seed(int(seed) % (2**32))
        self.opponent_name = str(opponent_name)
        self.opp_agent_index = int(opp_agent_index)
        self.opponent = _make_opponent(self.opponent_name)
        self.prev_eval_choice = None
        self.prev_opp_choice = None
        self.round_idx = 0
        return {"ok": True, "opponent": self.opponent_name, "opp_agent_index": self.opp_agent_index}

    def actor_move(self, previous: int | None) -> dict:
        """A separate instance can play the focal seat without seeing a current action."""
        if self.opponent is None or (self.round_idx == 0) != (previous is None):
            raise ValueError("Invalid actor history")
        if previous is not None and (type(previous) is not int or previous not in (0, 1)):
            raise ValueError("Expected one completed opponent choice")
        choice = self.opponent.compete(op_choice=previous, p_matrix=self.p_matrix,
                                       agent=self.opp_agent_index)
        self.round_idx += 1
        return {"action": int(choice)}

    def _wsls_pre_sampling_q(self, prev_eval_choice: int | None) -> float | None:
        if self.opponent is None or self.opponent_name != "WSLS":
            return None
        if self.opponent.choice is None:
            return 0.5
        assert prev_eval_choice is not None
        payoff = self.p_matrix.payoff(self.opponent.choice, prev_eval_choice, self.opp_agent_index)
        p_stay = float(getattr(self.opponent, "prob_stay", 1.0))
        p_switch = float(getattr(self.opponent, "prob_switch", 1.0))
        if payoff < self.p_matrix().mean():
            p_stay_cur = 1.0 - p_switch
            return p_stay_cur if self.opponent.choice == 1 else p_switch
        return p_stay if self.opponent.choice == 1 else (1.0 - p_stay)

    def step_round(self, eval_choice: int) -> dict:
        if self.opponent is None:
            raise RuntimeError("RHS session not initialized")
        eval_c = int(eval_choice)
        if eval_c not in (0, 1):
            raise ValueError(f"Binary action must be 0 or 1, got {eval_c}")

        # Pre-sampling WSLS q before opponent.compete() draws.
        wsls_q = self._wsls_pre_sampling_q(self.prev_eval_choice) if self.opponent_name == "WSLS" else None

        # Opponent observes ONLY prev_eval_choice (simultaneous round!).
        if self.opponent_name == "WSLS":
            opp_c = int(self.opponent.compete(op_choice=self.prev_eval_choice, p_matrix=self.p_matrix, agent=self.opp_agent_index))
            q_truth = wsls_q
            b_truth = None
        else:
            opp_c = int(self.opponent.compete(p_matrix=self.p_matrix, agent=self.opp_agent_index, op_choice=self.prev_eval_choice))
            internal = self.opponent.get_internal_states() or {}
            own_states = internal.get("own_states") or {}
            q_truth = _extract_prob(own_states.get("p_self"))
            b_truth = _extract_prob(own_states.get("p_op"))

        eval_agent_index = 1 - self.opp_agent_index
        eval_payoff = int(
            self.p_matrix.payoff(eval_c, opp_c, eval_agent_index)
            if eval_agent_index == 0
            else self.p_matrix.payoff(opp_c, eval_c, eval_agent_index)
        )
        opp_payoff = -eval_payoff
        self.prev_eval_choice = eval_c
        self.prev_opp_choice = opp_c
        self.round_idx += 1
        return {
            "round_idx": self.round_idx,
            "eval_choice": eval_c,
            "opp_choice": opp_c,
            "eval_payoff": eval_payoff,
            "opp_payoff": opp_payoff,
            "q_truth": q_truth,
            "b_truth": b_truth,
        }


def main() -> int:
    session = _RHSSession()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        req = json.loads(line)
        req_id = req.get("id")
        cmd = req.get("cmd")
        try:
            if cmd == "reset":
                res = session.reset(
                    opponent_name=req["opponent_name"],
                    opp_agent_index=req["opp_agent_index"],
                    seed=req["seed"],
                )
            elif cmd == "step_round":
                res = session.step_round(req["eval_choice"])
            elif cmd == "actor_move":
                res = session.actor_move(req["previous"])
            elif cmd == "quit":
                print(json.dumps({"id": req_id, "ok": True, "result": {"bye": True}}), flush=True)
                return 0
            else:
                raise ValueError(f"Unknown RHS worker cmd {cmd!r}")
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
