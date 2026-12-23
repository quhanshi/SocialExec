"""A focused revision from M01 and N10 using only its own old development-phase outcomes."""
from statistics import mean

from .author import files_prompt
from .observations import observations
from .feedback import public_review
from .provenance import load_program
from .empirical import PRIOR_WAVES as EARLY

PRIOR_WAVES=EARLY+("empirical",)
GOALS=(
    "Look for the primary cause of missed early opportunities and revise only the most promising part of this program.",
    "Study whether the choice before sufficient history has accumulated makes it difficult to find an exploitable regularity. Improve it.",
    "Consider the roles separately. Which role would benefit most from better opening decisions? Choose a targeted change and keep the rest stable.",
    "Reason about identifying strong behavioral regularities from very few interactions. Can you improve how the agent both learns and earns in its early turns?",
    "Explore a more systematic way to start a game. Consider expected accumulated payoff and what you will learn from the response.",
    "Pay particular attention to the role where the opening has been weak against otherwise predictable players. Try a compact solution that addresses that weakness.",
    "A player may react lawfully but multiple hypotheses can be consistent with limited experience. Rethink how to act with this ambiguity while maximizing reward.",
    "Assess tradeoffs between revealing information and quickly gaining useful evidence. Improve how this program acts on very short histories.",
    "The current strategy can take time to exploit a regular player. Seek a simple revision to reduce avoidable losses without disrupting its other strengths.",
    "Identify evidence that this strategy overlooks in the first few rounds. Think about any asymmetry between the two roles. Design the smallest effective intervention.",
    "How could this policy diagnose the other player's behavior when the history is short? Design a small purposeful revision, testing the logic on a few synthetic cases.",
    "Try to improve its handling of otherwise strong matches without sacrificing scores on difficult players. Prioritize role-specific evidence in development data.",
)


def phases(name):
    examples=observations(name)
    rows=[]
    for seat in ("seeker","hider"):
        for cutoff in (True,False):
            samples=[x for x in examples if x["role"]==seat and (x["net"]>25)==cutoff]
            values=[]
            for i in range(0,50,10):
                totals=[sum(1 if (m["own"][j]==m["observed"][j])==(seat=="seeker") else -1
                            for j in range(i,i+10)) for m in samples]
                values.append(f"{mean(totals):.2f}")
            label="high-scoring" if cutoff else "remaining"
            rows.append(f"{seat}, {label} games (n={len(samples)}): "+", ".join(values))
    return "\n".join(rows)


def brief(name):
    src=files_prompt(load_program(name).export()["files"])
    intro=("Your own specialized model workspace is reproduced as data below. This is the parent to "
           "revise. It works quite well and is currently the top-ranked development program in its generation.\n"
           +src+"\nEnd of model program. Here are this program's aggregate development scores by role. "
           "Each row gives mean net points in successive blocks of ten turns, from the first to the last. "
           "High-scoring games ended with more than 25 net points. This division uses final outcomes "
           "only to diagnose where the points were lost. It is unavailable at play time. "
           "The sample is tiny and angles that look promising may not generalize.\n"+phases(name)+
           "\nMake a focused original revision. Aim to maintain effective behavior on the harder games. "
           "Choose the complete algorithm and all details yourself. Be concise. Avoid tests relying on "
           "a lucky individual random draw; test actual invariants. Output all four editable files in "
           "full including unchanged ones, no auto.py. End with @@END.\n")
    return intro


def entries():
    result={}
    for i,goal in enumerate(GOALS,1):
        name="m01" if i%3==1 else "n10"
        job=dict(base="starter",source=name)
        info=brief(name)
        if i%2==0:
            job["feedback_source"]=name
            info+=("Your own past development matches are below, unlabelled and in arbitrary order. "
                   "Each row is your role, your actions, the other player's actions after being "
                   "revealed, and your final payoff. Infer general explanations only. Never identify "
                   "or replay a recorded match.\n"+public_review(name)+"\nEnd of practice record.\n")
        if i in (3,5,6,8,10,11,12):
            info+=("Given the phase scores, focus on improving the seeker's opening in otherwise "
                   "high-scoring games. Preserve the other role's behavior. Analyze why the old "
                   "program can leave points on the table even with reliable behavioral explanations. "
                   "Infer your solution independently. ")
        job["direction"]=info+goal
        result[f"o{i:02}"]=job
    return result
