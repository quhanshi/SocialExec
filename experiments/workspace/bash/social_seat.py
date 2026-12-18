"""Seat-scoped Bash for live social benchmarks, using only the adapter's visible projection."""
from time import perf_counter
import re

from deepseek import POLICY, carry_reasoning
from socialrsi.adapters.benchmarks.ncp_exploretom.adapter import NATIVE_ACTIONS
from socialrsi.agents.tool_loop import run_private_chat_turn
from socialrsi.runtime.accounting import activity, pulse
from socialrsi.workspace.shell import ShellWorkspace
from socialrsi.workspace.shell_backend import ShellBackend
from socialrsi.workspace.shell_views import chat_view, ncp_view


# A vs C tests the full voluntary interface. D vs E tests it under the same review cue.
# B vs C changes the availability and description of w only.
ARMS = {"A": "text", "B": "bash", "C": "bash+w", "D": "text+review", "E": "bash+w+review"}
REVIEW = {
    "hb": ("Before deciding, check which option depends on a disputed or missing fact. "
           "Distinguish independent evidence from repeated claims. If peers can still respond, "
           "ask about a gap that could change your decision."),
    "av": ("Before deciding, compare plausible assignments of the hidden sides under the public "
           "results. Separate hard constraints from guesses about voting behavior. Check whether "
           "your preferred choice changes if one assumption is relaxed."),
    "nc": ("Before acting, replay what each relevant person could observe from confirmed actions. "
           "Check whether your next step preserves the goals already met and whether any step is still needed."),
}
PRIVATE = ("Private offline Bash is optional. Files in /work persist for this episode. "
           "Only your final response is submitted. Follow the original output format.")
PYTHON = re.compile(r"\bpython(?:3(?:\.\d+)?)?\b")


def project(bench, visible, system, messages, step):
    seat = visible.seat_name
    extra = visible.extra_visible
    if bench == "nc":
        data = ncp_view(visible, NATIVE_ACTIONS)
        data["task"] = messages[0]["content"]
        return data
    if bench == "hb":
        data = chat_view(visible.visible_messages, round_no=step, seat=seat)
        data["parameters"] = {k: extra[k] for k in ("facts", "possible_answers", "phase")}
    elif bench == "av":
        rows = [{"seat": e["type"], "text": e["text"], "kind": "event"} for e in visible.visible_messages]
        data = chat_view(rows, round_no=step, seat=seat)
        data["parameters"] = {k: extra[k] for k in (
            "evaluated_seat_id", "mission_no", "proposal_round", "team_size", "current_team", "public_log")}
    else:
        raise ValueError(bench)
    data["task"] = system + "\n\n" + messages[-1]["content"]
    return data


def hint(bench, data, workspace):
    # All three benchmarks run in English. Avoid repeating long facts or logs in the prompt.
    detail = {
        "hb": "context.json: facts (your numbered facts in order), possible_answers. events.jsonl: speaker, text.",
        "av": ("context.json: evaluated_seat_id, mission_no, proposal_round, team_size, current_team, "
               "public_log (type, mission, team, plus leader, votes [1=approve], or succeeded as applicable)."),
        "nc": ("context.json: goals, people, rooms, objects, containers, calls_used, max_native_calls. "
               "events.jsonl: action, args, ok, receipt."),
    }[bench]
    files = sorted(workspace.files, key=lambda n: (not n.endswith((".py", ".sh")), n))
    if files:
        detail += " Saved: " + ", ".join(files[:6])[:180] + "."
    if "_runs/previous.sh" in workspace.turn_hint():
        detail += " Last turn: _runs/previous.sh."
    return f"{detail} {len(data['events'])} records so far."


class SocialSeat:
    """Single evaluated seat. Peer generation never has access to its private state."""
    actions = None
    discussion_reminder = ""

    def __init__(self, *, bench, key, view, arm, model, reasoning_effort, call_model, image,
                 semaphore, event_sink, seat_name=None, focus_seat=None, skill="", budget_policy=None):
        self.bench, self.arm, self.view = bench, arm, view
        self.focus = focus_seat or seat_name
        self.model, self.effort, self.chat = model, reasoning_effort, call_model
        self.sem, self.sink = semaphore, event_sink
        self.turn_records, self.probe_records = [], []
        self.step = 0
        self.ws = None
        if arm in ("B", "C", "E"):
            self.ws = ShellWorkspace(episode=key, seat=self.focus, with_library=arm != "B",
                                     backend=ShellBackend(image=image))
        elif arm not in ARMS:
            raise ValueError(arm)

    def snapshot_private_files(self):
        return {} if self.ws is None else {
            n: v.decode("utf-8", "replace") for n, v in self.ws.files.items()
            if n.endswith((".py", ".sh", ".md", ".json")) and len(v) < 65536
        }

    def respond(self, *, phase, round_no, max_rounds, system, messages, seat=None, tag=None,
                retry=False, allow_workspace=True,
                closing_prompt="Finish now with only the final response requested for this turn."):
        seat = seat or self.focus
        evaluated = seat == self.focus
        role = "evaluated" if evaluated else "partner"
        active = evaluated and phase != "initial_vote" and allow_workspace and not retry
        ws = self.ws if active else None
        note, before = "", 0
        if active:
            self.step += 1
            if ws:
                data = project(self.bench, self.view(), system, messages, self.step)
                ws.begin_turn(**data)
                before = len(ws.audit)
                note = hint(self.bench, data, ws)
                system += "\n\n" + PRIVATE + " " + note
            if self.arm in ("D", "E"):
                system += "\n\n" + REVIEW[self.bench]

        def dispatch(name, args):
            with activity(name), self.sem:
                output = ws.dispatch(name, args)
            remaining = ws.max_calls - ws.calls
            return output + (f"\n{remaining} Bash calls left this turn." if remaining <= 2 else "")

        start = perf_counter()
        result = run_private_chat_turn(
            call_model=carry_reasoning(self.chat), model=self.model, system=system, messages=messages,
            tools=[ws.tool] if ws else [], allowed_tool_names={"bash"} if ws else set(), dispatch_tool=dispatch,
            seat_name=seat, seat_role=role, budget_policy=POLICY, round_no=round_no, max_rounds=max_rounds,
            closing_prompt=closing_prompt, call_kwargs={"reasoning_effort": self.effort, "_role": role, "tag": tag},
            on_step=lambda step, maximum: pulse("turn_progress", round_no=round_no, max_rounds=max_rounds,
                                                step=step, max_steps=maximum),
        )
        audit = ws.audit[before:] if ws else []
        public = result.response.get("text") or ""
        for event in result.tool_events:
            self.sink({**event, "seat": seat, "phase": phase})
        self.turn_records.append(dict(
            seat=seat, phase=phase, round=round_no, turn_id=result.turn_id, elapsed_s=round(perf_counter()-start, 4),
            budget={**result.budget, "python_exec_calls": sum(bool(PYTHON.search(a["command"])) for a in audit)},
            call_records=result.call_records, steps_taken=result.steps_taken,
            step_limit_fallback=result.step_limit_fallback, workspace_hint=note, audit=audit,
            public=public, private_step=self.step if active else None,
        ))
        return public
