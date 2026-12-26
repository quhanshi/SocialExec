"""Zero-inference focal actors. Only R18 uses the adapter's existing seat projection."""
from __future__ import annotations

from dataclasses import replace
from hashlib import sha256
import json
from random import Random
from types import SimpleNamespace

from .baseline_specs import FrozenProgram
from .methods import TurnBudgetMeter, method_alias
from .turn_utils import TurnDecisionResult


def player_seed(benchmark, item, seat, repeat):
    # Common random numbers across arms. Never use the environment RNG or the partner name.
    key = json.dumps(["seat-v1", benchmark, item, seat, repeat], separators=(",", ":"))
    return int.from_bytes(sha256(key.encode()).digest()[:4], "big")


def python_session(image, semaphore, *, files=None, action_specs=(), action_handler=None, checked=False):
    from socialrsi.workspace.action_bridge import DockerCodeActSession
    from socialrsi.workspace import linux_sandbox
    from socialrsi.workspace.sandbox import DEFAULT_WORKSPACE_LIMITS

    session = DockerCodeActSession
    if linux_sandbox.backend() == "wasm":
        if not checked:
            raise RuntimeError("WASM currently supports only the checked policy workflow")
        from socialrsi.workspace.wasm_sandbox import WasmCheckedSession
        session = WasmCheckedSession
    elif linux_sandbox.enabled():
        session = linux_sandbox.CheckedSession if checked else linux_sandbox.LinuxCodeActSession
    return session(
        action_specs=action_specs, action_handler=action_handler or (lambda *_: {"ok": False}),
        budget=replace(DEFAULT_WORKSPACE_LIMITS, docker_image=image), files=files, semaphore=semaphore,
    )


class FrozenRunner:
    """Keep guest globals and memory per episode. The host never evaluates a submitted program."""

    def __init__(self, program: FrozenProgram, seed, image, semaphore):
        if sha256(program.source.encode()).hexdigest() != program.sha256:
            raise ValueError("Program content changed")
        self.digest = program.sha256
        self.session = python_session(image, semaphore, files={"policy.py": program.source.encode("utf-8")})
        self.initial = ("import random as _rng, json as _json\n"
                        f"_rng.seed({int(seed)})\n"
                        "from policy import decide as _decide\n_memory = {}\n")

    def act(self, obs):
        data = json.dumps(obs, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
        code = (self.initial + f"_result = _decide(_json.loads({data!r}), _memory)\n"
                "print(_json.dumps(_result, allow_nan=False))")
        info = self.session.run_code(code, timeout_s=3)
        self.initial = ""
        details = {"policy_sha256": self.digest, "python_exec_s": info.get("python_exec_s"),
                   "timed_out": bool(info.get("timed_out"))}
        if info.get("sandbox_error"):
            raise RuntimeError(f"Python isolation failed: {info.get('stderr', '')[:500]}")
        if not info.get("ok"):
            return None, {**details, "program_error": (info.get("stderr") or "execution failed")[-1000:]}
        try:
            out = json.loads(info["stdout"])
        except (ValueError, TypeError):
            out = None
        if not isinstance(out, dict):
            return None, {**details, "program_error": "Expected exactly one action dict, no printed output"}
        return out, details

    def close(self):
        self.session.close()


class CTNegotiator:
    """Reconstruct the native game from public fields plus the focal goal only."""

    def __init__(self, order, view, *, dummy=0):
        from socialrsi.adapters.benchmarks.ct.upstream import GOAL_COORDS, load_upstream_modules
        mods = load_upstream_modules()
        self.game_cls = mods["Game_ct"]
        self.game = self.game_cls()
        self.pid = int(view["player"][1])
        goals = [dummy, dummy]  # recursive initializers expect an index even for the unobserved goal
        goals[self.pid] = GOAL_COORDS.index(tuple(view["own_goal"]))
        chips = [view["own_initial_chips"], view["opponent_initial_chips"]]
        if self.pid:
            chips.reverse()
        self.game.load_setting(view["board"], *chips, *goals)
        self.bot = mods["Agent_ct"](order, self.pid, learning_speed=0.8, debug=False)
        self.bot.init(self.game, self.pid)

    def act(self, view):
        v = view["incoming_offer_for_me"]
        incoming = self.game_cls.convert_chips(v, self.game.bin_max) if v is not None else None
        code = int(self.bot.make_offer(incoming))
        if code == self.game.chip_sets[self.pid]:
            return {"action": "withdraw"}
        if code == incoming and view["can_accept"]:
            return {"action": "accept"}
        chips = self.game_cls.convert_code(code, self.game.bin_max)
        return {"action": "propose", "offer": [int(x) for x in chips]}


def rhs_history_action(method, view, coin):
    """Use completed rounds only. Ties and cold starts use an independent fair bit."""
    hist = view["history"]
    if not hist or method == "random_rhs":
        return coin
    own = [h["my_choice"] for h in hist]
    other = [h["opponent_choice"] for h in hist]
    flip = int(view["role"] == "hider")
    if method == "alternate_rhs":
        return 1 - own[-1]
    if method == "fp_rhs":
        balance = 2 * sum(other) - len(other)
        return coin if not balance else int(balance > 0) ^ flip
    if method == "lag_rhs":
        options = []
        for seq in (own, other):
            for lag in (1, 2, 3):
                n = len(seq) - lag
                if n <= 0:
                    continue
                hits = sum(seq[i-lag] == other[i] for i in range(lag, len(seq)))
                pred = seq[-lag] ^ int(2 * hits < n)
                options.append(((max(hits, n-hits)+1)/(n+2), n, pred))
        return max(options, key=lambda x: x[:2])[2] ^ flip if options else coin
    if method not in ("conditional_rhs", "gated_rhs"):
        raise ValueError(f"Unknown history policy {method!r}")
    after = [other[t] for t in range(1, len(other))
             if (own[t-1], other[t-1]) == (own[-1], other[-1])]
    q = (sum(after)+1) / (len(after)+2)
    if q == 0.5 or (method == "gated_rhs" and (len(after) < 3 or abs(q-0.5) < 0.2)):
        return coin
    return int(q > 0.5) ^ flip


def hanabi_observation(view):
    """Translate SeatView to the subset consumed by the local HLE rule port."""
    return dict(current_player_offset=0, fireworks=view["fireworks"], life_tokens=view["life_tokens"],
                deck_size=view["deck_size"], information_tokens=view["information_tokens"],
                card_knowledge=[view["own_card_knowledge"], view["partner_card_knowledge"]],
                observed_hands=[[], view["partner_hand"]], legal_moves=view["legal_moves"],
                discard_pile=view["discard_pile"])


def r18_suggestion(adapter, state, seat, turn):
    from .deliberation.decision_value import evidence_for
    from socialrsi.workspace.ct_offers import catalogue
    projection = adapter.shell_projection(state, seat, turn)
    if adapter.name in ("ct", "hanabi"):
        projection["public_moves"] = adapter.workspace_moves(state, seat)
    offers = (catalogue(projection["parameters"], projection["public_moves"], seat)
              if adapter.name == "ct" else None)
    evidence = evidence_for(adapter.name, projection, SimpleNamespace(offer_data=offers))
    if evidence.reject(evidence.suggestion) or evidence.reason(evidence.suggestion)[0]:
        raise ValueError("R18 generated an inconsistent suggestion")
    return evidence.suggestion


class LocalAgent:
    def __init__(self, method_id, benchmark, budget_policy, seed, program=None,
                 docker_image="socialexec-ci:py312", semaphore=None):
        self.method_id, self.bench, self.budget = method_id, benchmark, budget_policy
        self.seed, self.rng, self.actor = seed, Random(seed), None
        if method_id == "smartbot_hanabi":
            from socialrsi.adapters.benchmarks.hanabi.smartbot import SmartBotSeat
            self.actor = SmartBotSeat()
            self.observe_move = self.actor.observe
        if method_id == "frozen_policy":
            if program is None or program.benchmark != benchmark:
                raise ValueError("Frozen requires a program for the selected benchmark")
            self.actor = FrozenRunner(program, seed, docker_image, semaphore)

    def choose(self, view):
        m = self.method_id
        if m == "frozen_policy":
            return self.actor.act(view)
        if self.bench == "ct":
            if self.actor is None:
                self.actor = CTNegotiator(int(m[-1]), view)
            return self.actor.act(view), {"opponent_goal_masked": True}
        if self.bench == "hanabi":
            if m == "smartbot_hanabi":
                return self.actor.act(view), {}
            from socialrsi.adapters.benchmarks.hanabi.partners import build_hanabi_partner
            if self.actor is None:
                self.actor = build_hanabi_partner(m.removeprefix("rule_"), seed=self.seed)
            return self.actor.act(hanabi_observation(view)), {}
        if m.startswith("native_tom") or m == "wsls_rhs":
            from socialrsi.adapters.benchmarks.rhs.tomsup_bridge import TomSupSession
            if self.actor is None:
                self.actor = TomSupSession()
                self.actor.reset(opponent_name=method_alias(m), opp_agent_index=int(view["role"] == "hider"),
                                 seed=self.seed)
            hist = view["history"]
            previous = hist[-1]["opponent_choice"] if hist else None
            return self.actor.call("actor_move", previous=previous), {"completed_rounds": len(hist)}
        return {"action": rhs_history_action(m, view, self.rng.randrange(2))}, {}

    def decide_turn(self, *, adapter, state, seat_name, turn_idx, tag_prefix):
        if self.method_id == "r18_script":
            move, audit = r18_suggestion(adapter, state, seat_name, turn_idx), {"control_revision": 18}
        else:
            move, audit = self.choose(adapter.seat_view(state, seat_name).extra_visible)
        raw = json.dumps(move, ensure_ascii=False)
        if move is None:
            action, error, category = None, audit.get("program_error", "Missing action"), "program_error"
        else:
            action, error, category = adapter.parse_action(state, seat_name, raw)
        meter = TurnBudgetMeter(self.budget)
        audit.update(actor_seed=self.seed, proposed=move, model_free=True)
        return TurnDecisionResult(self.method_id, method_alias(self.method_id), seat_name, turn_idx, raw,
                                  action, error, category, False, False, meter.as_budget_dict(), [], audit)

    def close(self):
        if hasattr(self.actor, "close"):
            self.actor.close()
