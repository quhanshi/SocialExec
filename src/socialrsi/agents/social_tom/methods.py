"""Method registry, persistent IDs, unified budgets, and adaptation notes for Social-ToM."""
from __future__ import annotations

from dataclasses import dataclass, field
import json
from typing import Any

from socialrsi.core.models import BudgetPolicy
from socialrsi.env import DEFAULT_MAX_OUTPUT_TOKENS
from .baseline_specs import BASELINES

# Persistent canonical method IDs (isolated from historical A-E single-letter IDs).
METHOD_TEXT_BASE = "text_base"
METHOD_TOM_GUIDE = "tom_guide_adapted"
METHOD_HYPOTHETICAL_MINDS = "hypothetical_minds_adapted"
METHOD_SOCIALEXEC_BASH = "socialexec_bash_w"
METHOD_SOCIALEXEC = "socialexec"
METHOD_DOMAIN_TOOLS = "domain_tools"
METHOD_SOCIALEXEC_DOMAIN = "socialexec_domain"
SOCIALEXEC_CONTROLS = (METHOD_TEXT_BASE, METHOD_DOMAIN_TOOLS, METHOD_SOCIALEXEC, METHOD_SOCIALEXEC_DOMAIN)
METHOD_SOCIALEXEC_V2 = "socialexec_v2"
METHOD_SOCIALEXEC_V2_DOMAIN = "socialexec_v2_domain"
V2_OPTIONS = {
    METHOD_SOCIALEXEC_V2: dict(show_feedback=True, compact_receipts=True),
    METHOD_SOCIALEXEC_V2_DOMAIN: dict(show_feedback=True, compact_receipts=True),
    "socialexec_v2_feedback": dict(show_feedback=True, compact_receipts=False),
    "socialexec_v2_compact": dict(show_feedback=False, compact_receipts=True),
}
METHOD_SOCIALEXEC_V3 = "socialexec_v3"
METHOD_SOCIALEXEC_V3_DOMAIN = "socialexec_v3_domain"
METHOD_SOCIALEXEC_V4 = "socialexec_v4"
METHOD_SOCIALEXEC_V4_DOMAIN = "socialexec_v4_domain"
METHOD_SOCIALEXEC_V42 = "socialexec_v42"
METHOD_SOCIALEXEC_V43 = "socialexec_v43"
METHOD_SOCIALEXEC_V44 = "socialexec_v44"
METHOD_SOCIALEXEC_V45 = "socialexec_v45"
METHOD_SOCIALEXEC_V46 = "socialexec_v46"
COMPARISON_METHODS = (METHOD_SOCIALEXEC_V45, METHOD_SOCIALEXEC_V46)
REUSE_METHODS = (METHOD_SOCIALEXEC_V44, *COMPARISON_METHODS)
LEAN_METHODS = (METHOD_SOCIALEXEC_V43, *REUSE_METHODS)
PARALLEL_METHODS = (METHOD_SOCIALEXEC_V42, *LEAN_METHODS)
V4_METHODS = (METHOD_SOCIALEXEC_V4, METHOD_SOCIALEXEC_V4_DOMAIN, *PARALLEL_METHODS)
FEEDBACK_OPTIONS = {
    **V2_OPTIONS,
    METHOD_SOCIALEXEC_V3: dict(show_feedback=True, compact_receipts=True, compare_forecasts=True),
    METHOD_SOCIALEXEC_V3_DOMAIN: dict(show_feedback=True, compact_receipts=True, compare_forecasts=True),
    **{m: dict(show_feedback=True, compact_receipts=True, compare_forecasts=True, bind_rules=True,
               **({"parallel_rules": True} if m in PARALLEL_METHODS else {}),
               **({"lean_rules": True} if m in LEAN_METHODS else {}),
               **({"reuse_first": True} if m in REUSE_METHODS else {}),
               **({"compare_actions": True, "reply_stress": True} if m in COMPARISON_METHODS else {}),
               **({"ct_offers": True, "ct_reply_guide": True, "ct_call_guide": True, "adjustable_preview": True}
                  if m == METHOD_SOCIALEXEC_V46 else {}))
       for m in V4_METHODS},
}
DOMAIN_METHODS = (METHOD_DOMAIN_TOOLS, METHOD_SOCIALEXEC_DOMAIN, METHOD_SOCIALEXEC_V2_DOMAIN,
                  METHOD_SOCIALEXEC_V3_DOMAIN, METHOD_SOCIALEXEC_V4_DOMAIN)
UNIFIED_METHODS = (METHOD_SOCIALEXEC, METHOD_SOCIALEXEC_DOMAIN, *FEEDBACK_OPTIONS)
METHOD_COMPACT = "socialexec_compact"
METHOD_WORK_STATE = "socialexec_work_state"
METHOD_RESPONSE_TEXT = "response_text"
METHOD_RESPONSE = "socialexec_response"
METHOD_POLICY = "socialexec_policy"
METHOD_TRIALS = "socialexec_trials"
METHOD_TRIAL_POLICY = "socialexec_trial_policy"
METHOD_REVIEW = "socialexec_review_policy"
REVIEW_INTERVAL = 8
METHOD_FORECAST_TEXT = "forecast_text"
METHOD_FORECAST_POLICY = "socialexec_forecast_policy"
FORECAST_METHODS = (METHOD_FORECAST_TEXT, METHOD_FORECAST_POLICY)
TEXT_VARIANTS = (METHOD_RESPONSE_TEXT, METHOD_FORECAST_TEXT)
TRIAL_METHODS = (METHOD_TRIALS, METHOD_TRIAL_POLICY, METHOD_FORECAST_POLICY, METHOD_REVIEW)
POLICY_METHODS = (METHOD_POLICY, METHOD_TRIAL_POLICY, METHOD_FORECAST_POLICY, METHOD_REVIEW)
RESPONSE_METHODS = (*TEXT_VARIANTS, METHOD_RESPONSE, METHOD_POLICY, *TRIAL_METHODS)
COMPACT_METHODS = (METHOD_COMPACT, METHOD_WORK_STATE, METHOD_RESPONSE, METHOD_POLICY, *TRIAL_METHODS)
RESPONSE_CUE = (
    "Use the visible history to test a simple rule for how the other player acts. "
    "Check the timing and look for counterexamples. Compare your likely outcome under that rule "
    "with a safer alternative, including what you lose if the other player responds differently. "
    "Keep using a reliable pattern while the evidence supports it."
)
METHOD_BASH_ONLY = "socialexec_bash_only"
METHOD_CONTINUITY = "socialexec_continuity"
METHOD_DECISION = "socialexec_decision"
METHOD_EXECUTE = "socialexec_execute"
METHOD_THINK_ONCE = "socialexec_think_once"
METHOD_PREPARE = "socialexec_prepare"
METHOD_BATCH = "socialexec_batch"
METHOD_BATCH_8K = "socialexec_batch_8k"
METHOD_BATCH_16K = "socialexec_batch_16k"
METHOD_POOL = "socialexec_pool"
METHOD_COMPUTED = "socialexec_computed"
SOFT_OUTPUT_TARGETS = {METHOD_BATCH_8K: 8000, METHOD_BATCH_16K: 16000}
BATCH_METHODS = (METHOD_BATCH, *SOFT_OUTPUT_TARGETS)
EXECUTION_METHODS = (METHOD_EXECUTE, *BATCH_METHODS, METHOD_POOL, METHOD_COMPUTED, METHOD_THINK_ONCE)
WORKSPACE_METHODS = (METHOD_BASH_ONLY, METHOD_SOCIALEXEC_BASH, *COMPACT_METHODS, METHOD_CONTINUITY, METHOD_DECISION,
                     *EXECUTION_METHODS, METHOD_PREPARE, *UNIFIED_METHODS)
METHOD_CAC_HANABI = "cac_hanabi"

ALIAS_TO_METHOD: dict[str, str] = {
    "A": METHOD_TEXT_BASE,
    "T": METHOD_TOM_GUIDE,
    "H": METHOD_HYPOTHETICAL_MINDS,
    "C": METHOD_SOCIALEXEC_BASH,
    "SocialExec": METHOD_SOCIALEXEC,
    "DomainTools": METHOD_DOMAIN_TOOLS,
    "SocialExec+Domain": METHOD_SOCIALEXEC_DOMAIN,
    "SocialExecV2": METHOD_SOCIALEXEC_V2,
    "SocialExecV2+Domain": METHOD_SOCIALEXEC_V2_DOMAIN,
    "SocialExecV3": METHOD_SOCIALEXEC_V3,
    "SocialExecV3+Domain": METHOD_SOCIALEXEC_V3_DOMAIN,
    "SocialExecV4": METHOD_SOCIALEXEC_V4,
    "SocialExecV4+Domain": METHOD_SOCIALEXEC_V4_DOMAIN,
    "SocialExecV4.2": METHOD_SOCIALEXEC_V42,
    "SocialExecV4.3": METHOD_SOCIALEXEC_V43,
    "SocialExecV4.4": METHOD_SOCIALEXEC_V44,
    "SocialExecV4.5": METHOD_SOCIALEXEC_V45,
    "SocialExecV4.6": METHOD_SOCIALEXEC_V46,
    "SocialExec+Feedback": "socialexec_v2_feedback",
    "SocialExec+Compact": "socialexec_v2_compact",
    "C1": METHOD_COMPACT,
    "C2": METHOD_WORK_STATE,
    "S0": METHOD_RESPONSE_TEXT,
    "S1": METHOD_RESPONSE,
    "S2": METHOD_POLICY,
    "S3": METHOD_TRIALS,
    "S4": METHOD_TRIAL_POLICY,
    "S5": METHOD_FORECAST_TEXT,
    "S6": METHOD_FORECAST_POLICY,
    "S8": METHOD_REVIEW,
    "B": METHOD_BASH_ONLY,
    "D": METHOD_CONTINUITY,
    "E": METHOD_DECISION,
    "F": METHOD_EXECUTE,
    "F1": METHOD_BATCH,
    "F2": METHOD_BATCH_8K,
    "F3": METHOD_BATCH_16K,
    "F4": METHOD_POOL,
    "F5": METHOD_COMPUTED,
    "G": METHOD_THINK_ONCE,
    "P": METHOD_PREPARE,
    "CAC": METHOD_CAC_HANABI,
    **{spec.alias: method for method, spec in BASELINES.items()},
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

_OPTIONAL_METHODS = (*TEXT_VARIANTS, *(m for m in WORKSPACE_METHODS if m not in FOUR_METHODS), METHOD_DOMAIN_TOOLS)
ALL_METHODS: tuple[str, ...] = (*HANABI_FIVE_METHODS, *_OPTIONAL_METHODS, *BASELINES)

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
    (METHOD_RESPONSE, "C1 plus the shared response comparison cue"),
    (METHOD_POLICY, "S1 plus voluntary delegation to a seat-local Python policy with abstention"),
    (METHOD_TRIALS, "S1 with earlier seat inputs paired with subsequent public moves"),
    (METHOD_TRIAL_POLICY, "S3 with an optional Python policy that can return evidence or act"),
    (METHOD_FORECAST_POLICY, "S4 with a private, one-decision forecast in the final action response"),
    (METHOD_REVIEW, f"S4 with a private review after {REVIEW_INTERVAL} consecutive automatic plays"),
    (METHOD_COMPACT, "C with concise optional Bash instructions and visible context keys"),
    (METHOD_WORK_STATE, "C1 with bounded private file, script and note reminders across decisions"),
    (METHOD_BASH_ONLY, "Bash + Python without w"),
    (METHOD_CONTINUITY, "C with typed public moves and cross-turn script hints"),
    (METHOD_DECISION, "D with optional action-by-scenario comparison"),
    (METHOD_EXECUTE, "E with direct program submission and fresh-state script guidance"),
    (METHOD_BATCH, "F with guidance to combine related computations into one program"),
    (METHOD_BATCH_8K, "F1 with an advisory 8000 output tokens per decision"),
    (METHOD_BATCH_16K, "F1 with an advisory 16000 output tokens per decision"),
    (METHOD_POOL, "F plus bounded allocations and exact finite-pool marginals"),
    (METHOD_COMPUTED, "F with guidance to submit the action selected by the computation"),
    (METHOD_THINK_ONCE, "F with DeepSeek thinking disabled after the first tool request"),
    (METHOD_PREPARE, "One non-thinking preparation batch with optional Bash, then one reasoning decision"),
):
    METHOD_ADAPTATION_NOTES[_method] = {
        "alias": METHOD_TO_ALIAS[_method], "label": _label,
        "source": ("SocialExec RHS/CT/Hanabi workspace ablation" if _method in COMPACT_METHODS
                   else "SocialExec CT/Hanabi workspace ablation"),
        "preserved": ["Same visible state, native action, tool budget and per-seat persistence as C."],
        "adapted": [_label], "omitted": ["No built-in policy or domain solver."],
    }

METHOD_ADAPTATION_NOTES[METHOD_SOCIALEXEC] = {
    "alias": METHOD_TO_ALIAS[METHOD_SOCIALEXEC],
    "label": "SocialExec",
    "source": "Unified seat workspace, v1",
    "preserved": ["Native action, seat visibility, private Docker sandbox and shared tool budget."],
    "adapted": ["One Bash tool, typed history, private notes and optional pre-turn evidence from auto.py."],
    "omitted": ["No action delegation, domain solver or response cue."],
}

for _method in DOMAIN_METHODS:
    METHOD_ADAPTATION_NOTES[_method] = {
        "alias": METHOD_TO_ALIAS[_method],
        "label": "Domain Tools" if _method == METHOD_DOMAIN_TOOLS else "SocialExec + Domain",
        "source": "Bounded queries over native seat projections",
        "preserved": ["Same observation, shared tool budget, model submits the final action."],
        "adapted": ["Domain queries only." if _method == METHOD_DOMAIN_TOOLS
                    else "Same domain queries and unified Bash workspace."],
        "omitted": ["No strategy, opponent type or automatic action."],
    }

for _method, _options in FEEDBACK_OPTIONS.items():
    METHOD_ADAPTATION_NOTES[_method] = {
        **METHOD_ADAPTATION_NOTES[METHOD_SOCIALEXEC_DOMAIN if _method in DOMAIN_METHODS else METHOD_SOCIALEXEC],
        "alias": METHOD_TO_ALIAS[_method], "label": METHOD_TO_ALIAS[_method],
        "source": ("SocialExec v4.6 with CT domain evidence" if _method == METHOD_SOCIALEXEC_V46 else
                   "SocialExec v4.5" if _method == METHOD_SOCIALEXEC_V45 else
                   "SocialExec v4.4" if _method == METHOD_SOCIALEXEC_V44 else
                   "SocialExec v4.3" if _method == METHOD_SOCIALEXEC_V43 else
                   "SocialExec v4.2" if _method == METHOD_SOCIALEXEC_V42 else
                   "SocialExec v4" if _method in V4_METHODS else
                   "SocialExec v3" if _options.get("compare_forecasts") else "SocialExec v2"), **_options,
    }

METHOD_ADAPTATION_NOTES[METHOD_SOCIALEXEC_V46]["adapted"] = [
    "CT only. Visible allocations, own net scores and prior counters are computed before model inference.",
    "Comparison receipts use native deterministic outcome scores. The model supplies beliefs and submits actions.",
]

METHOD_ADAPTATION_NOTES[METHOD_RESPONSE_TEXT] = {
    **METHOD_ADAPTATION_NOTES[METHOD_TEXT_BASE], "alias": "S0", "label": "A plus response comparison",
    "adapted": ["Shared response comparison cue, no tools or new observations."],
}
METHOD_ADAPTATION_NOTES[METHOD_FORECAST_TEXT] = {
    **METHOD_ADAPTATION_NOTES[METHOD_RESPONSE_TEXT], "alias": "S5",
    "label": "S0 with a private, one-decision forecast in the final action response",
    "adapted": ["Shared response cue and one private forecast. No tools or new observations."],
}
FORECAST_LIMIT = 240
FORECAST_CUE = (
    'In your final action JSON, add a private "_next" string with one testable prediction of the '
    'other player’s next observable move and what would contradict your rule. '
    f'Up to {FORECAST_LIMIT} characters. This field is removed before play. Only you see it next turn. '
    'Check it against what happened and revise if needed. No explanation.'
)
for _method in FORECAST_METHODS:
    METHOD_ADAPTATION_NOTES[_method]["forecast_cue"] = FORECAST_CUE
for _method in RESPONSE_METHODS:
    METHOD_ADAPTATION_NOTES[_method]["response_cue"] = RESPONSE_CUE


for _method, _spec in BASELINES.items():
    METHOD_ADAPTATION_NOTES[_method] = {
        "alias": _spec.alias, "label": _spec.alias, "source": _spec.source,
        "adapted": [_spec.mechanism], "uses_model_during_play": bool(_spec.calls),
    }

_BASELINE_NAMES = {n.casefold(): k for k, s in BASELINES.items() for n in (k, s.alias)}


def resolve_method_id(name: str, *, benchmark: str | None = None) -> str:
    """Resolve an arm alias or canonical method ID."""
    key = name.strip()
    if key.casefold() in _BASELINE_NAMES:
        resolved = _BASELINE_NAMES[key.casefold()]
        if benchmark is not None and benchmark not in BASELINES[resolved].tasks:
            raise ValueError(f"{name!r} is only supported for {', '.join(BASELINES[resolved].tasks)}")
        return resolved
    if key.lower() == METHOD_SOCIALEXEC:
        resolved = METHOD_SOCIALEXEC
    elif key in ALIAS_TO_METHOD:
        resolved = ALIAS_TO_METHOD[key]
    elif key.upper() in ALIAS_TO_METHOD:
        resolved = ALIAS_TO_METHOD[key.upper()]
    elif key in METHOD_TO_ALIAS:
        resolved = key
    else:
        raise ValueError(f"Unknown Social-ToM method {name!r}; expected one of {list(ALIAS_TO_METHOD)} or {list(METHOD_TO_ALIAS)}")
    if resolved == METHOD_CAC_HANABI and benchmark is not None and benchmark != "hanabi":
        raise ValueError(f"Method {resolved!r} (CAC) is only supported for benchmark='hanabi', not {benchmark!r}")
    if resolved == METHOD_SOCIALEXEC_V46 and benchmark not in (None, "ct"):
        raise ValueError("SocialExecV4.6 uses CT-specific evidence and requires benchmark='ct'")
    if benchmark is not None and resolved not in allowed_methods_for_benchmark(benchmark):
        supported = "RHS, CT and Hanabi" if resolved in allowed_methods_for_benchmark("rhs") else "CT and Hanabi"
        raise ValueError(f"Method {resolved!r} is only supported for {supported}")
    return resolved


def method_alias(method_id: str) -> str:
    resolved = resolve_method_id(method_id)
    return METHOD_TO_ALIAS[resolved]


def allowed_methods_for_benchmark(benchmark: str) -> tuple[str, ...]:
    extra = tuple(m for m, s in BASELINES.items() if benchmark in s.tasks)
    if benchmark == "hanabi":
        return tuple(m for m in (*HANABI_FIVE_METHODS, *_OPTIONAL_METHODS, *extra)
                     if m != METHOD_SOCIALEXEC_V46)
    if benchmark == "ct":
        return (*FOUR_METHODS, *_OPTIONAL_METHODS, *extra)
    if benchmark == "rhs":
        return tuple(m for m in (*FOUR_METHODS, *UNIFIED_METHODS, *TEXT_VARIANTS, *COMPACT_METHODS,
                                 METHOD_DOMAIN_TOOLS, *extra) if m != METHOD_SOCIALEXEC_V46)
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
