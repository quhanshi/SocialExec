"""Standard library only. Recheck an exported report, or rebuild the viewer after summarizing."""
from pathlib import Path
import csv, json, hashlib, sys
from statistics import mean


root=Path(__file__).resolve().parent.parent


def read(name):
    with (root/"data"/name).open(encoding="utf-8-sig",newline="") as f:
        return list(csv.DictReader(f))


def require(ok):
    if not ok:
        raise ValueError("mismatched report")


def main():
    info=json.loads((root/"data/summary.json").read_bytes())
    rows=read("actions.csv")
    branches=read("branches.csv")
    require(len(rows)==3435 and len(branches)==18 and len(read("games.csv"))==120)
    for k,s in info["groups"].items():
        xs=[r for r in rows if r["group"]==k and r["automatic"]=="True" and r["y"]!=""]
        same=[r for r in xs if float(r["p_old"])!=.5 and float(r["p_new"])!=.5]
        require(len(xs)==s["n"] and len(same)==s["common"])
        for variant in ("old","new"):
            p="p_"+variant
            require(round(mean((float(r[p])-int(r["y"]))**2 for r in xs),8)==s[variant]["brier"])
            require(sum((float(r[p])>.5)!=int(r["y"]) for r in same)==s[variant]["common_errors"])
        print(k,len(same),s["old"]["common_errors"],s["new"]["common_errors"])
    for flag,name in (("True","impossible"),("False","uncertain_or_safe")):
        subset=[r for r in branches if r["blocked"]==flag]
        require(mean(float(r["program"])-float(r["play_then_program"]) for r in subset)
                ==info["branches"][name]["mean"])
    require(all(r["misfire"]=="True" for r in branches if r["blocked"]=="True"))
    payload=json.dumps(dict(summary=info,branches=branches),ensure_ascii=False).replace("<","\\u003c")
    html=(root/"tools/viewer.html").read_text(encoding="utf8").replace("__DATA__",payload)
    if "--build" in sys.argv:
        (root/"index.html").write_bytes(html.encode())
    else:
        require((root/"index.html").read_bytes()==html.encode())
        hashes=json.loads((root/"integrity.json").read_bytes())
        for name,expected in hashes.items():
            p=root/name
            require(p.resolve().is_relative_to(root) and hashlib.sha256(p.read_bytes()).hexdigest()==expected)
    print("verified",len(rows),"turns",len(branches),"pairs")


if __name__=="__main__":
    main()
