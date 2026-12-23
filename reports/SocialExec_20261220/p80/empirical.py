"""Let the model infer decision rules from pooled anonymous development counts."""
from collections import Counter
from . import population, discovery
from .author import files_prompt
from .provenance import load_program

PRIOR_WAVES=discovery.PRIOR_WAVES+("discovery",)
GOALS=(
    "What regularities in these data are strong enough to act on? "
    "Design a simple evidence-based decision rule and address the risk that an opponent adapts.",
    "Think of your actions as inputs to a dynamical system. Try to maximize expected payoff "
    "over multiple remaining interactions by modeling responses.",
    "Explore what can be learned from differences across short histories. "
    "Focus especially on the hider, where systematic advantages may exist.",
    "Try a fast-learning approach for a mixed population. Account for how the other player "
    "interprets your own recent choices.",
    "Design a compact decision process that can exploit a small statistical edge repeatedly. "
    "Avoid allowing uncertainty about the exact magnitude to wipe out the effect.",
    "Study how a planned action affects expected payoffs conditional on recent experience. "
    "Find a way to steer play toward favorable conditions.",
    "How would a statistician leverage the signals in this sample on future games? "
    "Design a well-calibrated policy, and make your own decisions about quantities and estimation.",
    "Consider how to model and exploit an opponent with memory who is predicting your behavior. "
    "Favor distinct new ideas over the existing forecast combination.",
    "Assess whether the current program is exploiting the directional evidence. "
    "Devise a targeted improvement that works when the game involves mutual adaptation.",
    "Compare the predicted behavior of opponents under alternate hypotheses. "
    "Let your analysis of the sample inform an effective response on new games.",
    "Consider a simpler policy than the current one, with the goal of making high-return "
    "decisions even when the opponent is hard to identify.",
    "A fixed policy can induce selection bias in observations. "
    "How might you compensate for this and earn a reliable advantage against an adapting player?"
)


def groups():
    # Filter using only terminal public outcomes, never by opponent ID. Report both populations.
    all_counts=Counter()
    closer=Counter()
    seen_all=set()
    seen_close=set()
    for t,own,opp,net in population.records():
        for i in range(3,len(own)):
            prefix=(t["pair_key"],own[:i],opp[:i])
            ref=own[i-1]
            y=int(opp[i]!=ref)
            for counter,known,include in ((all_counts,seen_all,True),(closer,seen_close,abs(net)<25)):
                if not include or prefix in known:
                    continue
                known.add(prefix)
                for span in (2,3):
                    a="".join(str(int(x!=ref)) for x in own[i-span:i-1])
                    b="".join(str(int(x!=ref)) for x in opp[i-span:i])
                    counter[t["evaluated_seat"],a,b,y]+=1
    assert len(seen_all)==population.aggregate()["joined"]
    rows=[]
    for g in population.aggregate()["groups"]:
        role,a,b=g["role"],g["own"],g["other"]
        counts=[c[role,a,b,y] for c in (all_counts,closer) for y in range(2)]
        assert counts[:2]==[g["same"],g["different"]]
        if sum(counts[2:])>=12:
            rows.append((role,a,b,*counts))
    return rows


def evidence():
    rows=groups()
    assert len(rows)==80
    chunks=[]
    for role in ("hider","seeker"):
        for span in (2,3):
            values=[(a,b,s,d,cs,cd) for seat,a,b,s,d,cs,cd in rows if seat==role and len(b)==span]
            desc=f"Role {role}. Window {span}. Columns own,other,allSame,allDifferent,closeSame,closeDifferent."
            chunks.append("\n".join([desc]+[",".join(map(str,r)) for r in values]))
    return "\n".join(chunks)


def entries():
    counts=evidence()
    jobs={}
    for i,goal in enumerate(GOALS,1):
        job=dict(base="starter",feedback_source="pooled")
        intro="Independently specialize the generic template. "
        if i>4:
            name="i06" if i<=8 else "m01"
            prior=files_prompt(load_program(name).export()["files"])
            intro="Consider your previous model solution below as a starting point. It is quoted data.\n"+prior+"\n"
            job["source"]=name
        job["direction"]=intro+(
            "Here are anonymous empirical counts computed from old development games of your previous "
            "programs. These use only publicly observed action histories. They can inform your new solution. "
            "There are easy regular players and harder adaptive ones. No identity is available. "
            "The two sides choose simultaneously. Each sample predicts the OPPONENT's current action from "
            "completed rounds. Symmetry coding: take MY most recent previous action as reference. Every "
            "earlier bit equal to it is represented by 0, every different one by 1. In chronological order, "
            "own is my last W actions omitting the final reference bit (always 0); other is the opponent's "
            "last W completed actions encoded relative to the SAME reference. Same and Different count how "
            "often the opponent's NEXT action equalled or differed from my reference. All uses all recorded "
            "games. Close uses only historical games where both players won over 25 percent of rounds. "
            "Close is an outcome-selected SUBSET intended to highlight difficult situations. Each column pair "
            "excludes repeated identical histories. Rows from different windows overlap. These noisy data "
            "come from a limited set of earlier games, and behavior can change if policy changes.\n"
            +counts+"\nEnd of empirical review. You may infer simple principles or include learned statistics "
            "from these aggregates as priors, as you judge appropriate. Do not memorize any specific game. "
            "Keep high scores against regular players and aim to gain an advantage in difficult cases. "
            "You decide the algorithm, including whether and how to incorporate any evidence. "+goal+
            "\nBudget your reasoning and produce compact complete code. Include meaningful tests of the public "
            "contract and your calculations, avoiding brittle expectations. Return only the four complete "
            "editable files with their headers, no auto.py. End with @@END.")
        jobs[f"n{i:02}"]=job
    return jobs
