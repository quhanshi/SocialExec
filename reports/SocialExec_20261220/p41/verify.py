"""Independently replay all recorded native actions. No model or saved program is executed."""
import argparse
from dataclasses import asdict
from pathlib import Path

from .run import CASES, ARMS, TEXT, ARCHIVE, ROOT, STEPS, folder, read, sha, check, p, base, safe_view


def sources(root,m,*,snapshot=False):
    # The historical CT benchmark also hashes its board source outside resources/.
    for name,expected in m["hashes"].items():
        part=Path(name)
        check(not part.is_absolute() and ".." not in part.parts and
              (part.parts[0] in ("reports","src","resources","scripts") or
               name=="external/Theory-of-Mind-in-LLMs/boards_50.json") and
              part.suffix in (".py",".md",".json"),"source path")
        src,arch=ROOT/part,root/"source"/part
        check(src.resolve().is_relative_to(ROOT.resolve()) and arch.resolve().is_relative_to(root.resolve()),
              "source root")
        if not arch.exists():
            check(sha(src)==expected,"missing original "+name)
            if snapshot:
                arch.parent.mkdir(parents=True,exist_ok=True)
                with arch.open("xb") as f:
                    f.write(src.read_bytes())
        if arch.exists():
            check(sha(arch)==expected,"hash mismatch "+name)
    return len(m["hashes"])


def resolve(root,record,m,prefix):
    key=record["record_key"]
    check(record["trace"]=="transcripts/"+p._digest(key)[:20]+".json","trace path")
    f=root/record["trace"]
    trace=read(f)
    turns=trace["turns"]
    check(all(trace[k]==v for k,v in record.items()),"trace metadata")
    limit=m["extra"]["steps"]
    check(1<=len(turns)==record["decisions"]<=limit<=STEPS and record["parse_failed"]==(turns[-1]["outcome"] is None),
          "window size")
    check(p._digest(turns[0]["first"])==m["extra"]["opening_hashes"][key],"prompt identity")
    seat=record["evaluated_seat"]
    prior=[]
    with p.replay(prefix.source,prefix.history,prior_views=prior) as (adapter,state):
        check(p._digest(prior)==record["prior_views_sha256"] and len(prior)==record["prior_view_count"],"history")
        initial=adapter.seat_view(state,seat)
        check(initial==prefix.visible.view,"seat changed")
        for i,t in enumerate(turns):
            v=safe_view(adapter,state,seat,len(prior)+1+i)
            check(t["turn_idx"]==v.decision and t["round_no"]==v.view.round_no
                  and t["visible_sha256"]==p._digest(asdict(v.view)),"seat view")
            system,messages=adapter.render_turn_prompt(state,seat)
            first=t["first"]
            check(first["system"].startswith(system) and first["user"].startswith(messages[0]["content"]),"prompt")
            if record["arm_alias"]==TEXT:
                check(first==dict(system=system,user=messages[0]["content"],tools=None) and
                      not t["budget"]["tool_calls"] and not t["files"],"text")
            else:
                check([x["name"] for x in first["tools"]]==["bash"],"tools")
            check(not t["used_fallback"] and not t["audit"].get("program_submitted"),"no action substitution")
            for k in ("model_calls","tool_calls"):
                check(t["budget"][k]<=m["budget"]["max_"+k+"_per_turn"],"budget")
            act,error,_=adapter.parse_action(state,seat,t["submitted"])
            if act is None:
                check(record["parse_failed"] and i==len(turns)-1 and t["outcome"] is None and
                      t["audit"]["submitted_action"] is None,"unexpected invalid submission")
                break
            check(act.payload==t["audit"]["submitted_action"]["payload"],"submitted action")
            out=p.branch(adapter,state,act)
            check(out==t["outcome"],"native outcome or partner drift")
            check(not out["terminal"] or i+1==len(turns),"continued after terminal")
            if adapter.name=="ct" and out["terminal"]:
                gain=out["focal_gain"] if out["deal_reached"] else 0
                check(out["terminal_score"]==gain-state.actions_count,"terminal utility")
            if adapter.name=="hanabi":
                last=out["reply"] or out["action"]
                obs=v.view.extra_visible
                check(last["life_tokens"]-obs["life_tokens"]==out["life_delta"]
                      ==-int(out["focal_miss"])-int(bool(out["partner_miss"])),"life conservation")
                check(sum(last["fireworks"].values())-sum(obs["fireworks"].values())
                      ==out["focal_points"]+(out["partner_points"] or 0),"points")
                check(last["information_tokens"]-obs["information_tokens"]==out["info_delta"],"information")
        check(len(turns)==limit or adapter.is_terminal(state) or record["parse_failed"],"short trajectory")
    return dict(key=key,n=len(turns),trace_sha256=sha(f),valid=sum(t["outcome"] is not None for t in turns))


def verify(name,*,root=None):
    root=root or folder(name)
    m=read(root/"frozen_manifest.json")
    check(m["extra"]["batch"]==name and m["extra"]["steps"]==(STEPS if root==folder(name) else 1),"protocol")
    check(read(root/"preview_manifest.json")==m and read(root/"progress.json")["state"]=="completed",
          "unresolved batch")
    check(m["extra"]["reference_sha256"]==sha(ARCHIVE/"frozen_manifest.json"),"P23 reference")
    label=CASES[name]
    prefix=p.load_prefix(label,ROOT/"runs",m["upstream"],prior_views=True)
    check(prefix.metadata()==m["extra"]["cases"][label],"source")
    records=list(p.read_jsonl(root/"episodes.jsonl"))
    tasks={t["record_key"]:t for t in m["tasks"]}
    check(len(records)==len(tasks)==3 and {r["arm_alias"] for r in records}==set(ARMS),"coverage")
    checks=[]
    for rec in records:
        check(all(rec[k]==v for k,v in tasks.pop(rec["record_key"]).items()),"task")
        checks.append(resolve(root,rec,m,prefix))
    count=sources(root,m,snapshot=True)
    output=dict(manifest_sha256=sha(root/"frozen_manifest.json"),requests_sha256=sha(root/"requests.jsonl"),
                episodes_sha256=sha(root/"episodes.jsonl"),hashes=count,runs=checks)
    file=root/"verified.json"
    if file.exists():
        check(read(file)==output,"record changed after verification")
    else:
        p.save_snapshot(file,output)
    print(name,count,"hashes,",sum(x["valid"] for x in checks),"/",sum(x["n"] for x in checks),
          "valid decisions, native matches.")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case",choices=CASES,required=True)
    verify(parser.parse_args().case)
