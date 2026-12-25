"""Opt-in driver. Run from the project root using the pinned project virtual environment."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
from decimal import Decimal
import json
from pathlib import Path
import sys
import time
import traceback
from socialrsi.experiments.socialexec_loop import archive, plan, ledger, gateway, rollout
from socialrsi.experiments.socialexec_loop.plan import dump, sha, require
from socialrsi.experiments.socialexec_loop.ledger import Halt, log, open_db, exclusive, status
if __package__:
    from .protocol import CAP, items, augment, design
else:
    from protocol import CAP, items, augment, design


def pin_limit():
    # This executable is a separate process with one shared database and one shared budget.
    ledger.CAP = CAP
    require(ledger.CAP == 3_000_000_000 and ledger.RESERVE==100_000_000 and ledger.WORKERS==16,
            'unsafe budget configuration')


def summary(db):
    s=status(db)
    s['counts']=dict(db.execute("SELECT substr(scenario,1,1),count(*) FROM done GROUP BY 1"))
    s['errors']=dict(db.execute("SELECT status,count(*) FROM progress WHERE status!='done' GROUP BY 1"))
    return s


def starter(root,db):
    require(not (root/'CLOSED').exists() and not (root/'PAUSE').exists(),'closed or paused')
    pin_limit()
    plan.check_images()
    spec=design()
    ledger.pin(db,'design',spec)
    ledger.pin(db,'limits',[CAP,ledger.RESERVE,'1.25'])
    return spec


def exercise(arm,job,request,progress):
    """Run one native development episode. No extra requests outside an actual decision."""
    game=job.data.benchmark
    s=job.scenario
    key=arm+s
    require(arm in ('A','B') and job.spec['split']=='screen', 'unauthorized arm')
    sigs=[]
    def ask(c,t,r,prompt):
        require(c==s,'mismatched opening')
        progress(t,'asking_'+str(r))
        wire=augment(prompt,arm,game)
        sigs.append({'turn':t,'trial':r,'wire_sha256':sha(gateway.wire(wire,r)),
                     'visible_sha256':sha(prompt[1]['content'])})
        return request(key,t,r,wire)

    def event(t,v):
        progress(t,'acting')

    entry=dict(arm=arm,scenario=s,game=game,pair=job.data.pair_key,opening=job.data.opening_sha256,wire=sigs)
    try:
        data=rollout.episode(job,ask,event)
    except rollout.InvalidReview:
        return dict(**entry,failed='three_invalid_answers')
    require(data['opening']==entry['opening'] and data['pair']==entry['pair'] and
            len(sigs)==sum(len(t['attempts']) for t in data['turns']), 'episode binding')
    return dict(**entry,payload=data)


def run(root,stage):
    with exclusive(root), closing(open_db(root)) as db:
        spec=starter(root,db)
        done={x[0] for x in db.execute('SELECT scenario FROM done')}
        require(done<=set(spec['order']['game']), 'stray game')
        todo=[(a,j) for a,j in items(stage) if a+j.scenario not in done]
        if not todo:
            log(phase='complete',**summary(db))
            return
        meter=ledger.Meter(root,db,spec)
        def one(a,j):
            k=a+j.scenario
            def mark(t,phase):
                db.execute("INSERT OR REPLACE INTO progress VALUES(?,?,?,?,?,?)",
                           (k,j.data.benchmark,time.time(),t,phase,a))
            def progress(t,phase):
                with meter.lock:
                    if meter.stop and phase.startswith('asking'):
                        raise Halt(meter.stop)
                    mark(t,phase)
            with meter.lock:
                if meter.stop:
                    return
                mark(0,'opening')
            try:
                row=exercise(a,j,meter.ask,progress)
                with meter.lock:
                    db.execute("INSERT INTO done VALUES(?,?,?,?)",(k,j.data.benchmark,time.time(),dump(row)))
                    mark(len(row.get('payload',{}).get('turns',[])),'done')
                    log(phase='saved',case=k,game=row['game'],n=len(row['wire']),
                        result=row.get('failed') or 'ok')
            except Halt:
                with meter.lock:
                    mark(0,'paused')
                raise
            except Exception as ex:
                with meter.lock:
                    mark(0,'error')
                    log(phase='error',case=k,ex=type(ex).__name__,frames=[
                        (Path(f.filename).name,f.lineno) for f in traceback.extract_tb(ex.__traceback__)[-6:]])
                raise
        failures=0
        try:
            with ThreadPoolExecutor(max_workers=plan.WORKERS) as pool:
                futures=[pool.submit(one,a,j) for a,j in todo]
                for f in as_completed(futures):
                    if f.exception():
                        failures+=1
                        if failures>=3 and not meter.stop:
                            with meter.lock:
                                meter.stop='repeated infrastructure errors'
                                meter.lock.notify_all()
        finally:
            meter.client.close()
            try:
                meter.refresh()
            except Exception:
                log(phase='balance_pending')
            log(phase='end',stage=stage,worker_errors=failures,guard=meter.stop,**summary(db))
        if failures or meter.stop:
            raise Halt(meter.stop or 'incomplete')


def replay(root):
    with exclusive(root),closing(open_db(root,True)) as db:
        plan.check_images()
        if __package__:
            from .offline_check import verify_manifest
        else:
            from offline_check import verify_manifest
        spec=json.loads(db.execute("SELECT v FROM pin WHERE k='design'").fetchone()[0])
        rows=dict(db.execute('SELECT scenario,payload FROM done'))
        legacy = spec.get("protocol") == "skill_paired_01"
        if legacy:
            archive.verify(root, spec, "skill_paired_01", rows)
        else:
            verify_manifest(spec,design())
        make=[(a,j) for a,j in items('game') if a+j.scenario in rows]
        require(make and len(make)==len(rows),'no data or foreign data')
        def check(obj):
            a,j=obj
            k=a+j.scenario
            with archive.replay_indices(legacy),closing(open_db(root,True)) as local:
                result=exercise(a,j,ledger.offline(local),lambda *x:None)
                require(dump(result)==rows[k],'replay mismatch '+k)
                sig=[x[0] for x in local.execute("SELECT sig FROM req WHERE scenario=? AND state='ok' ORDER BY id",(k,))]
                require([x['wire_sha256'] for x in result['wire']]==sig,'orphaned paid response '+k)
                return k,sha(rows[k])
        with ThreadPoolExecutor(max_workers=12) as pool:
            verified=dict(pool.map(check,make))
        twins=0
        for key in rows:
            if key[0]=='A':
                twin='B'+key[1:]
                if twin in rows:
                    a,b=[json.loads(rows[x]) for x in (key,twin)]
                    require((a['opening'],a['pair'])==(b['opening'],b['pair']), 'identity mismatch')
                    if a['wire'] or b['wire']:
                        require(a['wire'][0]['visible_sha256']==b['wire'][0]['visible_sha256'], 'initial prefix differs')
                    twins+=1
        proof=dict(rows=verified,twins=twins,code=spec['code'],model_calls=0)
        if not (root/'CLOSED').exists():
            (root/'verified.json').write_text(dump(proof),encoding='utf8')
        log(phase='verified',rows=len(verified),pairs=twins,model_calls=0)


def seal(root):
    with exclusive(root),closing(open_db(root,True)) as db:
        proof=json.loads((root/'verified.json').read_bytes())
        rows={k:sha(v) for k,v in db.execute('SELECT scenario,payload FROM done')}
        s=summary(db)
        require(rows==proof['rows'] and rows,'unverified')
        require(set(s['states'])<={'ok','limit','denied'} and s['peak']<=16 and s['peak_guard']<=3,'unresolved')
        require(s['drop'] and abs(Decimal(s['drop'])-Decimal(s['estimated']))<=Decimal('0.0000001')
                and Decimal(s['drop'])<=3,'wallet not reconciled')
        with (root/'CLOSED').open('x',encoding='utf8') as f:
            f.write(dump(s))
        log(phase='closed',**s)


def dry(root):
    plan.check_images()
    manifest=design()
    def mock(key,t,r,msgs):
        if t==1:
            return dump(dict(move='run',auto=True,edit='install',code='def decide(x):\n    return {"p":0.62}'))
        return dump(dict(move='run',auto=True))
    jobs=[(a,j) for a,j in list(items('game'))[:6]]
    def one(z):
        a,j=z
        return exercise(a,j,mock,lambda *x:None)
    with ThreadPoolExecutor(max_workers=8) as pool:
        data=list(pool.map(one,jobs))
    for a,b in zip(data[::2],data[1::2]):
        require(a['wire'][0]['visible_sha256']==b['wire'][0]['visible_sha256'],'pair start')
        require(a['wire'][0]['wire_sha256']!=b['wire'][0]['wire_sha256'],'treatment not delivered')
        require(dump(a['payload'])==dump(b['payload']),'nonidentical mock response path')
    log(phase='dry',n=len(data),fingerprint=sha(dump(manifest)),model_calls=0,cap=3)


def main():
    cli=argparse.ArgumentParser()
    cli.add_argument('op',choices=['dry','game','status','balance','replay','seal'])
    cli.add_argument('root',type=Path)
    cli.add_argument('--max-usd')
    a=cli.parse_args()
    root=a.root.resolve()
    if a.op=='game':
        if a.max_usd!='3':
            cli.error('both arms share a single $3 ledger; set --max-usd 3')
        run(root,a.op)
    elif a.op=='balance':
        ledger.poll(root)
    elif a.op=='status':
        with closing(open_db(root,True)) as db:
            log(**summary(db))
            for row in db.execute("SELECT scenario,game,turn,status,t FROM progress WHERE status!='done'"):
                print(*row[:4],round(time.time()-row[4]))
    else:
        {'replay':replay,'seal':seal,'dry':dry}[a.op](root)


if __name__=='__main__':
    try:
        main()
    except Halt as exc:
        raise SystemExit(str(exc)) from None
