"""Resume by exact request, never by score. Only 'live' sends model traffic."""
import json,sys,time
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor, as_completed
from .native import HERE,RUN,HAN,WORKERS,plan,sha,dump,require,bundle,play,panel,replay,freeze
from .controller import Controller
from .billing import ledger,live,GW
from . import controller


def selected(name):
    return bundle(HAN if name=="hanabi" else HERE/'selected'/name)


def config(name):
    return dict(group=name,files={k:sha(v) for k,v in selected(name).items()},
                controller=sha((HERE/'controller.py').read_bytes()),calls_per_turn=5,tools_per_turn=3,
                control="each final decision by the model",trial=3,auto=False)


def schedule(names):
    records=panel()
    picks={k:v for k,v in records.items() if v["benchmark"] in names}
    # Start longer simultaneous and card games early and stagger negotiation pairs.
    return sorted(picks,key=lambda k: (int(k[-2:]) if k.startswith("hanabi") else
              (0 if k.startswith("rhs") else 3*int(k[-2:])),k))


def one(k,row,files,ask,event=None):
    def request(key,t,i,msg):
        return ask("online/"+key+"/"+str(i+1),t,3,msg)
    return play(row,files,Controller(row['benchmark'],k,files,request),event)


def batch(cap,names):
    plan.check_images()
    require(float(cap)<=4.77,"reserve 0.23 for candidate generation")
    rows=panel()
    saved_files={name:selected(name) for name in names}
    order=schedule(names)
    for k in order:
        r=json.loads((RUN/'pure'/(k+'.json')).read_bytes())
        require(r['pair']==rows[k]['pair_key'] and r['initial']==sha(saved_files[rows[k]['benchmark']]['rules.py']),"pure mismatch")
    with live(cap) as meter:
        db=meter.db
        # The separate draft ledger can have at most two calls in flight at $0.10 each.
        while_generating=len(list((RUN/"checks").glob("*/*.json")))<12
        if while_generating:
            meter.max_active=WORKERS-2
        for name in names:ledger.pin(db,"online/"+name,config(name))
        todo=[k for k in order if not db.execute("SELECT 1 FROM done WHERE scenario=?",(k,)).fetchone()]
        print("planned",len(order),"remaining",len(todo),"concurrency",WORKERS,flush=True)
        def task(k):
            if meter.stop:return
            row=rows[k]; name=row['benchmark']
            def update(t,status,version):
                with meter.lock:
                    if (meter.max_active==WORKERS-2 and not meter.limits
                            and len(list((RUN/"checks").glob("*/*.json")))==12):
                        meter.max_active=WORKERS
                    db.execute("INSERT OR REPLACE INTO progress VALUES(?,?,?,?,?,?)",(k,name,time.time(),t,status,version))
                    meter.lock.notify_all()
            def checkpoint(step):
                update(step['turn'],"playing",step['version'])
            update(0,"opening","")
            try:
                start=time.monotonic()
                data=one(k,row,saved_files[name],meter.ask,checkpoint)
                with meter.lock:
                    db.execute("INSERT INTO done VALUES(?,?,?,?)",(k,name,time.time(),dump(data)))
                    update(len(data['turns']),"done",data["initial"])
                    print(k,"done",len(data['turns']),"turns",round(time.monotonic()-start,1),"sec",flush=True)
            except BaseException as exc:
                with meter.lock:
                    db.execute("UPDATE progress SET status=?,t=? WHERE scenario=?",(type(exc).__name__,time.time(),k))
                    meter.stop=meter.stop or "verify "+k
                    meter.lock.notify_all()
                raise
        fail=[]
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            jobs={pool.submit(task,k):k for k in todo}
            for f in as_completed(jobs):
                if f.exception():
                    print(jobs[f],type(f.exception()).__name__,str(f.exception())[:160],flush=True)
                    fail.append(f.exception())
        if fail:raise next((e for e in fail if not isinstance(e,ledger.Halt)),fail[0])
        require(all(db.execute("SELECT 1 FROM done WHERE scenario=?",(k,)).fetchone() for k in order),"remaining cases")


def verify(names):
    """Recompute recommendations, replay every decision from the local cache and check the reward."""
    plan.check_images()
    rows=panel()
    with closing(ledger.open_db(GW,True)) as db:
        stored={k:json.loads(v) for k,v in db.execute("SELECT scenario,payload FROM done")}
        for name in names:
            require(db.execute("SELECT v FROM pin WHERE k=?",("online/"+name,)).fetchone()[0]==dump(config(name)),"method changed")
    def verify_one(k):
        if k not in stored:return
        row=rows[k]
        with closing(ledger.open_db(GW,True)) as db:
            record=one(k,row,selected(row['benchmark']),ledger.offline(db))
            require(dump(record)==dump(stored[k]),"offline replay diverged "+k)
            rr=db.execute("SELECT count(*) FROM req WHERE state='ok' AND scenario LIKE ?",("online/"+k+"/%",)).fetchone()[0]
            require(rr==sum(len(t['attempts']) for t in record['turns']),"unattributed calls")
            freeze(RUN/"verified"/(k+'.json'),dict(key=k,hash=sha(dump(record)),calls=rr))
            print(k,"verified",rr,flush=True)
    # Independent HLE and policy containers both cold-start during local replay.
    with ThreadPoolExecutor(max_workers=min(6,WORKERS)) as pool:
        list(pool.map(verify_one,schedule(names)))


if __name__=="__main__":
    cmd=sys.argv[1]
    if cmd=="live":batch(sys.argv[2],sys.argv[3:] or ["hanabi","ct","rhs"])
    elif cmd=="verify":verify(sys.argv[2:] or ["hanabi","ct","rhs"])
    else:raise ValueError(cmd)
