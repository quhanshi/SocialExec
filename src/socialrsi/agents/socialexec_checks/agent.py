"""Verified corrections and typed access for the opt-in adaptive workspace."""
from __future__ import annotations

import json
import re

from socialrsi.agents.social_tom.workspace_c import _UNIFIED_SYSTEM
from socialrsi.agents.socialexec import AdaptiveSocialExecAgent
from socialrsi.agents.socialexec.revisions import Revisions, examples
from socialrsi.workspace.paths import digest

from .constraints import joint_status, play_status, rejection
from .views import error_hint, view_hint


class _ProbeObserver:
    """Read the already charged replay result, without issuing another command."""

    def __init__(self, backend):
        self.backend = backend
        self.last = ""

    def run(self, command, files, inputs, library):
        result, after = self.backend.run(command, files, inputs, library)
        self.last = result.stdout
        return result, after


class CheckedRevisions(Revisions):
    def __init__(self, game, backend, semaphore, mode="possible"):
        if mode not in ("possible", "certain", "joint"):
            raise ValueError("Choose possible, certain or joint")
        super().__init__(game, _ProbeObserver(backend), semaphore)
        self.mode = mode

    def due(self):
        if not super().due():
            return False
        if self.game != "rhs":
            return True
        # Losses of a mixed strategy are noisy. Fill the observation window once,
        # then reserve the last review for actual corrections in the writer's examples.
        if len(self.history) < 6:
            return False
        return not self.attempts or sum(
            x["actual"] != x["base"] for x in examples(self.history) if x["actual"] is not None
        ) >= 2

    def _check(self, frame, move, audit, *, replay=False):
        if not move or move == frame.base or self.game != "hanabi":
            return True
        status = (joint_status if self.mode == "joint" else play_status)(frame.c, move)
        reason = rejection(status, self.mode)
        audit.setdefault("play_checks", []).append(dict(turn=frame.c["round"], move=move,
                                                        status=status, blocked=bool(reason)))
        if status == "impossible":
            self.source = None
            self.error = audit["error"] = reason
            return False
        if reason and not replay:
            # A different seat observation may prove the same rule's next proposal.
            # Mask only this output. A proof of impossibility above disables the rule.
            audit["suppressed"] = reason
            return False
        return True

    def review(self, text, audit):
        # A bare None means explicit abstention. Record the spelling for later protocol audits.
        if text.strip() == "None":
            text = "KEEP"
            audit["abstention"] = "None"
        super().review(text, audit)
        if audit["status"] != "accepted":
            return
        # Super already checked output length, determinism, legality, and nontrivial change.
        outputs = json.loads(self.backend.last)
        for frame, move in zip(self.history[-audit["tested"]:], outputs, strict=True):
            if not self._check(frame, move, audit, replay=True):
                audit["status"] = "rejected_on_replay"
                return
        audit["eligible_changes"] = audit["historical_changes"] - sum(
            item["blocked"] for item in audit.get("play_checks", ()))

    def suggest(self, frame, audit):
        move = super().suggest(frame, audit)
        if not self._check(frame, move, audit):
            audit.pop("alternative", None)
            audit["status"] = "disabled" if self.source is None else "suppressed"
            return None
        return move


class CheckedSocialExecAgent(AdaptiveSocialExecAgent):
    """Like AdaptiveSocialExecAgent, with visible-field guidance and a public play check.

    Reject rules which recommend provably impossible plays. In 'certain' and 'joint'
    modes mask uncertain proposals one at a time. 'joint' uses the remaining counts
    and all slot clues. No mode constrains the final player.
    """

    def __init__(self, *, play_check="joint", **kwargs):
        super().__init__(**kwargs)
        self.revisions = CheckedRevisions(self._game, self.revisions.backend, self.semaphore, play_check)
        source = self.workspace.files["signals.py"].decode()
        self._signals = re.findall(r"^def ([a-zA-Z]\w*)\(", source, re.M)
        if self._signals:
            guide, sep, names = self._guide.rpartition("signals.py: ")
            if sep:
                names = re.sub(r"\b([a-zA-Z]\w*)\(", r"signals.\1(", names)
                qualified = guide + "Bash helper functions (import signals): " + names
                self._brief = self._brief.removesuffix(self._guide) + qualified
                self._guide = qualified
        if self._game == "hanabi":
            self._guide += ("\nFor revise(), card ranks are 1..5 and a play succeeds exactly when "
                            "the rank equals fireworks[color]+1. A provably impossible play invalidates the rule. "
                            + ("An uncertain new play is withheld. " if play_check != "possible" else "")
                            + "Do not import helpers inside revise().")
        elif self._game == "rhs":
            self._guide += ("\nUse moves as the list of completed rounds: my_choice, opponent_choice and "
                            "my_payoff. Test any predictor on strictly earlier prefixes. Use the seat role "
                            "when converting an opponent forecast to an action. Avoid fitting isolated losses.")

    def _invoke(self, model, system, messages, **kwargs):
        if _UNIFIED_SYSTEM in system and self._frame is not None:
            # Keep the guide fixed. Attach only a description of the live view to a seat message.
            hint = view_hint(self._frame.c, self._frame.moves, self._signals)
            messages = list(messages)
            for i, msg in enumerate(messages):
                if msg.get("role") == "user" and isinstance(msg.get("content"), str):
                    messages[i] = {**msg, "content": msg["content"] + "\n\n" + hint}
                    break
        return super()._invoke(model, system, messages, **kwargs)

    def _dispatch_shell(self, name, args, *, phase):
        output, event = super()._dispatch_shell(name, args, phase=phase)
        if phase == "bash" and event and event["exit_code"] != 0 and self._frame:
            hint = error_hint(event["stderr"], self._frame.c, self._frame.moves, self._signals)
            if hint:
                suffix = "\nField help: " + hint
                limit = event.get("preview_limit", 4096)
                if len(suffix) + 160 <= limit:
                    if len(output) + len(suffix) > limit:
                        output = "…" + output[-(limit-len(suffix)-1):]
                        event["preview_clipped"] = True
                    output += suffix
                    event.update(field_help=True, receipt_chars=len(output),
                                 receipt_sha256=digest(output.encode()))
        return output, event
