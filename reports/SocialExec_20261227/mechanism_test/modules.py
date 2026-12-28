"""Post hoc diagnostic: replay the same version choices with only the predictor swapped."""
from statistics import mean
from .common import n, ROOT,HERE,sha,dump,json,require,write_csv
from .shadow import files,function_body,forks
from .summary import effect

def hybrid():
    src=files()
    code=src["current"]["rules.py"]
    cur=function_body(code,"_predict_opp1")
    old=function_body(src["previous"]["rules.py"],"_p1")
    # Keep the current argument signature. Only the old forecast expression and its body move.
    require(cur.splitlines()[0]=="def _predict_opp1(self, my, opp):" and
            old.splitlines()[0]=="def _p1(self, opp):" and code.count(cur)==1,"unrecognized method")
    swapped=code.replace(cur,cur.splitlines()[0]+"\n"+old.split("\n",1)[1])
    for name in ("suggest","_hash01","_extract_history","fallback"):
        require(function_body(swapped,name)==function_body(code,name),"action path changed")
    bundle={**src["current"],"rules.py":swapped}
    check=n.verify.selftest(bundle,n.checked(bundle))
    print("original tests on hybrid",check["status"],str(check["error"])[:120],flush=True)
    n.freeze(ROOT/"forecast_test.json",dict(version=sha(swapped),status=check["status"]))
    return bundle

def report():
    n.plan.check_images()
    h=hybrid()
    forks(24)
    forks(24,h)
    native={r["key"]:r for r in n.load_csv(HERE/"repeat.csv") if r["tag"]=="audit" and r["key"].startswith("R")}
    rows=[]
    for r in n.load_csv(HERE/"shadow.csv"):
        if r["branch"]!="native":continue
        k=r["key"]
        full,pred=[json.loads((ROOT/f"{folder}/{k}.json").read_bytes()) for folder in ("reverts","forecast_only")]
        require(full["pair"]==pred["pair"] and full["current"]==pred["current"]==float(native[k]["score"]) and
                full["moves"][:25]==pred["moves"][:25] and sha(h["rules.py"])==pred["version"],"wrong hybrid")
        row=dict(key=k,seed=native[k]["seed"],seat=native[k]["seat"],keep=full["current"],
                 revert=full["previous"],predictor=pred["previous"])
        for arm in ("plain","evidence"):
            if r[arm]:
                require(float(r[arm+"_score"])==full[r[arm]],"wrong score")
                row[arm+"_file"]=full[r[arm]]
                row[arm+"_predictor"]=pred[r[arm]]
        rows.append(row)
    chosen=[r for r in rows if "plain_file" in r and "evidence_file" in r]
    require(len(rows)==48 and len(chosen)==16,"incomplete panel")
    write_csv("modules.csv",rows)
    stats=[]
    for subset,tests in [(rows,[("predictor","revert"),("predictor","keep"),("revert","keep")]),
            (chosen,[("plain_predictor","plain_file"),("evidence_predictor","evidence_file"),
                ("evidence_predictor","plain_predictor"),("evidence_file","plain_file"),("evidence_predictor","keep")])]:
        for a,b in tests:
            print(a,mean(r[a] for r in subset),b,mean(r[b] for r in subset))
            stats.append(effect(a+"_vs_"+b,[(r["seed"],r[a]-r[b]) for r in subset]))
    write_csv("module_contrasts.csv",stats)

if __name__=="__main__":report()
