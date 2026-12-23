"""Fill the existing development cache for completed replies while other authors are pending."""
from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor, as_completed
from socialrsi.runtime.storage import run_lock

from .author import HERE, RUN, canonical, frozen, manifest, prompt, read
from .develop import check, development, one, retry_infrastructure, verify_runtime
from .provenance import load_program, rebuild


def warm(wave,workers):
    if (HERE/"qualified.json").exists() or (HERE/"stopped.json").exists():
        raise RuntimeError("Closed")
    folder=HERE/"waves"/wave
    plan=read(folder/"plan.json")
    jobs=plan["jobs"]
    assert plan==manifest(wave,jobs,{n:prompt(v) for n,v in jobs.items()})
    ready={}
    for n in jobs:
        path=HERE/"authors"/n/"response.json"
        if not path.exists():
            continue
        reply=read(path)
        assert reply["stamp"]==plan["inputs"][n]
        request=read(path.parent/"request.json")
        assert request["wave"]==wave and request["plan"]==canonical(plan)
        try:
            ws,_=rebuild(reply)
        except (ValueError,TypeError,SyntaxError):
            continue
        frozen(HERE/"programs"/(n+".json"),ws.export())
        ready[n]=load_program(n)
    if not ready:
        return
    seal=verify_runtime()
    tasks=development()
    print("Finalized replies ready for technical check",list(ready),flush=True)
    with ThreadPoolExecutor(workers) as pool:
        checks={n:pool.submit(retry_infrastructure,check,n,p,tasks[0],seal) for n,p in ready.items()}
        tested={n:ready[n] for n,v in checks.items() if v.result()["passed"]}
        print("Self-tested",list(tested),flush=True)
        games=[pool.submit(retry_infrastructure,one,n,p,t,seal) for t in tasks for n,p in tested.items()]
        for i,f in enumerate(as_completed(games),1):
            f.result()
            if i%10==0 or i==len(games):
                print("Cached",i,len(games),flush=True)


if __name__=="__main__":
    p=ArgumentParser(description=__doc__)
    p.add_argument("wave")
    p.add_argument("--workers",type=int,choices=range(1,5),default=3)
    args=p.parse_args()
    with run_lock(RUN/"development"):
        warm(args.wave,args.workers)
