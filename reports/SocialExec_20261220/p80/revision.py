"""Ask for a new complete model submission based on a frozen model ancestor and dev aggregates."""
from argparse import ArgumentParser
from statistics import mean

from reports.SocialExec_20261220.p66.core import table
from .author import HERE, generate, read
from .develop import development
from .protocol import next_validation

GOALS=(
    "Analyze the vulnerabilities of the previous approach to an opponent trying to predict you. Aim for a small principled revision that increases the return over the whole game.",
    "Can you improve learning under short and noisy histories by considering an alternative explanation for the other player's moves? Make a compact revision.",
    "Consider which parts of the previous algorithm add avoidable randomness and which prevent exploitation. Reconsider the way uncertainty is handled.",
    "Ask whether the previous algorithm loses against a player that learns at a different speed. Modify that aspect while keeping its strengths intact.",
    "Think about the difference between forecasting the opponent well and earning points against a responding opponent. Design a simple change based on that distinction.",
    "Imagine the previous agent's policy from the other player's point of view. How could it reduce its own vulnerabilities with a minor local change?",
    "Explore whether the short horizon makes it worth changing the decision process over time. Avoid unnecessary complexity.",
    "When noisy forecasts conflict, what sort of evidence would justify a confident change of behavior? Make a modest revision grounded in your analysis."
)


def feedback():
    scores={r["pair"]:int(float(r["score"])) for r in table(HERE.parent/"p66/pairs.csv")
            if r["name"]=="rhs-r4"}
    tasks=development()
    assert set(scores)=={t["pair_key"] for t in tasks}
    result=[]
    for seat in ("hider","seeker"):
        by_group=[]
        for kind in ("WSLS","ToM2"):
            values=[scores[t["pair_key"]] for t in tasks
                    if t["other_roles"]==kind and t["evaluated_seat"]==seat]
            by_group.append(f"mean {mean(values):.1f} in {len(values)} games")
        result.append(f"{seat} against population I {by_group[0]}, population II {by_group[1]}.")
    return " ".join(result)


def entries():
    intro=("Your previous program's aggregate development scores (net points per match) "
           "against anonymous populations were as follows. "+feedback()+
           " These are very small samples. No population label is visible during a game. "
           "Try to keep strong results while improving weak ones. Earlier wholesale rewrites often "
           "lost existing strengths. You choose what to preserve or change. The goal is high "
           "return across varied opponents and both roles. Submit all four complete editable files "
           "including any unchanged ones. Avoid lengthy reasoning or over-engineering. "
           "Write concise checks of real invariants. Do not duplicate the fixed entrypoint. ")
    return {f"h{i:02}":dict(base="rhs-r4",direction=intro+goal) for i,goal in enumerate(GOALS,1)}


def require_exhaustion(wave):
    stage=next_validation()
    if not stage or (HERE/"gates"/stage/"candidate.json").exists():
        raise RuntimeError("Prior wave is not exhausted")
    trace=read(HERE/"gates"/stage/(wave+".json"))
    assert trace["winner"] is None
    assert set(trace["ordered"])=={r["name"] for r in trace["attempts"]}


if __name__=="__main__":
    p=ArgumentParser(description=__doc__)
    p.add_argument("--live",action="store_true")
    args=p.parse_args()
    require_exhaustion("first")
    generate("revision",entries(),args.live)
