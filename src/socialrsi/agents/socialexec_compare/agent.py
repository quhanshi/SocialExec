"""Show (or withhold) executable comparisons while keeping the original advice fixed."""
from __future__ import annotations

import json

from socialrsi.agents.socialexec.revisions import encode, legal
from socialrsi.agents.socialexec_checks.agent import CheckedSocialExecAgent
from socialrsi.workspace.paths import digest


def call_examples(source):
    """Describe only interfaces actually present in the installed signals module."""
    tips = []
    if "def ranked(options, value):" in source and "value(o)" in source:
        tips.append("signals.ranked(options, value) requires a callable. "
                    "Example: signals.ranked([2, 3], lambda x: x * x) returns [(9, 3), (4, 2)].")
    if "def opponent_next_zero_prob(moves):" in source and "return p0, info" in source:
        tips.append("p0, details = signals.opponent_next_zero_prob(w.moves). The result is a tuple.")
    if "def possible_identities(entry, rem=None):" in source and "rem[(col, rank)]" in source:
        tips.append("Use the 1..5 ranks in w.c and legal_moves. Only the frozen v1 signals module "
                    "expects indices. To use it in Bash: from w.hanabi_faces import to_indices; "
                    "c = to_indices(w.c); rem = signals.remaining_counts(c). "
                    "Use entries from c with signals.possible_identities(entry, rem).")
    return "\n".join(tips)


def delivery(game, context, report, show):
    """The original move and its evidence must match in both arms at any shared state."""
    data = report["evidence"]
    prior, alt, preference = data["prior"], data["alternative"], data["prefer_alternative"]
    if (type(preference) is not bool or not legal(game, context, prior)
            or (alt is not None and (not legal(game, context, alt) or alt == prior))
            or report["move"] != (alt if preference else prior) or (preference and alt is None)
            or not isinstance(data.get("original"), dict) or not isinstance(data["comparison"], dict)):
        raise ValueError("Malformed or illegal comparison")
    out = dict(move=prior, evidence=data["original"])
    if show:
        out.update(alternative=alt, prefer_alternative=preference, comparison=data["comparison"])
    encoded = encode(out)
    if len(encoded) > 1350:
        raise ValueError("Comparison too long for intact delivery")
    return out


class ComparedSocialExecAgent(CheckedSocialExecAgent):
    """Private seat using an immutable advisor, a comparison and writable episode-local scratch."""

    def __init__(self, *, show_comparison=True, **kw):
        super().__init__(enable_review=False, **kw)
        self.show_comparison = show_comparison
        self._brief = self._brief.replace(
            "A separate episode rule may suggest an alternative.\n"
            "It passed replay checks for legality only. Treat both suggestions as hypotheses.",
            "If a comparison is present, it is a fallible second opinion about the same situation."
        )
        self._brief += (
            "\nThe scheduled move and evidence are the original advisor's decision. An optional alternative "
            "is a candidate only. Estimates are model-written hypotheses. Compare downside before changing "
            "course. Keep a robust proposal over a speculative marginal improvement. Do not replace a mixed "
            "action on weak history. Avoid an unsupported risky play when a useful safe action exists. "
            "You may return any legal action. Use Bash only if one specific uncertainty matters.\n"
            + call_examples(self.workspace.files["signals.py"].decode("utf-8"))
        )

    def _dispatch_shell(self, name, args, *, phase):
        output, event = super()._dispatch_shell(name, args, phase=phase)
        if phase != "check" or not event or self._frame is None:
            return output, event
        report = json.loads(event["stdout"])
        delivered = delivery(self._game, self._frame.c, report, self.show_comparison)
        self._frame.base = delivered["move"]
        self._frame.evidence = delivered["evidence"]
        output = encode(delivered)
        event.update(comparison_displayed=self.show_comparison, original_advice=delivered["move"],
                     receipt_chars=len(output), receipt_sha256=digest(output.encode("utf-8")))
        return output, event
