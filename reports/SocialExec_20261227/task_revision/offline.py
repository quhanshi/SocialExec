"""Compare each version on the original observations. Outputs cannot affect future inputs."""
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
import base64
import csv
import json
from pathlib import Path
import subprocess
import zlib
from .evidence import save,play
from .snapshots import records
from .revise import HERE,ROOT,require,sha,dump,review

TEMPLATE=HERE.parent.parent/"SocialExec_20261226/template_review"


def modules(source):
    require(play.source(dump({"code":source}))==source,"source mismatch")
    files={}
    for rel in ("full/episode.py","full/starter.py","parts.py","interaction.py"):
        data=(TEMPLATE/rel).read_text(encoding="utf8")
        files[Path(rel).stem]=data.replace("from ..interaction import","from interaction import").replace(
                "from ..parts import","from parts import")
    files["starter"]+="\nfrom fallback_hook import choose_fallback\nProgram.choose_fallback = staticmethod(choose_fallback)\n"
    files["fallback_hook"]=(HERE.parent/"template_v4/fallback.py").read_text(encoding="utf8")+play.TRACE.decode()
    files["generated"]=("from starter import Program\nfrom copy import deepcopy\nfrom collections import Counter\n"
                       "import math\nfrom fallback_hook import choose_fallback, public_attr as getattr\n"+source)
    return files


def guest(inputs,source):
    contents=modules(source)
    code="files="+repr(contents)+"\npacked="+repr(base64.b64encode(inputs))+"\n"+(HERE/"guest.py").read_text(encoding="utf8")
    pinned="sha256:"+review.old.plan.IMAGES[review.old.plan.IMAGE]
    cmd=["docker","run","--pull=never","--rm","-i","--network=none","--read-only","--cap-drop=ALL",
         "--security-opt=no-new-privileges","--pids-limit=24","--memory=256m","--cpus=1",
         "--user=65534:65534","--workdir=/tmp","--entrypoint=python",pinned,"-I","-B","-S","-"]
    p=subprocess.run(cmd,input=code.encode(),capture_output=True,timeout=150)
    require(p.returncode==0,p.stderr.decode(errors="replace")[-700:])
    return json.loads(p.stdout)


def version(n,stage,letter,src,inputs):
    dst=ROOT/"measured"/f"{stage}_{letter}_{n}.json"
    digest=sha(dump(modules(src))+(HERE/"guest.py").read_text(encoding="utf8")+sha(inputs))
    if dst.exists():
        result=json.loads(dst.read_bytes())
        require(result["digest"]==digest,"stale cache")
        return result
    result=dict(guest(inputs,src),digest=digest)
    dst.write_text(dump(result),encoding="utf8")
    return result


def check(row):
    stage,letter=row["name"].split("/")
    old=(review.old.HERE/"drafts"/f"{stage}_table{letter}.py.txt").read_text(encoding="utf8")
    require(sha(old)==row["prior_sha"],"input changed")
    data=(ROOT/"inputs"/f"{stage}_{letter}.z").read_bytes()
    views=json.loads(zlib.decompress(data))
    previous=version("old",stage,letter,old,data)
    require(previous["selftest"]=="ok","original selftest error")
    after=None
    if row["status"]=="accepted":
        new=(HERE/row["source"]).read_text(encoding="utf8")
        require(sha(new)==row["source_sha"],"output changed")
        after=version("new",stage,letter,new,data)
    rows=[]
    count=0
    for path,states in zip(records(stage,letter),views,strict=True):
        rec=json.loads(path.read_bytes())
        history=[]
        for (v,events),t,old_fb in zip(states,rec["turns"],rec["fallback"],strict=True):
            history+=events
            require(sha(dump(dict(state=v,history=history)))==t["observation_sha256"],"changed snapshot")
            p=previous["records"][count]
            require(p["move"]==t["move"] and p["fallback"]==old_fb,"original decision drift")
            a=after["records"][count] if after else None
            count+=1
            legal=v["legal_moves"]
            first=t["move"]==legal[0]
            entry=dict(name=row["name"],case=rec["scenario"],turn=t["turn"],hash=t["observation_sha256"],
                      old=dump(t["move"]),old_fb=int(bool(old_fb)),old_first=int(first),
                      old_misfire=int(t["public_feedback"][0]["misfire"]),info=v["information_tokens"])
            if a is not None and "move" in a:
                require(a["move"] in legal,"illegal action")
                entry.update(new=dump(a["move"]),new_fb=int(bool(a["fallback"])),
                             new_first=int(a["move"]==legal[0]),changed=int(a["move"]!=t["move"]),
                             different_type=int(t["move"]["action_type"]!=a["move"]["action_type"]))
            elif a is not None:
                entry.update(error=a["error"])
            rows.append(entry)
    require(count==len(previous["records"]) and (not after or count==len(after["records"])),"size")
    summary=dict(name=row["name"],status=row["status"],original=count,assertions=row["assertions"])
    if after:
        failed=Counter(x["error"] for x in rows if x.get("error"))
        summary.update(selftest=after["selftest"],valid=count-sum(failed.values()),errors=dump(failed),
                       changed=sum(x.get("changed",0) for x in rows),different_type=sum(x.get("different_type",0) for x in rows),
                       old_fb=sum(x["old_fb"] for x in rows),new_fb=sum(x.get("new_fb",0) for x in rows))
    print(summary,flush=True)
    return summary,rows


if __name__=="__main__":
    require((ROOT/"CLOSED").exists(),"unsealed")
    (ROOT/"measured").mkdir(exist_ok=True)
    with (HERE/"usage.csv").open(encoding="utf-8-sig") as f:
        jobs=list(csv.DictReader(f))
    require(len(jobs)==6,"number of policies")
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(check,jobs))
    details=[row for _,rows in results for row in rows]
    require(len(details)==2614,"lost observations")
    save("summary",[summary for summary,_ in results])
    save("decisions",details)
