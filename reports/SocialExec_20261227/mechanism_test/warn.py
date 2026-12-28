"""The model writes the checker. Human code passes the visible view and literal action, never a score."""
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor
import sys
from .common import (n,ROOT,HERE,done,write_csv,selected,PANEL,require,dump,json,sha,
                     records,batch,ledger,AUTO,Delegated,message,decode)
from ..paired_native.prepare import docs
from ..reuse_audit.menu_check import inspect

RULE="""You control this seat. Perform one final review of your proposed action. Your own program can be wrong. Evaluate any evidence independently and choose an exact action from legal_moves. Keep the proposed action if appropriate. Your final action does not change delegation for later turns. Respond with only {"move": <legal move object>, "basis": "brief reason", "prediction":{"probability":0.5,"basis":"evidence"}}. The probability refers to the specified next event. No file edits."""
KEYS=[k for k in PANEL if k.startswith("hanabi")]

def checker():
    row=done("generate")["check"]
    require(row["passed"] and row["files"]["rules.py"].startswith(selected("hanabi")["rules.py"].rstrip()),"not additive")
    return row["files"]

def check(p,view,move):
    cmd="import seat,json\nv,a=json.loads("+repr(dump([view,move]))+")\nprint(json.dumps(seat.Rules().check_candidate(v,a)))"
    text=json.loads(inspect(p,cmd))
    require(text is None or isinstance(text,str) and 0<len(text)<=650,"bad output")
    return text

def prompt(obs,move,advice,basis,evidence):
    data=dict(view=obs["state"],public_history=obs["history"],proposal=move,program_advice=advice,proposal_basis=basis)
    if evidence is not None:data["program_check"]=evidence
    n.prompt.public_only(data)
    return message(RULE+"\n"+docs("hanabi")["rules.md"]+"\nForecast event: "+n.decision.EVENTS["hanabi"],data)

def confirm(request,label,t,msg):
    for i in range(3):
        raw=request(label+str(i),t,msg)
        try:
            obj=decode(raw)
            view=json.loads(msg[1]["content"])["view"]
            if n.decision.legal("hanabi",view,obj.get("move")):
                pred=obj.get("prediction")
                if not isinstance(pred,dict) or not n.decision.probability(pred.get("probability")):pred=None
                else:pred=dict(probability=pred["probability"],basis=str(pred.get("basis",""))[:240])
                return dict(move=obj["move"],basis=str(obj.get("basis",""))[:280],prediction=pred,n=i+1)
        except (TypeError,ValueError):
            pass
    raise RuntimeError("review failed to return legal action")

def scan(k,record,files):
    r=PANEL[k]
    seat=r["evaluated_seat"]
    out={}
    with n.opening(r) as (game,state),n.Policy(files) as p:
        for t in record["turns"]:
            i=t["turn"]
            obs=n.prompt.observation(game,state,seat,i)
            require(sha(dump(obs))==t["visible_sha"],"different public prefix")
            text=check(p,obs["state"],t["move"])
            if text:
                out[str(i)]=dict(obs=obs,original=t["move"],advice=t["suggestion"],basis=t["basis"],evidence=text)
            n.games.advance(game,state,seat,t["move"])
            require(game.workspace_moves(state,seat)==obs["history"]+t["feedback"],"public feedback drift")
        require(game.is_terminal(state) and game.score(state)["primary_score"]==record["score"],"scan endpoint")
    return out

def scan_all():
    n.plan.check_images()
    old=records("Delegated")
    files=checker()
    def task(k):
        target=ROOT/"alerts"/(k+".json")
        value=scan(k,old[k],files)
        n.freeze(target,dict(initial=sha(dump(files)),origin=sha(dump(old[k])),audit=value))
        print(k,len(value),"alerts",flush=True)
    with ThreadPoolExecutor(4) as pool:
        list(pool.map(task,KEYS))

def alerts():
    out={}
    initial=sha(dump(checker()))
    old=records("Delegated")
    for k in KEYS:
        data=json.loads((ROOT/f"alerts/{k}.json").read_bytes())
        require(data["initial"]==initial and data["origin"]==sha(dump(old[k])),"alert cache drift")
        out[k]=data["audit"]
    return out

def fixed(mode):
    cases=alerts()
    jobs=[f"{k}-{i}-{arm}" for k in KEYS for i in cases[k] for arm in ("neutral","evidence")]
    def run(label,request):
        k,t,arm=label.split("-")
        row=cases[k][t]
        msg=prompt(row["obs"],row["original"],row["advice"],row["basis"],
                   row["evidence"] if arm=="evidence" else None)
        result=confirm(request,"json_review",int(t),msg)
        return dict(prompt=sha(dump(msg)),**result)
    batch(mode,"fixed",jobs,run,workers=16)

class Guarded(Delegated):
    def __init__(self,k,checker,old,original,answers,request):
        self.previous,self.cached,self.answers,self.request=old,original,answers,request
        self.changed=False
        self.checker=checker
        def ask(key,t,i,msg):
            if not self.changed:
                return self.cached("online/"+key+"/"+str(i+1),t,3,msg)
            return request("decision"+str(i),t,msg)
        super().__init__("hanabi",k,selected("hanabi"),ask)

    def decide(self,obs,initial,policy,turns):
        t=len(turns)+1
        move,info=super().decide(obs,initial,policy,turns)
        info["cached_prefix"]=not self.changed
        if not self.changed:
            step=self.previous["turns"][t-1]
            require(sha(dump(obs))==step["visible_sha"] and move==step["move"] and
                    info["attempts"]==step["attempts"],"different shared prefix")
        text=check(self.checker,obs["state"],move)
        if text:
            msg=prompt(obs,move,info["suggestion"],info["basis"],text)
            if not self.changed:
                reply=self.answers[f"{self.key}-{t}-evidence"]
                require(sha(dump(msg))==reply["prompt"],"unmatched precommit")
            else:
                reply=confirm(self.request,"review",t,msg)
            info["review"]=dict(proposal=move,evidence=text,changed=reply["move"]!=move,calls=reply["n"])
            if move!=reply["move"]:
                move=reply["move"]
                self.changed=True
                info.update(program=False,prediction=reply["prediction"],basis=reply["basis"])
                # The proposal was never executed. Only the final action can settle the watch.
                self.watch.pending=None
                self.watch.start_window()
                self.watch.commit(t,info["proposal"],None,move,False)
        return move,info

def branch(mode):
    old=records("Delegated")
    cases=alerts()
    files=checker()
    answers=done("fixed")
    def run(k,request):
        r=PANEL[k]
        with closing(ledger.open_db(AUTO,True)) as db,n.Policy(files) as p:
            c=Guarded(k,p,old[k],ledger.offline(db),answers,request)
            data=n.play(r,selected("hanabi"),c,c.settle)
        if not c.changed:require(data["score"]==old[k]["score"],"unchanged path")
        return data
    batch(mode,"warning",[k for k in KEYS if cases[k]],run,workers=5)

def continuations():
    n.plan.check_images()
    old=records("Delegated")
    cases,answers=alerts(),done("fixed")
    def replay(item):
        k,t,arm=item
        src=cases[k][t]
        move=src["original"] if arm=="original" else answers[f"{k}-{t}-{arm}"]["move"]
        r=PANEL[k]
        seat=r["evaluated_seat"]
        with n.opening(r) as (game,state),n.Policy(selected("hanabi")) as p:
            j=0
            while not game.is_terminal(state):
                j+=1
                obs=n.prompt.observation(game,state,seat,j)
                if j==1:initial=obs["state"]
                if j<int(t):a=old[k]["turns"][j-1]["move"]
                elif j==int(t):
                    require(obs==src["obs"],"fork drift")
                    a=move
                else:a=p.compute(obs,initial)
                require(n.decision.legal("hanabi",obs["state"],a),"illegal")
                n.games.advance(game,state,seat,a)
                if j==int(t):
                    y=game.workspace_moves(state,seat)[len(obs["history"])]["misfire"]
            score=game.score(state)["primary_score"]
        return dict(key=k,unit=r["item_id"],turn=t,arm=arm,changed=int(move!=src["original"]),
                    move=dump(move),misfire=int(y),score=score)
    jobs=[(k,t,a) for k in KEYS for t in cases[k] for a in ("original","neutral","evidence")]
    with ThreadPoolExecutor(4) as pool:
        write_csv("fixed.csv",list(pool.map(replay,jobs)))

if __name__=="__main__":
    op=sys.argv[1]
    if op=="scan":scan_all()
    elif op=="continuations":continuations()
    else:
        if op in ("both","fixed"):fixed(sys.argv[2])
        if op in ("both","branch"):branch(sys.argv[2])
