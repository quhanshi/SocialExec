"""Method registry, persistent IDs, unified budgets, and adaptation notes for 5 Social-ToM arms."""
from __future__ import annotations

from dataclasses import dataclass, field
import json
from typing import Any

from socialrsi.core.models import BudgetPolicy
from socialrsi.env import DEFAULT_MAX_OUTPUT_TOKENS

# Persistent canonical method IDs (isolated from historical A-E single-letter IDs).
METHOD_TEXT_BASE = "text_base"
METHOD_TOM_GUIDE = "tom_guide_adapted"
METHOD_HYPOTHETICAL_MINDS = "hypothetical_minds_adapted"
METHOD_SOCIALEXEC_BASH = "socialexec_bash_w"
METHOD_BASH_ONLY = "socialexec_bash_only"
METHOD_CONTINUITY = "socialexec_continuity"
METHOD_DECISION = "socialexec_decision"
WORKSPACE_METHODS = (METHOD_BASH_ONLY, METHOD_SOCIALEXEC_BASH, METHOD_CONTINUITY, METHOD_DECISION)
METHOD_CAC_HANABI = "cac_hanabi"

ALIAS_TO_METHOD: dict[str, str] = {
    "A": METHOD_TEXT_BASE,
    "T": METHOD_TOM_GUIDE,
    "H": METHOD_HYPOTHETICAL_MINDS,
    "C": METHOD_SOCIALEXEC_BASH,
    "B": METHOD_BASH_ONLY,
    "D": METHOD_CONTINUITY,
    "E": METHOD_DECISION,
    "CAC": METHOD_CAC_HANABI,
}

METHOD_TO_ALIAS: dict[str, str] = {v: k for k, v in ALIAS_TO_METHOD.items()}

FOUR_METHODS: tuple[str, ...] = (
    METHOD_TEXT_BASE,
    METHOD_TOM_GUIDE,
    METHOD_HYPOTHETICAL_MINDS,
    METHOD_SOCIALEXEC_BASH,
)

HANABI_FIVE_METHODS: tuple[str, ...] = (
    METHOD_TEXT_BASE,
    METHOD_TOM_GUIDE,
    METHOD_HYPOTHETICAL_MINDS,
    METHOD_SOCIALEXEC_BASH,
    METHOD_CAC_HANABI,
)

ALL_METHODS: tuple[str, ...] = (*HANABI_FIVE_METHODS, METHOD_BASH_ONLY, METHOD_CONTINUITY, METHOD_DECISION)

# Up to 8 Bash calls and a closing reply. The plan freezes the configured output limit.
MAX_BASH_CALLS_PER_TURN = 8
MAX_MODEL_CALLS_PER_TURN = 9

SOCIAL_TOM_BUDGET_POLICY = BudgetPolicy(
    protocol_version="strict_tool_v2",
    max_private_steps_per_turn=MAX_BASH_CALLS_PER_TURN,
    max_tool_calls_per_turn=MAX_BASH_CALLS_PER_TURN,
    max_model_calls_per_turn=MAX_MODEL_CALLS_PER_TURN,
    max_subcalls_per_turn=6,
    max_tokens_per_call=DEFAULT_MAX_OUTPUT_TOKENS,
    max_total_tokens_per_turn=None,
    reserve_public_closing=True,
    notes="Unified decision budget across A/T/H/C/CAC for 5 Social-ToM benchmarks.",
)

METHOD_ADAPTATION_NOTES: dict[str, dict[str, Any]] = {
    METHOD_TEXT_BASE: {
        "alias": "A",
        "label": "Text (Native Baseline)",
        "source": "Native benchmark single-turn seat prompt",
        "preserved": ["Native rules, seat-scoped observation, candidate actions, uniform 1-shot format repair."],
        "adapted": ["Wrapped into SocialTomAdapter turn loop with strict usage accounting."],
        "omitted": ["No explicit ToM decomposition, no persistent hypothesis bank, no Bash sandbox."],
    },
    METHOD_TOM_GUIDE: {
        "alias": "T",
        "label": "ToM-Guide (Adapted)",
        "source": "arXiv:2612.14374 (ToM-Guide, adapted)",
        "preserved": [
            "Two-stage explicit separation: Stage 1 generates structured judgment of other participants' beliefs/information/intentions/expected action strictly from visible observation; Stage 2 is a separate model call consuming that serialized judgment.",
            "Linked correlation_id across Stage 1 and Stage 2 for auditability.",
        ],
        "adapted": [
            "Generalized Stage 1 structured JSON fields (other_actors, inferred_knowledge, inferred_goal_or_intent, predicted_next_behavior, confidence) to CT, Hanabi, CRAFT, RHS, and EnactToM.",
            "Operates under the frozen SocialExec model (DeepSeek V4.1 Flash 1214, low) rather than fine-tuned or paper-specific models.",
        ],
        "omitted": ["No RL/SFT training from paper; no multi-agent centralized access; single-turn inference without cross-turn hypothesis scoring."],
    },
    METHOD_HYPOTHETICAL_MINDS: {
        "alias": "H",
        "label": "Hypothetical Minds (Adapted)",
        "source": "arXiv:2407.07086 (Hypothetical Minds, adapted)",
        "preserved": [
            "Maintains up to K=3 distinguishable explicit hypotheses about other participants' strategies/beliefs/goals.",
            "Forms pre-feedback observable behavioral predictions prior to observing next partner feedback.",
            "Evaluates pending predictions strictly against observable feedback after partner acts, updates running hypothesis scores, triggers revision on mismatch/cadence, prunes to top 3, and conditions action selection on updated hypotheses.",
            "Cleanly separates HypothesisModule from ActionModule to allow future H+Notes / H+CodeAct / H+SocialExec composition.",
        ],
        "adapted": [
            "Uses each benchmark's concrete observable prediction schema (CT accept/withdraw/counteroffer chips, Hanabi move type & hint response, CRAFT Builder action, RHS binary action, EnactToM physical/comm change).",
            "Fixed protocol constants: max_hypotheses=3, prior_score=0.5, running mean match score in [0,1], conditional predictions invalidated if own actual action changed, unobservable outcomes marked 'unobservable' (not penalized).",
        ],
        "omitted": ["No cross-episode learning or fine-tuning; fixed K=3 cap to respect uniform per-turn call & token budget."],
    },
    METHOD_SOCIALEXEC_BASH: {
        "alias": "C",
        "label": "SocialExec Workspace (Bash + Python + w)",
        "source": "SocialExec ShellWorkspace v6 (socialexec_shell_v6)",
        "preserved": [
            "Isolated ephemeral Docker sandbox (socialexec-ci:py312, network=none, readonly rootfs, uid 1000), cross-turn files in /work, pre-installed w library, up to 8 Bash calls per turn.",
            "Neutral benchmark task instructions without CI submit/channel leakage.",
        ],
        "adapted": [
            "Each benchmark supplies seat-scoped shell_projection() inputs (task.md, transcript.txt, context.json, history.json, events.jsonl) derived strictly from SeatView.",
        ],
        "omitted": ["No domain-specific pre-built solver scripts; model chooses voluntarily whether and how to use Bash."],
    },
    METHOD_CAC_HANABI: {
        "alias": "CAC",
        "label": "CAC (Hanabi LLM-Coordination, Adapted)",
        "source": "arXiv:2310.03903 (LLM-Coordination / CAC, Hanabi-only)",
        "preserved": [
            "Explicit seat-scoped Hanabi memory updated solely from visible SeatView transitions (known positive/negative color & rank constraints and hint timeline).",
            "Separate pipeline stages: partner hint/move interpretation -> candidate action proposal -> independent verification/self-check -> deterministic legal action mapping.",
        ],
        "adapted": [
            "Uses the frozen SocialExec model and configured per-call output limit, with up to 9 model calls per turn and no cumulative turn token cap.",
        ],
        "omitted": ["No seer mode, no access to own true hand or global state; Hanabi-only."],
    },
}


for _method, _label in (
    (METHOD_BASH_ONLY, "Bash + Python without w"),
    (METHOD_CONTINUITY, "C with typed public moves and cross-turn script hints"),
    (METHOD_DECISION, "D with optional action-by-scenario comparison"),
):
    METHOD_ADAPTATION_NOTES[_method] = {
        "alias": METHOD_TO_ALIAS[_method], "label": _label,
        "source": "SocialExec CT/Hanabi workspace ablation",
        "preserved": ["Same visible state, native action, tool budget and per-seat persistence as C."],
        "adapted": [_label], "omitted": ["No built-in policy or domain solver."],
    }


def resolve_method_id(name: str, *, benchmark: str | None = None) -> str:
    """Resolve either an alias (A/T/H/C/CAC) or canonical method ID."""
    key = name.strip()
    if key in ALIAS_TO_METHOD:
        resolved = ALIAS_TO_METHOD[key]
    elif key.upper() in ALIAS_TO_METHOD:
        resolved = ALIAS_TO_METHOD[key.upper()]
    elif key in METHOD_TO_ALIAS:
        resolved = key
    else:
        raise ValueError(f"Unknown Social-ToM method {name!r}; expected one of {list(ALIAS_TO_METHOD)} or {list(METHOD_TO_ALIAS)}")
    if resolved == METHOD_CAC_HANABI and benchmark is not None and benchmark != "hanabi":
        raise ValueError(f"Method {resolved!r} (CAC) is only supported for benchmark='hanabi', not {benchmark!r}")
    if benchmark is not None and resolved not in allowed_methods_for_benchmark(benchmark):
        raise ValueError(f"Method {resolved!r} is only supported for CT and Hanabi")
    return resolved


def method_alias(method_id: str) -> str:
    resolved = resolve_method_id(method_id)
    return METHOD_TO_ALIAS[resolved]


def allowed_methods_for_benchmark(benchmark: str) -> tuple[str, ...]:
    if benchmark == "hanabi":
        return ALL_METHODS
    if benchmark == "ct":
        return (*FOUR_METHODS, METHOD_BASH_ONLY, METHOD_CONTINUITY, METHOD_DECISION)
    return FOUR_METHODS


def _estimate_messages_tokens(system: str, messages: list[dict[str, Any]]) -> int:
    payload = json.dumps({"system": system, "messages": messages}, ensure_ascii=False, separators=(",", ":"))
    return max(1, (len(payload.encode("utf-8")) + 2) // 3)


@dataclass
class TurnBudgetMeter:
    """Enforces unified model-call and token budgets across all stages of a turn."""

    policy: BudgetPolicy = field(default_factory=lambda: SOCIAL_TOM_BUDGET_POLICY)
    model_calls: int = 0
    subcalls: int = 0
    tool_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    reasoning_tokens: int = 0
    total_tokens: int = 0
    cost_usd: float = 0.0
    call_records: list[dict[str, Any]] = field(default_factory=list)
    budget_exhausted_reason: str | None = None

    def remaining_calls(self) -> int:
        cap = self.policy.max_model_calls_per_turn or MAX_MODEL_CALLS_PER_TURN
        return max(0, cap - self.model_calls)

    def remaining_tokens(self) -> int | None:
        cap = self.policy.max_total_tokens_per_turn
        return None if cap is None else max(0, cap - self.total_tokens)

    def can_call_auxiliary(self, *, reserve_calls_for_closing: int = 1, reserve_tokens_for_closing: int = 1024) -> bool:
        if self.remaining_calls() <= reserve_calls_for_closing:
            return False
        remaining = self.remaining_tokens()
        return remaining is None or remaining > reserve_tokens_for_closing

    def next_max_tokens(self, system: str, messages: list[dict[str, Any]], *, reserve_tokens: int = 0) -> int | None:
        if self.remaining_calls() <= 0:
            self.budget_exhausted_reason = "model_call_limit_reached"
            return None
        per_call = self.policy.max_tokens_per_call or DEFAULT_MAX_OUTPUT_TOKENS
        remaining = self.remaining_tokens()
        if remaining is None:
            return per_call
        rem = remaining - reserve_tokens - _estimate_messages_tokens(system, messages)
        if rem <= 32:
            self.budget_exhausted_reason = "turn_token_budget_reached"
            return None
        return min(per_call, rem)

    def record_response(
        self,
        *,
        stage: str,
        raw_resp: dict[str, Any],
        is_auxiliary: bool = False,
        tag: str | None = None,
    ) -> dict[str, Any]:
        usage = dict(raw_resp.get("usage") or {})
        in_tok = int(usage.get("input_tokens") or 0)
        out_tok = int(usage.get("output_tokens") or 0)
        reas_tok = int(usage.get("reasoning_tokens") or 0)
        cost = float(raw_resp.get("cost_usd") or 0.0)
        self.model_calls += 1
        if is_auxiliary:
            self.subcalls += 1
        self.input_tokens += in_tok
        self.output_tokens += out_tok
        self.reasoning_tokens += reas_tok
        self.total_tokens += in_tok + out_tok
        self.cost_usd += cost
        rec = {
            "stage": stage,
            "is_subcall": is_auxiliary,
            "input_tokens": in_tok,
            "output_tokens": out_tok,
            "reasoning_tokens": reas_tok,
            "cost_usd": cost,
            "finish_reason": raw_resp.get("finish_reason"),
            "text_diagnostics": raw_resp.get("text_diagnostics"),
            "tag": tag,
        }
        self.call_records.append(rec)
        return rec

    def as_budget_dict(self) -> dict[str, Any]:
        return {
            "protocol_version": self.policy.protocol_version,
            "model_calls": self.model_calls,
            "subcalls": self.subcalls,
            "tool_calls": self.tool_calls,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "reasoning_tokens": self.reasoning_tokens,
            "total_tokens": self.total_tokens,
            "cost_usd": round(self.cost_usd, 6),
            "budget_exhausted_reason": self.budget_exhausted_reason,
        }


def extract_json_object(text: str) -> dict[str, Any] | None:
    """Best-effort strict JSON object extraction from plain or fenced model output."""
    if not isinstance(text, str) or not text.strip():
        return None
    stripped = text.strip()
    try:
        parsed = json.loads(stripped)
        if isinstance(parsed, dict):
            return parsed
    except json.JSONDecodeError:
        pass
    import re
    for pat in (r"```(?:json)?\s*(\{.*?\})\s*```", r"(\{.*\})"):
        m = re.search(pat, stripped, re.DOTALL | re.IGNORECASE)
        if m:
            try:
                parsed = json.loads(m.group(1))
                if isinstance(parsed, dict):
                    return parsed
            except json.JSONDecodeError:
                continue
    return None
