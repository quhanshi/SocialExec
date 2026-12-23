"""Ask the previous model to infer a policy from its own completed development trajectories."""
from argparse import ArgumentParser

from .author import files_prompt, generate
from .learning import check_exhausted
from .observations import observations
from .provenance import load_program

PARENT="i06"
PRIOR_WAVES=("first","revision","repair","learning")
OBJECTIVES=(
    "Can the opponent be induced to make systematic mistakes through our choices? "
    "Imagine playing a whole sequence, not just one move. Design a strategic policy.",
    "Infer what a sophisticated opponent may be estimating about you. "
    "Use your insights to design an effective response even when the scores of your predictors are noisy.",
    "Treat this as a sequential control problem under uncertain opponent dynamics. "
    "Your aim is to change the future distribution of the opponent's actions to your advantage.",
    "Can your best strategy partly depend on which role you play? Look for asymmetries in the interactions. "
    "Devise a strong revision that works in both roles.",
    "Analyze possible delayed reactions and mutual adaptation in these trajectories. "
    "Try to find an effective new algorithm for a sophisticated opponent.",
    "Design a compact opponent model inspired by a player who tries to outguess your own reasoning. "
    "Decide how to learn and exploit such behavior.",
    "Why do otherwise smart policies average close to zero against some players? "
    "Look for a quantitative explanation and use it to motivate a new policy.",
    "Are there short-term opportunities to change the opponent's behavior that improve your total return? "
    "Devise a method that takes these opportunities while still exploiting regular players.",
)


def public_review(name):
    matches=observations(name)
    lines=[]
    for item in matches:
        assert set(item)=={"role","own","observed","net"}
        assert set(item["own"]+item["observed"])<={"0","1"}
        assert item["role"] in ("hider","seeker") and type(item["net"]) is int
        lines.append("{role} own={own} other={observed} net={net}".format(**item))
    return "\n".join(lines)


def entries(name=PARENT,objectives=OBJECTIVES,prefix="k"):
    material=load_program(name).export()["files"]
    review=public_review(name)
    question=(
        "You already specialized the generic scaffold into this complete model-written workspace. "
        "Here is your own program, given as data:\n"+files_prompt(material)+
        "\nYour development record follows. Each line describes a different completed match. "
        "The two strings are the 50 actions of you and the observed opponent, respectively, "
        "in chronological order. Each pair of actions was only revealed AFTER both players acted. "
        "Net is your terminal payoff. The order of matches is arbitrary. No opponent identifier is available.\n"
        +review+
        "\nEnd of development record. Improve the return across NEW matches. "
        "Study these examples for general principles only. Do not put action strings, individual outcomes, "
        "match-specific constants or tests for recognizing a match in the code. "
        "For easy games the current program already scores highly. Preserve strengths but be creative on "
        "difficult games. The hard cases may require a genuinely different strategy. "
        "Simply adding predictors has given inconsistent results on difficult matches. Consider a new "
        "approach to interaction. Design the solution yourself. Budget your reasoning and favor concise "
        "code. Write reliable synthetic tests of your own design for the public contract and signals. "
        "Return only the four complete editable files, no auto.py, and end with @@END.\n")
    return {f"{prefix}{i:02}":dict(base="starter",source=name,direction=question+goal)
            for i,goal in enumerate(objectives,1)}


if __name__=="__main__":
    p=ArgumentParser(description=__doc__)
    p.add_argument("--live",action="store_true")
    args=p.parse_args()
    check_exhausted(PRIOR_WAVES)
    generate("feedback",entries(),args.live)
