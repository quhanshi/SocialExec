"""Invite independent solutions and challenge the previous model's treatment of weak signals."""
from .author import files_prompt
from .feedback import public_review
from .mend import PRIOR_WAVES as EARLY
from .provenance import load_program

PRIOR_WAVES=EARLY+("mend",)
QUESTIONS=(
    "Treat the other player as an adaptive system. Can you discover a reliable way to influence it? "
    "Reason about how to obtain high payoffs over a sequence of choices.",
    "Investigate whether mutual reasoning changes what a good player should do. "
    "Try to exploit a player who predicts how you are likely to react to their behavior.",
    "Model how different learning speeds on the two sides influence the result. "
    "Find an effective behavioral strategy rather than a complex estimator.",
    "You are free to make the roles behave quite differently. "
    "Explore a robust approach to the hide role and think carefully about why it would work.",
    "Study when a regular response is under the agent's control and when it is not. "
    "Try to induce a useful predictable response even from sophisticated opponents.",
    "Try a minimal strategy which quickly tests strong explanations for an opponent's responses "
    "and aims to get ahead through strategic interaction if the initial explanations fail.",
    "Check the chain from evidence through probability to the final action. "
    "Does the existing approach underreact to opportunities? Design an alternative and reason about risks.",
    "Reconsider whether stochastic decisions under uncertainty are contributing much. "
    "Try a substantively different way of managing uncertainty while aiming at positive average returns.",
    "Is the program using its estimates in a way that maximizes cumulative reward? "
    "Consider how a decision affects learning on both sides of the game. Redesign for long-run reward.",
    "Assess the adequacy of early interaction. Is the opponent learning something more useful than you are? "
    "Explore an intentional opening that improves your chance to gain a persistent edge.",
    "How should the action depend on whether your opponent is good at inferring your behavior? "
    "Find a way to beat a player who tries to understand how you learn.",
    "Use an entirely new hypothesis about strategic interaction. Existing programs frequently match "
    "random performance in the harder games despite successful prediction in the easy games.",
)


def entries():
    name="i06"
    traces=public_review(name)
    program=files_prompt(load_program(name).export()["files"])
    jobs={}
    for i,goal in enumerate(QUESTIONS,1):
        job=dict(base="starter",feedback_source=name)
        if i<=6:
            start=("Design an original strategy from the generic scaffold. An earlier program you wrote "
                   "produced the following observations. Its implementation is not supplied.\n")
        else:
            start=("Your earlier model solution is quoted below. Rethink it, especially how decisions "
                   "use evidence. Keep behavior that already works well.\n"+program+"\n")
            job["source"]=name
        job["direction"]=(
            start+"Your previous agent's own development matches are below. Each row gives the role, "
            "two aligned strings of actions, first yours then your opponent's, and your final score. "
            "Actions are simultaneous. Both are revealed at the end of each round. Your goal is to win "
            "on new games; never encode or identify a specific trajectory. These data are for thinking only.\n"
            +traces+"\nEnd of record. The most successful games have very simple explanations. "
            "It is important to recognize and exploit stable behavior quickly. However, the main unsolved "
            "challenge is to reliably gain an advantage when the opponent also adapts to you. "
            "Do not merely add more predictors. "+goal+
            "\nDesign the policy yourself. Keep your reasoning and code compact. "
            "Use a few robust synthetic invariants for checks, including legality for both roles. "
            "Return your four complete editable files and @@END. Do not output auto.py.")
        jobs[f"m{i:02}"]=job
    return jobs
