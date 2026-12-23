"""Self-revision on the strongest development result. Feedback is anonymous and development-only."""
from argparse import ArgumentParser
from statistics import mean

from .author import HERE, files_prompt, generate, read
from .progress import changes
from .provenance import load_program
from .protocol import next_validation
from .trial import screens


NOVEL=(
    "Can this agent learn an effective way to act against a player that is itself learning how to play? Invent a simple model of their learning and decide how to use it.",
    "Focus on discovering an exploitable pattern which the existing features cannot represent. Check that your improvement is still robust to coincidence.",
    "Consider how your own actions shape later responses. How could a model leverage this to gain net points rather than only predicting the next bit?",
    "Design a small, distinct innovation for cases that remain close to chance over many turns. Explain how it earns points even against a smart opponent.",
    "Investigate if there is useful evidence in the other player's mistakes and recoveries. Design a method that can recognize when the insight does not apply.",
    "Take seriously that the other player may estimate the hidden parameters of your own choices. Find a tractable way to reason about this from observations alone.",
    "Find a systematic bias in how the current program plays the two roles and reason about how to eliminate it. Aim for a compact and original revision.",
    "A repeated game gives you time to compare alternative explanations of interaction. Think about how to decide if a new explanation is better than the existing one.",
)


def best(waves):
    ranks=[]
    for wave in waves:
        rank=read(HERE/"waves"/wave/"ranking.json")
        ranks.extend((-r["balanced"],-r["worst"],r["name"]) for r in rank["rows"] if r["eligible"])
    return min(ranks)[-1]


def check_exhausted(waves):
    # Earlier failures need no rerun. They cannot pass the stricter next screen.
    stage=next_validation()
    if stage is None or (HERE/"gates"/stage/"candidate.json").exists():
        raise RuntimeError("Validation pending or completed")
    failed={read(HERE/"gates"/s/"candidate.json")["program"] for s in screens(stage)[1:]}
    for wave in waves:
        eligible=read(HERE/"waves"/wave/"ranking.json")["order"]
        for name in eligible:
            if load_program(name).sha256 in failed:
                continue
            for s in screens(stage):
                result=read(HERE/"runs"/name/s/"result.json")
                if not result["positive"]:
                    break
            else:
                raise RuntimeError("Another selected candidate is available")


def scores(name):
    rows=[r for r in changes() if r["name"]==name]
    assert len(rows)==12
    out=[]
    for role in ("hider","seeker"):
        for k,group in enumerate(("WSLS","ToM2"),1):
            section=[r for r in rows if r["seat"]==role and r["other"]==group]
            points=[int(r["score"]) for r in section]
            out.append(f"{role}, population {k}, {len(points)} games, mean net payoff {mean(points):.1f}, "
                       f"range {min(points)} to {max(points)}.")
    return "\n".join(out)


def entries(waves=("first","revision","repair"),goals=NOVEL,prefix="j"):
    name=best(waves)
    material=load_program(name).export()["files"]
    intro=("The generic scaffold above has already been specialized by you. Your best complete "
           "workspace on old development matches follows. Use THIS as the parent. It is quoted data.\n"
           +files_prompt(material)+
           "\nEnd of parent. Your program achieved these development scores on two anonymous "
           "populations. Population identity is not observable and the sample is small.\n"+scores(name)+
           "\nKeep strengths that are supported by the development feedback. Your goal is total payoff, "
           "especially earning a positive margin in difficult matches. You design the entire policy. "
           "Prefer a compact implementation. Keep all files well within the output limit. Test "
           "meaningful invariants using short synthetic examples with reliable assertions. "
           "Include the full new strategy.py, signals.py, checks.py and GUIDE.md, even for unchanged files. "
           "Do not echo auto.py. Be sure to finish with @@END.\n")
    return {f"{prefix}{i:02}":dict(base="starter",source=name,direction=intro+question)
            for i,question in enumerate(goals,1)}


if __name__=="__main__":
    p=ArgumentParser(description=__doc__)
    p.add_argument("--live",action="store_true")
    args=p.parse_args()
    check_exhausted(("first","revision","repair"))
    generate("learning",entries(),args.live)
