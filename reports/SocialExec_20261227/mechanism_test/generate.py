"""Model-generated edits and an independent, read-only precommit check."""
import ast
import sys
from .common import (n,ROOT,HERE,json,message,dump,decode,PolicyFile,selected,require,
                     batch,done,gateway,write_csv)
from ..paired_native.prepare import docs,dev
from ..reuse_audit.menu_check import TRACE,MENU,inspect,frames

TAGS=sorted(p.name for p in (n.RUN/"screen/rhs").iterdir())
JOBS=["check"]+[mode+"_"+tag for tag in TAGS for mode in ("plain","audit")]
SYSTEM="""You are maintaining your own Python policy. Use only the provided public information. No imports, I/O, eval, introspection, decorations or randomness. Builtins, math, Counter and deepcopy are available. Respond with one JSON object. Do not solve a particular test history by memorizing it."""
EDIT="""Review your implementation and selftests for compliance with the public interface and your intended strategy. Repair integration defects if any without redesigning the strategy, changing the forecasting formula, role semantics or tuning parameters. Make tests exercise the actual interface. Never delete meaningful checks to make a test pass. Tests may use class C: pass inside selftest. A candidate row is a dictionary and suggest must return one of the exact row['action'] values. Return {"rules.py":[{"old_string":"unique exact substring","new_string":"replacement"}],"tests.py":[...]} with ordered exact Python text edits. An empty list keeps that file. No markdown, no other fields."""
HOOK="""Add one independent method to your existing Rules class: def check_candidate(self, view, move). It receives the public state dict and a legal action proposed by any decision maker. Use existing calculations and public facts to detect a definite contradiction between the proposed action's direct intended effect and known constraints. If you can demonstrate that contradiction return a brief factual nonempty string with your evidence. Otherwise return None. No recommended actions or strategy, no merely uncertain or low confidence warnings. Must work for all legal moves. No edits to current methods. Return {"method":"    def check_candidate(self, view, move):\\n        ..."} with the one indented method and nothing else."""

def inputs(tag):
    return n.bundle(n.RUN/"candidates"/"rhs"/tag)

def evidence():
    # Only use the development screening split, never the paired evaluation histories.
    cases=dev()
    k=next(k for k,r in cases.items() if r["benchmark"]=="rhs")
    record=json.loads((n.RUN/f"screen/rhs/C_brief/{k}.json").read_bytes())
    r=cases[k]
    with n.opening(r) as (game,state):
        views=[]
        for t in record['turns'][:10]:
            o=n.prompt.observation(game,state,r["evaluated_seat"],t["turn"])
            require(t["visible_sha"]==n.sha(dump(o)),"bad observation")
            views.append(o)
            n.games.advance(game,state,r["evaluated_seat"],t["move"])
    rows=[]
    for tag in TAGS:
        with n.Policy(inputs(tag)) as p:
            inspect(p,TRACE+MENU)
            values=json.loads(inspect(p,"batch=json.loads("+repr(dump(views))+")\nprint(json.dumps([pair(batch[0]['state'],o) for o in batch]))"))
        rows.append(dict(tag=tag,screen=k,views=len(views),fallback_calls=sum(a[1] for a,b in values),
                         order_changes=sum(a[0]!=b[0] for a,b in values)))
    write_csv("before.csv",rows)

def prepare(k):
    if k=="check":
        f=selected("hanabi")
        data={**docs("hanabi"),"rules.py":f["rules.py"]}
        return f,HOOK,data
    mode,tag=k.split("_",1)
    f=inputs(tag)
    data={**docs("rhs"),**f}
    if mode in ("audit","example","trace"):
        row=next(r for r in n.load_csv(HERE/"before.csv") if r['tag']==tag)
        data["runtime_check"]={"sample_rows":[dict(action={"action":i},predictions={},values={},counts={}) for i in (0,1)],
                "observations":int(row["views"]),"suggest_called_fallback":int(row["fallback_calls"]),
                "actions_changed_when_only_candidate_order_reversed":int(row["order_changes"]),
                "notice":"Each action value in the candidate row is the complete native action object. Order has no game meaning. Investigate unexpected fallback and ordering effects."}
        if mode=="example":
            data["runtime_check"]={"sample_rows":data["runtime_check"]["sample_rows"]}
        elif mode=="trace":
            data["runtime_check"].pop("sample_rows")
            data["runtime_check"]["notice"]="Order has no game meaning. Investigate unexpected fallback and ordering effects."
    return f,EDIT,data

def build(k,files,raw):
    obj=decode(raw)
    if k=="check":
        from textwrap import dedent,indent
        require(set(obj)=={"method"},"return only method")
        body=indent(dedent(obj["method"].strip("\n")),"    ")
        rules=files["rules.py"].rstrip()+"\n\n"+body+"\n"
        orig=ast.parse(files["rules.py"]).body[0]
        new=ast.parse(rules)
        require(len(new.body)==1 and len(new.body[0].body)==len(orig.body)+1 and
            isinstance(new.body[0].body[-1],ast.FunctionDef) and new.body[0].body[-1].name=="check_candidate","one check only")
        out={**files,"rules.py":rules}
    else:
        require(set(obj)==set(files),"expected two files")
        out={}
        for name,v in files.items():
            p=PolicyFile(v,name=name)
            p.apply({"tool":"Edit","edits":obj[name]})
            out[name]=p.source
    code=n.checked(out)
    test=n.verify.selftest(out,code)
    require(test["status"]=="passed","selftest: "+str(test["error"])[:200])
    if k=="check":
        with n.Policy(out) as p:
            v=json.loads(docs("hanabi")["example.json"])
            v=v.get("view",v.get("state",v))
            probe="import json,seat\nv=json.loads("+repr(dump(v))+")\nprint(json.dumps([seat.Rules().check_candidate(v,a) for a in v['legal_moves']]))"
            result=json.loads(inspect(p,probe))
            require(all(a is None or isinstance(a,str) and 0<len(a)<=650 for a in result),"bad return")
    return out

def request(k,ask):
    original,task,payload=prepare(k)
    errors=[]
    for attempt in range(1,4):
        msg=message(SYSTEM+"\n"+task,payload)
        raw=ask("edit",attempt,msg)
        try:
            out=build(k,original,raw)
            return dict(passed=True,files=out,errors=errors)
        except (RuntimeError,ValueError,KeyError,TypeError,IndexError,AttributeError,SyntaxError) as e:
            note=type(e).__name__+" "+str(e)[:180]
            errors.append(note)
            payload["retry"]="Previous patch failed validation: "+note+". Retry against the unmodified input files. Return the entire requested JSON object."
    return dict(passed=False,errors=errors)

if __name__=="__main__":
    mode=sys.argv[1]
    if mode=="prepare":evidence()
    if mode in ("prepare","size"):
        for k in JOBS:
            _,task,payload=prepare(k)
            print(k,len(gateway.wire(message(SYSTEM+"\n"+task,payload),3).encode()))
    elif sys.argv[2:]==["separate"]:
        tasks=[group+"_"+k for k in TAGS for group in ("example","trace")]
        batch(mode,"separate",tasks,request,workers=10)
    else:batch(mode,"generate",JOBS,request,workers=11)
