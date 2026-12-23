"""Lock the existing P65 checkpoints and fill in the six RHS repetition-1 trials."""
from concurrent.futures import ThreadPoolExecutor
from statistics import fmean
import json

from reports.SocialExec_20261220.p65.diagnose import load_case, replay
from reports.SocialExec_20261220.p65.evaluate import play, signature
from reports.SocialExec_20261220.p65.verify import image_id
from .core import P65, HERE, RUN, ROOT, PRIOR, GAMES, BATCHES, frozen, cases, work, read, sha256_file, canonical, save_table


def score(case,base):
    t=case["task"]
    game=case["game"]
    name=PRIOR[game]
    template=work(name)
    if game=="rhs" and case["batch"]=="added":
        path=RUN/"initial"/(canonical(case["pair"])[:16]+".json")
        args=dict(sha256=template.sha256,pair=case["pair"],image=base["image"],runner=signature())
        if path.is_file():
            r=read(path)
            assert all(r[k]==v for k,v in args.items())
        else:
            r=dict(**args,**play(t,name,base["image"]))
            r=json.loads(json.dumps(r))
            frozen(path,r)
        origin="p66"
    else:
        r=load_case(t,base["versions"][name]["arm"],base)
        origin="p65"
    assert r["sha256"]==template.sha256 and r["pair"]==case["pair"] and not r["error"]
    assert r["details"][0]["native_match"]
    if game=="rhs":
        replay(t,r)
    row=dict(game=game,batch=case["batch"],name=name,pair=case["pair"],source=origin,sha256=template.sha256,
             text=case["text"],score=r["score"],delta=r["score"]-case["text"],actions=len(r["details"]),
             end=r["status"],trajectory=canonical([x["report"] for x in r["details"]]))
    print(name,t["item_id"],t["evaluated_seat"],t["repeat"],row["delta"],flush=True)
    return row


def main():
    base=read(P65/"sealed.json")
    assert image_id()==base["image"] and signature()==base["runner"]
    assert all(sha256_file(ROOT/k)==v for k,v in base["inputs"].items())
    frozen(HERE/"starting.json",dict(programs={g:work(n).sha256 for g,n in PRIOR.items()},
                                    inputs=sha256_file(HERE/"conditions.json"),image=base["image"]))
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs=[pool.submit(score,x,base) for x in cases()]
        rows=[j.result() for j in jobs]
    save_table(HERE/"starting.csv",rows)
    for g in GAMES:
        print(g,[(b,fmean(x["delta"] for x in rows if (x["game"],x["batch"])==(g,b))) for b in BATCHES])


if __name__=="__main__":
    main()
