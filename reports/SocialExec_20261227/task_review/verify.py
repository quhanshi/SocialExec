"""Only the isolated Python guest receives executable drafts. No game or environment is loaded."""
import csv
import json
from pathlib import Path
import subprocess
from .review import HERE, ROOT, old, require, sha

def verify():
    require((ROOT/"CLOSED").exists(), "review not sealed")
    base = (HERE.parent.parent/"SocialExec_20261226/template_review/full/starter.py").read_text(encoding="utf8")
    hook = (HERE.parent/"template_v4/fallback.py").read_text(encoding="utf8")
    code = base + "\n" + hook + """
from collections import Counter
from types import SimpleNamespace
import math
import json
choose_fallback = choose
Program.choose_fallback = staticmethod(choose)
def public_attr(obj, key, *default):
    if not isinstance(key, str) or key.startswith("_"):
        raise ValueError("public attributes only")
    return builtin_getattr(obj, key, *default)
builtin_getattr = getattr
getattr = public_attr
policies = {}
"""
    with (HERE/"usage.csv").open(encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            label = row["program"]
            stage, letter = label.split("/")
            require(stage in ("pure","brief") and letter in old.IDS, "unexpected policy")
            path = old.HERE/"drafts"/f"{stage}_table{letter}.py.txt"
            text = path.read_text(encoding="utf8")
            require(sha(text) == row["source_sha256"], "draft changed")
            code += "\n" + text + "\npolicies[" + repr(label) + "] = Rules\n"
    code += (HERE/"fixtures.py").read_text(encoding="utf8")
    pinned = "sha256:" + old.plan.IMAGES[old.plan.IMAGE]
    cmd = ["docker","run","--pull=never","--rm","-i","--network=none","--read-only","--cap-drop=ALL",
           "--security-opt=no-new-privileges","--pids-limit=24","--memory=256m","--cpus=1",
           "--user=65534:65534","--workdir=/tmp","--entrypoint=python",pinned,"-I","-B","-S","-"]
    result = subprocess.run(cmd, input=code.encode(), capture_output=True, timeout=65)
    if result.returncode:
        raise RuntimeError(result.stderr.decode(errors="replace")[-650:])
    checks = json.loads(result.stdout)
    require(len(checks["examples"])==6, "missing example")
    (HERE/"checks.json").write_text(json.dumps(checks,ensure_ascii=False,indent=2)+"\n",encoding="utf8")
    print(json.dumps(checks,ensure_ascii=False))

if __name__ == "__main__":
    verify()
