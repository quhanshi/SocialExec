"""Optional executable hypothesis tests with selective verification.

The generic arm sees the same private R15 tools. The input of its checks is
restricted to the current seat projection and that seat's own workspace.
"""
from dataclasses import asdict
import json

from .reuse import Reuse
from .review import compact, initial_review, verify

INSTRUCTION = """Use executable evidence when it could materially change a decision. Don't spend a call dumping data already visible.
- For repeated interactions, test competing conditional predictions on earlier transitions (including your own previous behavior and their response). Predict the OTHER participant first; separately map that prediction to your objective. If patterns are weak or the other participant adapts, avoid predictable self-generated patterns and overfitting. Private randomization is available in Python.
- In decisions with hidden information, intersect all current constraints. Check exact indices after changes. Distinguish what is possible, guaranteed, and merely suggested by another participant. Preserve scarce opportunities. Avoid known failures.
- For trades or other asymmetric choices, compute both sides' incentives under plausible hidden states. Search for mutually viable alternatives and quantify the upside and loss relative to the certain option. Ask how likely success must be to justify the risk.
Save a recurring forecast as a function, not today's estimate. In python -m w call w.test({'a':f,'b':g},use='a') with your own functions. Derive any reusable comparison from current inputs at each run. In one-off Python you may flag a demonstrably refuted action by printing 'CONFLICT ' followed by its single-line native JSON.
Before choosing, verify that the exact action is consistent with the latest evidence. You decide and submit just the native action."""


def conflicts(entries):
    """Treat a delivered statement of infeasibility as a request for review only."""
    out = []
    for entry in entries:
        if not (entry.get("result_delivered") and entry.get("exit_code")==0
                and not entry.get("preview_clipped") and not entry.get("truncated")
                and not entry.get("timed_out") and not entry.get("comparison_error")):
            continue
        for line in entry.get("stdout","").splitlines():
            if not line.startswith("CONFLICT ") or len(line)>300:
                continue
            try:
                value = json.loads(line[9:])
            except (ValueError, RecursionError):
                continue
            if isinstance(value,dict):
                out.append(value)
    return out


class EvidenceTurn:
    """No durable side channel. A checkpoint reconstructs all inputs before this turn."""

    instruction = INSTRUCTION

    def __init__(self, *, projection, workspace, feedback, domain, revision=16):
        self.revision = revision
        self.workspace = workspace
        self.start = len(workspace.audit)
        self.domain = domain
        self.reuse = Reuse.inspect(workspace, feedback)
        self.suspend_comparison = bool(self.reuse.reason)
        self.maintenance_due = self.reuse.prompt_now
        self.note = self.reuse.note
        self.checks = None
        if domain:
            if revision == 18:
                from .decision_value import evidence_for as build
            elif revision == 17:
                from .consequences import evidence_with_horizon as build
            else:
                from .visible import evidence_for as build
            self.checks = build(workspace.forecast_benchmark, projection, workspace)
            self.note = "\n".join(filter(None, (self.note, self.checks.note)))
        self.conflict_count = 0
        self.reason = ""

    def review_maintenance(self, text):
        return self.reuse.follow_up(self.workspace, text)

    def review(self, *, options, action, used_fallback, table, due, text, **context):
        log = initial_review(action, used_fallback, table, due, context.get("adapter"))
        if "draft" not in log:
            return action, text, log
        flagged = conflicts(self.workspace.audit[self.start:])
        self.conflict_count = len(flagged)
        facts = ""
        if self.checks:
            self.reason, facts = self.checks.reason(log["draft"])
        if not self.reason and log["draft"] in flagged:
            self.reason = "declared_conflict"
            facts = "Your own visible check disputed this exact draft. Verify against the actual observation."
        elif not self.reason and log["sensitivity"].get("disagreement") and not self.suspend_comparison:
            self.reason = "current_table_disagrees"
            facts = "Your estimates under the stated scenarios only: " + compact(log["sensitivity"])
        if not self.reason:
            return action, text, {**log, "status":"no_current_conflict"}
        log["triggers"].append(self.reason)
        return verify(audit=log, action=action, text=text, facts=facts,
                      reject=self.checks.reject if self.checks else None, **context)

    def audit(self):
        return dict(revision=self.revision, domain=self.domain, reuse=asdict(self.reuse),
                    operation=self.reuse.operation(self.workspace), conflict_count=self.conflict_count,
                    review_reason=self.reason,
                    **({"visible_checks":self.checks.audit} if self.checks else {}))
