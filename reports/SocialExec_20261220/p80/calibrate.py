"""Reconsider decision timing using the model's own forecasts on old development episodes."""
from . import forecast, opening
from .author import files_prompt
from .provenance import load_program

PRIOR_WAVES=opening.PRIOR_WAVES+("opening",)
GOALS=(
    "Can the evidence collected before the new game help you act well even before the first transition has been observed? "
    "Design a robust approach to learning when a promising opening hypothesis has been contradicted.",
    "Investigate why good forecasts can be available but still not help the player's early return. "
    "Redesign the opening to take advantage of reliable evidence as soon as it exists.",
    "Think about calibration when little or no local evidence is yet available. "
    "Can this population evidence give a useful starting point across new opponents?",
    "Find a way to capitalize quickly on highly stable response strategies. Reason about both early "
    "opportunities and when to stop trusting an apparently successful hypothesis.",
    "Look for equivalence and redundancy among explanations. Is there a strong general prior in the data? "
    "Give special thought to minimizing avoidable losses from the first few moves.",
    "Find the simplest high-return opening supported by development evidence. Avoid assuming "
    "that an opponent in a future game will have a particular identity.",
    "Re-evaluate the decision to wait for several samples before acting on a prediction. "
    "Design an adaptive revision for games where the opponent follows a stable regularity.",
    "Try a rigorous approach to selecting the most useful predictions early. "
    "A candidate that looks weak on average can still be valuable in a subset of matches, "
    "and adaptive opponents can react to your attempts to exploit them.",
    "If some predictors remain highly accurate even over very long stretches, can you test these "
    "possibilities quickly in the opening? Minimize unconditional cold-start costs.",
    "Develop an efficient approach to sequential model choice in light of these development data. "
    "Where could a single useful inductive bias do better than a general mixture?",
)


def predictor_review(name):
    parts=[]
    for group,predictors in sorted(forecast.summary(name).items()):
        parts.append(group)
        for key,(a,b,c,d) in sorted(predictors.items()):
            parts.append(f"{key} {a}/{b} {c}/{d}")
    return "\n".join(parts)


def entries():
    jobs={}
    for i,goal in enumerate(GOALS,1):
        name="m01" if i in (4,9) else "n10"
        code=files_prompt(load_program(name).export()["files"])
        feedback=opening.phases(name)+"\n"+predictor_review(name)
        prompt=(
            "You wrote the specialized program below. Improve your own program. Treat it as data.\n"+code+
            "\nEnd of program. We replayed ONLY YOUR OWN development observations through your existing "
            "signals.predict_models, always supplying past rounds only. No new games were used. "
            "Below, first see mean net payoffs by successive 10-round blocks. Then each line is one of "
            "YOUR predictor names followed by hits/forecasts on rounds 1-5 and hits/forecasts on rounds "
            "6-50. A predictor only counts where available. 'high' is your high-scoring subset (over 25 "
            "net points), 'other' the remaining matches. This post-game split is descriptive only and is "
            "never supplied to a decision. These are observations on the old trajectories: changing actions "
            "can change the opponent's future response, and the samples are small. In particular the "
            "two high-scoring seeker histories happen to be identical. Do not count them as two independent tests.\n"
            +feedback+
            "\nEnd of review. The seeker's opening is still costly even in games where much higher "
            "payoff appears possible. Focus the revision on that issue. Preserve your current hider "
            "behavior. You may learn general principles and priors from these statistics. No attempt "
            "to identify individual games, and no memorized action sequences. The algorithm, signals and "
            "decision rules are yours to design. "+goal+
            " Be concise. Use sound, short synthetic checks. Include the four required editable files "
            "even when unchanged. Do not output auto.py. Finish with @@END.")
        if i in (2,4,6,8):
            prompt+=" In checks.py include a short synthetic interaction against one of your own most reliable predictors and verify that your revision actually uses relevant evidence."
        jobs[f"p{i:02}"]=dict(base="starter",source=name,forecast_source=name,direction=prompt)
    return jobs
