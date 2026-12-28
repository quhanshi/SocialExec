"""One treatment: a task-independent reminder about using the existing tools."""
import json,sys
from .common import (PANEL,batch,n,selected,Delegated,require,dump)
from ..paired_auto.checks import check_turns

SKILL="""
Workspace practice:
1. Identify a recurring pattern and a plausible alternative. Choose an observation that could distinguish them. Avoid overinterpreting a short run.
2. Before acting, compare your proposed action with the current recommendation. Predict under the move you actually choose. Do not alter probabilities to delay review.
3. If you have a future commitment, register a trigger, expiry and intended response in plan. Consider encoding reusable decisions in rules.py. Keep a rule that already fits.
4. Use Edit for a reusable correction. Check a matching and nonmatching case. Use move="run" to apply runnable advice now. A one-off manual choice need not keep every following turn manual. Decide auto independently for later turns based on the evidence and the review triggers.
5. On handoff, compare what happened with your earlier expectations. Distinguish an isolated miss from a persistent problem. Keep, revise or revert according to evidence. A review by itself does not mean the policy failed."""

class WithSkill(Delegated):
    def rule(self):
        return super().rule()+"\n"+SKILL

def play(k,request):
    row=PANEL[k]
    game=row["benchmark"]
    files=selected(game)
    def call(key,t,i,msg):
        require(key==k and msg[0]["content"].endswith(SKILL),"missing instruction")
        return request("decision"+str(i),t,msg)
    c=WithSkill(game,k,files,call)
    d=n.play(row,files,c,c.settle)
    check_turns(d,row)
    return d

def jobs(which):
    base=[k for k in PANEL if k.startswith("hanabi") and int(k[-2:])<=12]
    if which=="first":return base+["ct01","ct02","rhs01","rhs02"]
    if which=="rest":return [k for k in PANEL if k not in jobs("first")]
    if which=="all":return list(PANEL)
    return [which]

if __name__=="__main__":
    mode,which=sys.argv[1:3]
    if mode=="smoke":
        n.plan.check_images()
        d=play(which,lambda *a:dump(dict(move="run",auto=True,basis="fixture")))
        expected=json.loads((n.RUN/f"pure/{which}.json").read_bytes())
        require([s["move"] for s in d["turns"]]==[s["move"] for s in expected["turns"]],"smoke")
        print(which,"all-run",len(d["turns"]),d["score"])
    else:batch(mode,"skill",jobs(which),play,workers=16 if mode=="live" else 5)
