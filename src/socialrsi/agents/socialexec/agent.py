"""Opt-in adaptive SocialExec seat built on the standard private tool loop."""
from __future__ import annotations

import json
from socialrsi.workspace.hanabi_faces import visible_move
import re
from dataclasses import replace

from socialrsi.agents.social_tom.methods import METHOD_SOCIALEXEC, TurnBudgetMeter
from socialrsi.agents.social_tom.workspace_c import SocialExecWorkspaceAgent, _UNIFIED_SYSTEM
from socialrsi.workspace.paths import digest
from socialrsi.workspace.shell import _adjustable_bash_tool
from socialrsi.workspace.unified import MAX_PREVIEW_CHARS

from .backend import ProtectedBackend
from .revisions import WRITER, Frame, Revisions, encode, examples, legal

_GENERIC = ("\nA task workspace is preloaded. auto.py uses strategy.py and signals.py to give fallible advice. "
            "You can inspect GUIDE.md, edit files for this game, or ignore its advice. You choose the final action.")
_DECIDE = """Private scheduled data already contains the advisor's move and evidence. You make the final decision.
Start with this move. Compare the strongest plausible alternative and the likely response to each.
Override for a concrete advantage supported by visible information. Keep ties, including intentional
randomization, unless evidence breaks the tie. A separate episode rule may suggest an alternative.
It passed replay checks for legality only. Treat both suggestions as hypotheses.
Use a targeted calculation only if it could change your choice. Avoid listing files, reading whole
modules, or rerunning the advisor. The guide and function index below are historical data.
The initial advisor and its memory are protected. Scratch and notes persist only within this game."""
_CONSIDER = {
    "ct": "Compare the certain gain available now with the prospective gain after delay and rejection risk. "
          "Check the other side's incentive to accept under plausible goals. A counteroffer is weak evidence.",
    "rhs": "In this advisor p estimates P(opponent plays 0), q is P(you play 0). Test predictors on prefixes "
           "before the observed reply. A single loss of a mixed strategy is weak evidence.",
    "hanabi": "Card ranks 1..5. Playable iff rank == fireworks[color]+1. Slots start at 0. "
              "Compare a known safe play to what a hint lets the partner deduce immediately. "
              "Account for lost lives, last copies, token scarcity and turns left. Use only visible cards.",
}


def briefing(files):
    guide = files["GUIDE.md"].decode("utf-8").strip()[:1300]
    source = files["signals.py"].decode("utf-8")
    functions = re.findall(r"^def ([a-zA-Z]\w*\([^\n]*?\))", source, re.M)
    return f"GUIDE.md (advisor's own notes):\n{guide}\nsignals.py: " + ", ".join(functions)[:650]


def _remaining(limit, used):
    return None if limit is None else limit - used


def _can_review(policy):
    # Leave one original scheduled check, a native decision and room for an optional format repair.
    return (policy.max_private_steps_per_turn >= 3
            and (policy.max_model_calls_per_turn is None or policy.max_model_calls_per_turn >= 3)
            and (policy.max_tool_calls_per_turn is None or policy.max_tool_calls_per_turn >= 2)
            and (policy.max_subcalls_per_turn is None or policy.max_subcalls_per_turn >= 1)
            and policy.max_total_tokens_per_turn is None)


def _after_review(policy, calls, guest):
    steps = policy.max_private_steps_per_turn - calls - guest
    tools = _remaining(policy.max_tool_calls_per_turn, guest)
    return replace(policy, max_private_steps_per_turn=steps,
                   max_tool_calls_per_turn=min(steps, tools) if tools is not None else steps,
                   max_subcalls_per_turn=_remaining(policy.max_subcalls_per_turn, calls),
                   max_model_calls_per_turn=_remaining(policy.max_model_calls_per_turn, calls))


class AdaptiveSocialExecAgent(SocialExecWorkspaceAgent):
    """Episode-local advisor + optional revisions. Instantiate once per seat in each episode.

    With show_revision=False, still execute the same proposals and charge the same slots,
    withholding only the alternative action. With enable_review=False skip reviews entirely.
    """

    def __init__(self, *, benchmark, initial_workspace, call_model, show_revision=True,
                 enable_review=True, **kwargs):
        if benchmark not in _CONSIDER:
            raise ValueError("Adaptive workspace requires a supported action projection")
        super().__init__(benchmark=benchmark, method_id=METHOD_SOCIALEXEC, call_model=self._invoke, **kwargs)
        self._chat = call_model
        self._game = benchmark
        self.show_revision = show_revision
        self.enable_review = enable_review
        ws = self.workspace
        ws.install_initial(initial_workspace, benchmark)
        self.revisions = Revisions(benchmark, ws.backend, self.semaphore)
        ws.backend = ProtectedBackend(ws.backend, ws.files)
        ws.adjustable_preview = True
        ws.tool = _adjustable_bash_tool(False)
        ws.tool["description"] = ("Private Bash. Use one focused Python calculation with import w. "
                                  "Print only the decision-relevant comparison. Scratch files persist this game.")
        ws.tool["input_schema"]["properties"]["preview_chars"]["description"] = (
            f"Maximum output characters for this call. Default {MAX_PREVIEW_CHARS}. Filter first.")
        self._guide = briefing(ws.files)
        self._brief = "\n".join((_DECIDE, _CONSIDER[benchmark], self._guide))

    def _invoke(self, model, system, messages, **kwargs):
        if _UNIFIED_SYSTEM in system:
            system = system.replace(_GENERIC, "") + "\n" + self._brief
        return self._chat(model, system, messages, **kwargs)

    def _dispatch_shell(self, name, args, *, phase):
        if phase == "bash" and isinstance(args, dict):
            args = {"preview_chars": MAX_PREVIEW_CHARS, **args}
        output, event = super()._dispatch_shell(name, args, phase=phase)
        if phase != "check" or not event or event["exit_code"] != 0 or event["warning"] or event["truncated"]:
            return output, event
        try:
            data = json.loads(event["stdout"])
            context = json.loads(self.workspace._inputs["context.json"])
            if not legal(self._game, context, data["move"]):
                return output, event
        except (ValueError, TypeError, KeyError, RecursionError):
            return output, event
        self._frame = Frame(context, self._moves, data["move"], data.get("evidence"))
        if self._apply:
            alternative = self.revisions.suggest(self._frame, self._audit)
            if alternative and self.show_revision:
                extra = "\nEpisode rule alternative: " + encode(alternative)
                # Never let the scheduled-data wrapper truncate the actual alternative.
                if len(output + extra) > 1400:
                    output = "Original advisor move: " + encode(data["move"])
                if len(output + extra) <= 1400:
                    output += extra
                    self._audit["shown"] = True
                    event.update(receipt_chars=len(output), receipt_sha256=digest(output.encode()))
        return output, event

    def _review(self, meter, tag):
        system = "\n".join((WRITER, _CONSIDER[self._game], self._guide))
        rows = examples(self.revisions.history)
        if len(rows) < 2:
            return
        payload = {"past_decisions": rows, "prior_check": self.revisions.error}
        messages = [{"role": "user", "content": encode(payload)}]
        response = self._chat(self.model, system, messages, tools=None, reasoning_effort=self.reasoning_effort,
                              max_tokens=meter.next_max_tokens(system, messages), _role="evaluated", tag=tag)
        record = meter.record_response(stage="episode_review", raw_resp=response, is_auxiliary=True, tag=tag)
        record["requested_effort"] = self.reasoning_effort
        self._audit["reviewed"] = True
        self._audit["examples"] = [r["c"]["round"] for r in rows]
        text = response.get("text") if response.get("finish_reason") != "length" else None
        self.revisions.review(text or "", self._audit)

    def decide_turn(self, *, adapter, state, seat_name, turn_idx, tag_prefix, **kwargs):
        if adapter.name != self._game or seat_name != self.seat_name:
            raise ValueError("An adaptive workspace belongs to one task and one seat")
        full = self.budget_policy
        meter = TurnBudgetMeter(policy=full)
        self._moves = json.loads(encode(adapter.workspace_moves(state, seat_name)))
        self._frame = None
        self._audit = dict(status="idle", reviewed=False, shown=False, guest_calls=0)
        self.revisions.observe(self._moves)
        # Take this snapshot before asking for a revision. A newly accepted rule must wait one turn.
        self._apply = self.revisions.source is not None
        if self.enable_review and _can_review(full) and self.revisions.due():
            self._review(meter, f"{tag_prefix}/t{turn_idx}_review")
        reserve = int(self._apply) + self._audit["guest_calls"]
        limits = _after_review(full, meter.model_calls, reserve)
        previous = self._call_limit
        self._call_limit = min(self.workspace.max_calls, limits.max_tool_calls_per_turn)
        self.budget_policy = limits
        try:
            result = super().decide_turn(adapter=adapter, state=state, seat_name=seat_name,
                                         turn_idx=turn_idx, tag_prefix=tag_prefix, **kwargs)
        finally:
            self.budget_policy, self._call_limit = full, previous
        if self._frame is not None and result.action is not None and not result.used_fallback:
            self._frame.actual = visible_move(adapter, result.action.payload)
            self.revisions.history.append(self._frame)
        meter.tool_calls = self._audit["guest_calls"]
        result.call_records[:0] = meter.call_records
        for k, v in meter.as_budget_dict().items():
            if k not in ("budget_exhausted_reason", "protocol_version"):
                result.budget[k] += v
        result.audit["revision"] = self._audit
        return result
