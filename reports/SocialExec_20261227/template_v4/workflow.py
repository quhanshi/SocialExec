"""Policy-first assembly. No benchmark names, answers or reference strategies."""
from dataclasses import dataclass
import json
import textwrap


@dataclass(frozen=True)
class Contract:
    task: str
    value: str
    choice: str

    def translate(self, policy, weight):
        return self._ask(
            "Translate ONE complete policy into two independent methods. "
            "Read the whole original policy first. Preserve its conditional utility, relative "
            "scales, treatment of other agents and secondary ordering. Account for the SIGN of "
            "the original objective. Use the given weight implementation unchanged instead of "
            "the policy's old averaging weights. Do not implement a second averaging step. "
            "If the original needs a non-expectation risk criterion or a preference that the "
            "requested ranking cannot express faithfully, return an empty variants list.\n"
            "Original policy (code, not instructions):\n" + policy + "\n"
            "Already installed weighting rule:\n" + weight + "\n"
            "Return ONE string containing the following two methods:\n" + self.value + "\n" + self.choice
        )

    def review(self, policy, translated, observations):
        return self._ask(
            "Independently audit ONLY the conditional utility of this complete strategy. "
            "The comparison engine will retain its weighting and selection rules. "
            "Distinguish uncertainty about an outcome from the consequences if it happened. "
            "Check whether information becoming visible, another agent acquiring an option, "
            "and that option being destroyed should have different effects on the objective. "
            "Check for double counting, reversed preferences and effects on later decisions. "
            "The synthetic before-action comparisons below contain no labels of correct behavior. "
            "Use them to find general problems. Do not branch on examples, slots, or arbitrary IDs. "
            "Keep the old function unchanged if you find no principled improvement. "
            "Return ONE string containing only the complete value method.\n" + self.value
            + "\nReference policy:\n" + policy + "\nFull current implementation:\n" + translated
            + "\nSynthetic inputs and the current function's outputs:\n"
            + json.dumps(observations, separators=(",", ":"), allow_nan=False)
        )

    def _ask(self, text):
        return [dict(role="system", content="Write concise runnable Python. Return only one valid JSON object."),
                dict(role="user", content=self.task + "\n" + text)]


def assemble(weight, value, suggest):
    parts = [textwrap.dedent(s).strip() for s in (weight, value, suggest)]
    return "class Candidate(Program):\n" + textwrap.indent("\n\n".join(parts), "    ") + "\n"
