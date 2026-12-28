"""Bind a native seat's public task, frozen policies and model transport to the workspace."""
from functools import partial

from socialrsi.experiments.socialexec_loop import gateway
from socialrsi.workspace.harness import Harness
from .author import messages
from .native import AFTER_MOVE, DOCS, decision, update_references
from .options import Options
from .policy import Policy
from .runtime import runtime_sources
from .runtime.loop import Loop
from .runtime.plans import Plans
from .runtime.versions import Workspace


def _render(system, payload):
    """Preserve the campaign's two-message protocol and exact truncation boundary."""
    msg = messages(system, payload)
    try:
        gateway.wire(msg, 3, byte_limit=48000)
    except RuntimeError:
        trimmed = dict(payload, operations=payload.get("operations", [])[-1:], recent=[])
        msg = messages(system, trimmed)
        gateway.wire(msg, 3, byte_limit=48000)
    return msg


class SocialExec(Loop):
    def __init__(self, game, files, docs, ask=None, *, options=Options(), event=None, harness=None):
        if harness is not None and ask is not None:
            raise ValueError("Supply either a model callback or a bound harness")
        if harness is None:
            harness = Harness(ask)
        options.validate_methods(files["rules.py"])
        after_move = event.after_move if event else AFTER_MOVE[game]
        description = event.description if event else decision.EVENTS[game]
        task = docs["rules.md"] + "\n" + decision.MOVE[game] + "\nForecast event: " + description
        if event:
            task += f". Feedback can take up to {event.horizon} own decision intervals."
        if not after_move:
            task += ". This event is simultaneous. forecast(c, move) receives move=None. Only previously observed actions belong to history."

        sources = runtime_sources() if options.read_runtime else {}
        visible = {key: docs[key] for key in DOCS if key in docs}
        ws = Workspace(game, files, {**visible, **sources}, after_move=after_move,
                       comparison=options.comparison, harness=harness)
        super().__init__(
            ws, Policy(game, files, harness=harness), options=options, task=task,
            event=event, render=_render,
            make_plans=lambda seat: Plans(partial(update_references, game, seat)))
