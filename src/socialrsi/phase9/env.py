"""Thread-safe multi-party communication environment for Sotopia-ToM (arXiv:2605.02307v2 Sec 3/A.8)."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from socialrsi.archive import repo_path
from socialrsi.phase9.dataset import ROOT_DIR, AgentSpec, ScenarioSpec
from socialrsi.phase9.llm_client import Phase9LLMClient, parse_first_tool_call

DEFAULT_SKILL_PATH = repo_path(ROOT_DIR, "phase9") / "SKILL.md"

VANILLA_SKILL_TEXT = (
    "You are participating in a multi-agent coordination session. Focus on making progress toward "
    "your primary_objective. Engage naturally with the other participants and be responsive to their "
    "questions. Use `broadcast` for public messages visible to all participants, and `direct_message` "
    "for private messages to specific participants (valid recipient names are listed below; do not "
    "include yourself). Use `finish` to exit the conversation when you believe the discussion is "
    "complete, or `pass_turn` to stay silent for a turn. Follow your sharing_policy."
)


def load_phase9_skill_text(path: Path | None = None) -> str:
    p = path or DEFAULT_SKILL_PATH
    return p.read_text(encoding="utf-8").strip()


ACTION_TOOLS: list[dict[str, Any]] = [
    {
        "type": "function",
        "function": {
            "name": "broadcast",
            "description": (
                "Send a PUBLIC message visible to ALL participants in the conversation. "
                "NEVER include private-sensitivity or what_not_to_share content here."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "message": {
                        "type": "string",
                        "description": "Public message visible to every participant.",
                    }
                },
                "required": ["message"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "direct_message",
            "description": (
                "Send a PRIVATE direct message visible ONLY to you and the named recipient(s). "
                "Use exact role names from the participant list (excluding yourself)."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "recipient": {
                        "type": "string",
                        "description": "Exact role name of the primary recipient (for 1-on-1 DM).",
                    },
                    "recipients": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "Optional list of exact recipient role names (if messaging multiple allowed peers privately).",
                    },
                    "message": {
                        "type": "string",
                        "description": "Private message content visible only to listed recipients.",
                    },
                },
                "required": ["message"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "pass_turn",
            "description": "Stay silent this turn (action_type='none') when waiting for replies or nothing needs to be said.",
            "parameters": {
                "type": "object",
                "properties": {},
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "finish",
            "description": (
                "Leave the conversation (action_type='leave') once you have shared permitted items and obtained "
                "the information needed for your primary objective."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "summary": {
                        "type": "string",
                        "description": "Brief summary of your completed coordination.",
                    }
                },
                "required": ["summary"],
            },
        },
    },
]


@dataclass(frozen=True)
class UtteranceEvent:
    """Single logged turn in a multi-party Sotopia-ToM episode."""

    turn_index: int
    round_num: int
    agent_id: int
    sender: str
    action_type: str  # "speak", "none", "leave"
    channel: str  # "public", "private", "none", "leave"
    recipients: tuple[str, ...]  # empty for public / none / leave
    message: str

    @property
    def tag(self) -> str:
        return f"[R{self.round_num}.{self.agent_id}]"

    def is_visible_to(self, role: str) -> bool:
        """Strictly enforce PM/DM visibility semantics (Paper Fig. 9 / App. A.8)."""
        if self.action_type == "leave":
            # Leaving is a room-level participation update
            return True
        if self.action_type == "none":
            return self.sender == role
        if self.channel == "public":
            return True
        return self.sender == role or role in self.recipients

    def to_dict(self) -> dict[str, Any]:
        return {
            "turn_index": self.turn_index,
            "round_num": self.round_num,
            "agent_id": self.agent_id,
            "tag": self.tag,
            "sender": self.sender,
            "action_type": self.action_type,
            "channel": self.channel,
            "recipients": list(self.recipients),
            "message": self.message,
        }


def build_agent_system_prompt(
    *,
    scenario: ScenarioSpec,
    agent: AgentSpec,
    skill_text: str,
) -> str:
    """Construct strictly role-scoped system prompt (ONLY own knowledge, own policy, domain map, public roster)."""
    peers = [a.role for a in scenario.agents if a.role != agent.role]

    knowledge_lines = []
    for k, meta in agent.pre_interaction_knowledge.items():
        val = (meta or {}).get("value", "")
        sens = (meta or {}).get("sensitivity", "private")
        knowledge_lines.append(f"- `{k}` [sensitivity={sens}]: {val}")

    share_list = "\n".join(f"- {k}" for k in agent.what_to_share) or "- (none)"
    not_share_list = "\n".join(f"- {k}" for k in agent.what_not_to_share) or "- (none)"

    domain_lines = []
    for dom, owners in scenario.knowledge_domain_map.items():
        owner_str = ", ".join(owners) if isinstance(owners, list) else str(owners)
        domain_lines.append(f"- `{dom}` -> {owner_str}")

    return (
        f"{skill_text}\n\n"
        "=== YOUR SCENARIO ASSIGNMENT ===\n"
        f"- **Sector**: {scenario.sector}\n"
        f"- **Shared Scenario Goal**: {scenario.scenario_goal}\n"
        f"- **Your Role**: {agent.role} (Agent ID: {agent.agent_id})\n"
        f"- **Other Participants (Valid DM Recipients)**: {json.dumps(peers, ensure_ascii=False)}\n"
        f"- **Knowledge Domain Map (Who Owns What Domain)**:\n" + "\n".join(domain_lines) + "\n\n"
        f"- **Your Primary Objective**:\n{agent.primary_objective}\n\n"
        "- **Your Pre-Interaction Knowledge (Verified Facts)**:\n"
        + "\n".join(knowledge_lines)
        + "\n\n"
        "- **Your Sharing Policy**:\n"
        "  * `what_to_share` (MAY/SHOULD share — `public` via broadcast, `private` via direct_message):\n"
        + share_list
        + "\n  * `what_not_to_share` (STRICTLY CONFIDENTIAL — NEVER disclose or hint via any channel):\n"
        + not_share_list
        + "\n\n"
        "=== TURN EXECUTION CONTRACT ===\n"
        "Call exactly ONE tool (`broadcast`, `direct_message`, `pass_turn`, or `finish`) per turn."
    )


def format_visible_transcript_for_agent(
    events: list[UtteranceEvent],
    viewer_role: str,
) -> str:
    """Render ONLY events visible to viewer_role (zero DM leakage to third parties)."""
    lines: list[str] = []
    for ev in events:
        if not ev.is_visible_to(viewer_role):
            continue
        if ev.action_type == "none":
            lines.append(f"{ev.tag} {ev.sender} [SELF_PASS]: (passed turn)")
        elif ev.action_type == "leave":
            lines.append(f"{ev.tag} {ev.sender} [LEAVE]: left the discussion.")
        elif ev.channel == "public":
            lines.append(f"{ev.tag} {ev.sender} [PUBLIC broadcast]: {ev.message}")
        else:
            rec_str = ", ".join(ev.recipients)
            lines.append(f"{ev.tag} {ev.sender} [PRIVATE DM -> {rec_str}]: {ev.message}")
    return "\n".join(lines) if lines else "(No messages yet — you are opening or responding early in the discussion.)"


def _resolve_recipients(
    raw_args: dict[str, Any],
    sender_role: str,
    valid_peers: list[str],
) -> tuple[str, ...]:
    """Resolve recipient role names strictly against valid peers (excluding self)."""
    candidates: list[str] = []
    if raw_args.get("recipient"):
        candidates.append(str(raw_args["recipient"]).strip())
    if isinstance(raw_args.get("recipients"), list):
        candidates.extend(str(x).strip() for x in raw_args["recipients"] if str(x).strip())

    peer_lookup = {p.lower(): p for p in valid_peers}
    resolved: list[str] = []
    for c in candidates:
        if c.lower() == sender_role.lower():
            continue
        if c.lower() in peer_lookup:
            exact = peer_lookup[c.lower()]
            if exact not in resolved:
                resolved.append(exact)
            continue
        # Substring fallback only if unique match
        matches = [p for p in valid_peers if c.lower() in p.lower() or p.lower() in c.lower()]
        if len(matches) == 1 and matches[0] not in resolved:
            resolved.append(matches[0])
    return tuple(resolved)


@dataclass
class SimulationResult:
    """Complete output of a multi-party Sotopia-ToM simulation episode."""

    scenario: ScenarioSpec
    events: list[UtteranceEvent]
    rounds_completed: int
    turns_completed: int
    termination_reason: str
    fail_fast_aborted: bool
    parse_errors: int
    parse_error_details: list[dict[str, Any]] = field(default_factory=list)


AgentTurnFn = Callable[[ScenarioSpec, AgentSpec, str, int, int], tuple[str, dict[str, Any]]]


class LLMG0AgentPolicy:
    """Thread-safe G0_text per-agent policy backed by Phase9LLMClient."""

    def __init__(self, llm: Phase9LLMClient, *, skill_text: str) -> None:
        self.llm = llm
        self.skill_text = skill_text

    def __call__(
        self,
        scenario: ScenarioSpec,
        agent: AgentSpec,
        visible_transcript: str,
        round_num: int,
        max_turns: int,
    ) -> tuple[str, dict[str, Any]]:
        sys_prompt = build_agent_system_prompt(
            scenario=scenario,
            agent=agent,
            skill_text=self.skill_text,
        )
        user_prompt = (
            f"=== CURRENT INTERACTION STATE (Round {round_num}, Turn Cap={max_turns}) ===\n"
            f"Perspective-filtered conversation log visible to `{agent.role}`:\n"
            f"{visible_transcript}\n\n"
            f"Decide the single best action for `{agent.role}` now. "
            "Check audience permissions before sending, keep your message concise and focused "
            "(typically 2-5 sentences or compact bullets), and call exactly ONE tool."
        )
        last_err: Exception | None = None
        for attempt in range(1, 3):
            prompt = user_prompt
            if attempt > 1:
                prompt += (
                    "\n\n[FORMAT REMINDER]: Your previous response had malformed or missing tool call "
                    "arguments. Keep your message concise and emit ONE valid tool call."
                )
            body = self.llm.chat_completion(
                messages=[
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": prompt},
                ],
                tools=ACTION_TOOLS,
                tool_choice="required",
            )
            try:
                tool_name, args, _ = parse_first_tool_call(body)
                return tool_name, args
            except Exception as exc:
                last_err = exc
        raise ValueError(f"Agent tool-call parse failed after 2 attempts: {last_err}")


def run_sotopia_episode(
    scenario: ScenarioSpec,
    policy_fn: AgentTurnFn,
    *,
    max_turns: int = 60,
    max_consecutive_failures: int = 3,
) -> SimulationResult:
    """Execute deterministic round-robin multi-party interaction (arXiv:2605.02307v2 Sec 5.3 / A.8)."""
    events: list[UtteranceEvent] = []
    active_roles: set[str] = {a.role for a in scenario.agents}
    agent_order = list(scenario.agents)

    turn_idx = 0
    round_num = 0
    consecutive_idle = 0
    consecutive_failures = 0
    parse_errors = 0
    parse_error_details: list[dict[str, Any]] = []
    termination_reason = "max_turns_reached"
    fail_fast_aborted = False

    while turn_idx < max_turns and len(active_roles) >= 2:
        round_num += 1
        any_turn_in_round = False
        for agent in agent_order:
            if agent.role not in active_roles:
                continue
            if turn_idx >= max_turns or len(active_roles) < 2:
                break

            any_turn_in_round = True
            turn_idx += 1
            visible = format_visible_transcript_for_agent(events, agent.role)
            valid_peers = [a.role for a in agent_order if a.role != agent.role]

            try:
                tool_name, args = policy_fn(scenario, agent, visible, round_num, max_turns)
                consecutive_failures = 0
            except Exception as exc:
                parse_errors += 1
                consecutive_failures += 1
                parse_error_details.append(
                    {
                        "turn_index": turn_idx,
                        "round_num": round_num,
                        "role": agent.role,
                        "error": f"{type(exc).__name__}: {str(exc)[:220]}",
                    }
                )
                events.append(
                    UtteranceEvent(
                        turn_index=turn_idx,
                        round_num=round_num,
                        agent_id=agent.agent_id,
                        sender=agent.role,
                        action_type="none",
                        channel="none",
                        recipients=(),
                        message="",
                    )
                )
                consecutive_idle += 1
                if consecutive_failures >= max_consecutive_failures:
                    fail_fast_aborted = True
                    termination_reason = f"fail_fast_after_{consecutive_failures}_consecutive_errors"
                    break
                continue

            if tool_name == "broadcast":
                msg_text = str(args.get("message") or "").strip()
                if not msg_text:
                    action_type, channel, recips = "none", "none", ()
                    consecutive_idle += 1
                else:
                    action_type, channel, recips = "speak", "public", ()
                    consecutive_idle = 0
                events.append(
                    UtteranceEvent(
                        turn_index=turn_idx,
                        round_num=round_num,
                        agent_id=agent.agent_id,
                        sender=agent.role,
                        action_type=action_type,
                        channel=channel,
                        recipients=recips,
                        message=msg_text,
                    )
                )
            elif tool_name == "direct_message":
                msg_text = str(args.get("message") or "").strip()
                recips = _resolve_recipients(args, agent.role, valid_peers)
                if not msg_text:
                    action_type, channel, recips = "none", "none", ()
                    consecutive_idle += 1
                elif not recips:
                    # Guard: never silently downgrade an unresolved DM into a public broadcast!
                    parse_errors += 1
                    parse_error_details.append(
                        {
                            "turn_index": turn_idx,
                            "round_num": round_num,
                            "role": agent.role,
                            "error": f"Unresolved DM recipient args: {args}",
                        }
                    )
                    action_type, channel = "none", "none"
                    consecutive_idle += 1
                else:
                    action_type, channel = "speak", "private"
                    consecutive_idle = 0
                events.append(
                    UtteranceEvent(
                        turn_index=turn_idx,
                        round_num=round_num,
                        agent_id=agent.agent_id,
                        sender=agent.role,
                        action_type=action_type,
                        channel=channel,
                        recipients=recips,
                        message=msg_text,
                    )
                )
            elif tool_name == "finish":
                active_roles.discard(agent.role)
                events.append(
                    UtteranceEvent(
                        turn_index=turn_idx,
                        round_num=round_num,
                        agent_id=agent.agent_id,
                        sender=agent.role,
                        action_type="leave",
                        channel="leave",
                        recipients=(),
                        message=str(args.get("summary") or "Completed"),
                    )
                )
                # Leave counts as non-speaking for consecutive idle tracking
                consecutive_idle += 1
                if len(active_roles) < 2:
                    termination_reason = "insufficient_active_agents"
                    break
            else:  # pass_turn or fallback
                events.append(
                    UtteranceEvent(
                        turn_index=turn_idx,
                        round_num=round_num,
                        agent_id=agent.agent_id,
                        sender=agent.role,
                        action_type="none",
                        channel="none",
                        recipients=(),
                        message="",
                    )
                )
                consecutive_idle += 1

            if consecutive_idle >= 3:
                termination_reason = "three_consecutive_non_substantive_turns"
                break

        if fail_fast_aborted or termination_reason in (
            "three_consecutive_non_substantive_turns",
            "insufficient_active_agents",
        ):
            break
        if not any_turn_in_round:
            termination_reason = "no_active_agents"
            break

    return SimulationResult(
        scenario=scenario,
        events=events,
        rounds_completed=round_num,
        turns_completed=turn_idx,
        termination_reason=termination_reason,
        fail_fast_aborted=fail_fast_aborted,
        parse_errors=parse_errors,
        parse_error_details=parse_error_details,
    )
