"""Reuse the preceding review's exact fixture inputs. No new test cases or model calls."""
import csv
import json
import subprocess
from .revise import HERE,ROOT,require,sha,review
from .offline import modules

def check():
    files=review.HERE
    old=json.loads((files/"checks.json").read_bytes())
    rows=list(csv.DictReader((HERE/"usage.csv").open(encoding="utf-8-sig")))
    snippets={}
    for r in rows:
        name=r["name"]
        stage,letter=name.split("/")
        if r["status"]=="accepted":
            src=(HERE/r["source"]).read_text(encoding="utf8")
            require(sha(src)==r["source_sha"],"changed revision")
        else:
            src=(review.old.HERE/"drafts"/f"{stage}_table{letter}.py.txt").read_text(encoding="utf8")
            require(sha(src)==r["prior_sha"],"changed original")
        bundle=modules(src)
        snippets[name]=bundle["generated"]
    code = """import types,sys,json
from types import SimpleNamespace
policies={}
def add(name,src):
    mod=types.ModuleType(name)
    sys.modules[name]=mod
    exec(compile(src,name+".py","exec"),mod.__dict__)
    return mod
"""
    for name in ("fallback_hook","starter"):
        code+=f"add({name!r},{bundle[name]!r})\n"
    for name,text in snippets.items():
        code+=f"policies[{name!r}]=add({name!r},{text!r}).Rules\n"
    code+=(files/"fixtures.py").read_text(encoding="utf8")
    image="sha256:"+review.old.plan.IMAGES[review.old.plan.IMAGE]
    cmd=["docker","run","--pull=never","--rm","-i","--network=none","--read-only","--cap-drop=ALL",
         "--security-opt=no-new-privileges","--pids-limit=24","--memory=256m","--cpus=1",
         "--user=65534:65534","--workdir=/tmp","--entrypoint=python",image,"-I","-B","-S","-"]
    p=subprocess.run(cmd,input=code.encode(),capture_output=True,timeout=100)
    require(p.returncode==0,p.stderr.decode(errors="replace")[-700:])
    new=json.loads(p.stdout)
    pairs={}
    for r in rows:
        name=r["name"]
        if not r.get("source"):
            continue
        def collect(checks):
            return dict(example=next(e["actual"] for e in checks["examples"] if e["program"]==name),
                        **{k:v for k,v in checks["extra"].items() if k.startswith(name+"_")})
        pairs[name]=[collect(old),collect(new)]
    (HERE/"old_checks.json").write_text(json.dumps(pairs,indent=2,ensure_ascii=False)+"\n",encoding="utf8")
    print(json.dumps(pairs,ensure_ascii=False))

if __name__=="__main__":
    check()
