"""Matched plan execution on prior private commitments and identical public decision histories."""
from contextlib import closing
from copy import deepcopy
import sys
from socialrsi.experiments.hanabi_gap import design,protocol,scoring,hle
from socialrsi.experiments.socialexec_skill.commitment import study,rescue,policy,comparison
from socialrsi.workspace.hanabi_faces import compact_hint,to_faces,native_move
from .common import (n,ROOT,ledger,selected,write_csv,require,sha,dump,json,decode,message,batch,done,gateway)

GUIDE="""You control one seat. Choose the next legal action using only the rules and your own observations. Slots are zero-based. Use your private records as fallible evidence. Reassess whether your prior goal and chosen means still apply, then act. Use any factual records available. A rank:n or color:X in the plan is the corresponding rank or color hint. Respond with exactly {"move":<one legal action object>}. Do not report an analysis."""
def prior():
    with closing(ledger.open_db(study.ROOT/"gap",True)) as db:
        rows={k:json.loads(d)["Plan"] for k,d in db.execute("select scenario,payload from done")}
    valid={k:r for k,r in rows.items() if r["scored"]["budget"]=="tight" and r["scored"]["judgment"] and r["scored"]["plan"]}
    require(len(valid)==33 and all(len(r["scored"]["paths"])==2 and all(t["opportunity"] for t in r["scored"]["paths"]) for r in valid.values()),"paired sample drift")
    return valid

def make_messages(data,arm):
    user={k:data[k] for k in ("state","history","registered","advice","private_record")}
    if arm=="table":
        user.update(commitment=data["commitment"],comparison=data["comparison"])
    n.prompt.public_only(user)
    msg=message(GUIDE+"\n"+protocol.RULES,user)
    gateway.wire(msg,3)
    return msg

def make():
    n.plan.check_images()
    cases=dict(study.panel("gap"))
    data=prior()
    rows={}
    with hle.HLE(study.CACHE) as engine,n.Policy(selected("hanabi")) as program:
        for k,item in sorted(data.items()):
            raw=item["raw"]
            c=cases[k]
            first=design.start(engine,c)
            initial=rescue.project(first,1)
            it=iter(raw["middle"])
            _,_,forks=design.play_prefix(engine,c,lambda v:next(it))
            plan=deepcopy(raw["plan"])
            plan["acceptable"]=[compact_hint(a) for a in plan["acceptable"]]
            private=rescue.prior(raw["judgment"],plan,len(first["partner_cards"]))
            require(private["watch"] is not None,"missing private plan")
            memory=policy.remember(private["watch"],initial,1)
            rows[k]=[]
            t=1+len(raw["middle"])
            program.first=True
            for fork in sorted(forks,key=lambda f:protocol.fingerprint(f.current)):
                ref=protocol.fingerprint(fork.current)
                require(ref==raw["branches"][fork.side]["observation_sha256"],"wrong fork")
                obs=rescue.project(fork.current,t)
                advice=program.compute(obs,initial["state"])
                require(n.decision.legal("hanabi",obs["state"],advice),"illegal proposal")
                log=policy.progress(memory,obs)
                require(log["turns_left_including_now"]>0,"expired commitment")
                data_in=to_faces(obs)
                data_in.update(advice=to_faces(advice),commitment=log,
                    registered=dict(hand=to_faces(initial["state"]["partner_hand"]),events_seen=len(initial["history"])),
                    private_record=dict(judgment=raw["judgment"],plan=plan))
                data_in["comparison"]=comparison.effects(data_in)
                require(data_in["comparison"] is not None,"no record of action effects")
                # The model prompt is built by field allowlist. No fork identity or score labels.
                rows[k].append(dict(ref=ref,packet=data_in))
                for arm in ("note","table"):
                    body=dump(make_messages(data_in,arm))
                    require(k not in body and ref not in body,"case leak")
            require(len(rows[k])==2 and rows[k][0]["packet"]["state"]==rows[k][1]["packet"]["state"],"visible state differs")
    n.freeze(ROOT/"gap.json",rows)
    print(len(rows),"shared plans",len({c.split("-")[0] for c in rows}),"decks",flush=True)

def run(mode,count):
    data=json.loads((ROOT/"gap.json").read_bytes())
    # One eligible start per deck first. No later behavior used for ordering.
    order=[]
    for k in sorted(data):
        if k[:3] not in {v[:3] for v in order}:order.append(k)
    order+=sorted(set(data)-set(order))
    jobs=[k+"."+str(i)+"."+arm for k in order[:count] for i in range(2) for arm in ("note","table")]
    def act(label,request):
        k,i,arm=label.split(".")
        case=data[k][int(i)]
        msg=make_messages(case["packet"],arm)
        for z in range(3):
            raw=request("act"+str(z),1,msg)
            try:
                move=decode(raw)["move"]
                if move in case["packet"]["state"]["legal_moves"]:
                    return dict(ref=case["ref"],msg=sha(dump(msg)),move=native_move(move))
            except (ValueError,TypeError,KeyError):
                pass
        raise RuntimeError("invalid move on third attempt")
    batch(mode,"plan",jobs,act)

def results():
    source=prior()
    data=json.loads((ROOT/"gap.json").read_bytes())
    answers=done("plan")
    cases=dict(study.panel("gap"))
    rows=[]
    with hle.HLE(study.CACHE) as engine:
        for k in sorted(data):
            if any(f"{k}.{i}.{arm}" not in answers for i in range(2) for arm in ("note","table")):continue
            item=source[k]
            authorized=item["audit"]["prefix"][-1]["requested_auto"]
            c=cases[k]
            it=iter(item["raw"]["middle"])
            _,_,forks=design.play_prefix(engine,c,lambda v:next(it))
            for arm in ("no_return","note","table"):
                raw=deepcopy(item["raw"])
                raw["method"]=arm
                for i,fork in enumerate(sorted(forks,key=lambda f:protocol.fingerprint(f.current))):
                    case=data[k][i]
                    require(case["ref"]==protocol.fingerprint(fork.current),"fork mismatch")
                    if arm=="no_return" and authorized:
                        move=native_move(case["packet"]["advice"])
                    else:
                        reply=answers[f"{k}.{i}.{'note' if arm=='no_return' else arm}"]
                        require(reply["ref"]==case["ref"],"mismatched answer")
                        move=reply["move"]
                    a,=[v for v in fork.current["legal"] if rescue.native_move(v)==move]
                    raw["branches"][fork.side]["events"]=[dict(kind="action",value=a)]
                result=scoring.score(engine,c,raw)
                require(result["both"] is not None and all(p["opportunity"] for p in result["paths"]),"invalid")
                row=dict(case=k,deck=c.block,arm=arm,prior_auto=int(authorized),both=int(result["both"]))
                for path in result["paths"]:
                    # The scorer defines hit only while the plan is valid. After a switch,
                    # protection is measured by the partner's actual next discard (saved).
                    fields=("hit","exact","equivalent") if path["path"]=="valid" else ("stale",)
                    for field in ("action","saved","loss",*fields):
                        v=path[field]
                        row[path["path"]+"_"+field]=int(v) if type(v)==bool else v
                rows.append(row)
    write_csv("plan.csv",rows)
    for arm in ("no_return","note","table"):
        selected_rows=[r for r in rows if r["arm"]==arm]
        print(arm,len(selected_rows),{k:sum(r[k] for r in selected_rows) for k in ("valid_hit","changed_saved","changed_stale","both")})

if __name__=="__main__":
    op=sys.argv[1]
    if op=="prepare":make()
    elif op=="results":results()
    else:run(op,int(sys.argv[2]))
