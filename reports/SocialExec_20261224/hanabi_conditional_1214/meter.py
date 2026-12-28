"""Single-use live ledger. Durable reservations before posting. No paid operations on import."""
from experiment import *
from route import gw, safe_account, balance, guarded, estimated_drop, Decimal, BUDGET, UNIT, nano, RESERVE
import time, sqlite3, httpx, sys, traceback, msvcrt
from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor, as_completed
DB=HERE/'run.sqlite3'
RESPONSES=(MODEL,'deepseek-v4-1-flash-261214')
V0_SHA="c866198e3c61680aed9f924e0a64484e0f2ea49a3db490346162412e12f6fe3d"
def accept_date_spelling(db,acct):
    """Only the first correctly addressed charged reply. Keep raw name and preflight history."""
    check_binding(db,acct)
    previous=db.execute("select v from config where k='design'").fetchone()
    old=json.loads(previous[0])
    if old==manifest():return
    expected=manifest();expected['sources']['meter.py']=V0_SHA
    if old!=expected:raise Halt('unexpected protocol drift')
    r,=list(db.execute("select * from req"))
    body=json.loads(r['body'])
    if not (r['id']==1 and r['state']=='wrong_model' and r['model']==RESPONSES[1]
            and r['http']==200 and r['finish']=='stop' and body['model']==MODEL
            and r['sig']==sha(r['body']) and r['stage']=='judge' and 0<nano(r['usd'])<=gw.RESERVE):
        raise Halt('receipt guard')
    db.execute('begin immediate')
    db.execute("insert into config values('initial_design',?)",(previous[0],))
    db.execute("insert into config values('first_response_review',?)",(dump(dict(id=1,original_state=r['state'],reported=r['model'],requested=MODEL,charged=r['usd'])),))
    db.execute("update req set state='ok',reserved=? where id=1",(guarded(nano(r['usd'])),))
    db.execute("update config set v=? where k='design'",(dump(manifest()),))
    db.execute('commit')
    log(phase='response_name_reviewed',requested=MODEL,reported=r['model'],usd=r['usd'])
class Halt(Exception):pass
def log(**kw):
    print(dump(dict(ts=int(time.time()),**kw)),flush=True)
@contextmanager
def exclusive():
    with (HERE/'single.lock').open('a+b')as f:
        if not f.tell():f.write(b'0');f.flush()
        f.seek(0);msvcrt.locking(f.fileno(),msvcrt.LK_NBLCK,1)
        try:yield
        finally:
            f.seek(0);msvcrt.locking(f.fileno(),msvcrt.LK_UNLCK,1)
def reader():
    con=sqlite3.connect(DB.as_uri()+'?mode=ro',uri=True,timeout=15)
    con.row_factory=sqlite3.Row
    return con
def stats(db):
    states=dict(db.execute("select state,count(*) from req group by state"))
    costs=list(db.execute("select usd from req where state='ok' order by ended"))
    total=sum((Decimal(x[0]) for x in costs),Decimal(0))
    estimated=sum((estimated_drop(x[0]) for x in costs),Decimal(0))
    w=[Decimal(x[0]) for x in db.execute('select val from wallet order by rowid')]
    times=db.execute('select min(started),max(ended) from req').fetchone()
    held=db.execute("select coalesce(sum(reserved),0) from req").fetchone()[0]
    return dict(states=states,done=dict(db.execute('select wave,count(*) from jobs group by wave')),
                usd=str(total),estimated=str(estimated),drop=str(w[0]-w[-1]) if w else None,
                guarded_usd=round(held/UNIT,8),elapsed=round(time.time()-times[0]) if times[0] else 0,
                tail=round(time.time()-times[1]) if times[1] else None)
def account_id(acct):return sha('bound-galaxy-conditional-'+acct.api_key)
def init_db(path):
    con=sqlite3.connect(path,timeout=15,isolation_level=None,check_same_thread=False)
    con.row_factory=sqlite3.Row
    con.executescript("""
        PRAGMA journal_mode=WAL;
        PRAGMA synchronous=FULL;
        CREATE TABLE IF NOT EXISTS req(id integer primary key,c text,stage text,sig text,body text,
        started real,ended real,state text,reserved integer,http integer,model text,finish text,ni integer,
        no integer,hit integer,reason integer,usd text,answer text,code text,hints text);
        CREATE INDEX IF NOT EXISTS by_key ON req(c,sig);
        CREATE TABLE IF NOT EXISTS wallet(t real,val text);
        CREATE TABLE IF NOT EXISTS jobs(c text primary key,wave text,t real,payload text);
        CREATE TABLE IF NOT EXISTS config(k text primary key,v text);
        CREATE TABLE IF NOT EXISTS usage_log(t real,held integer,n_active integer);
    """)
    return con
def check_binding(db,acct):
    if db.execute("select v from config where k='key'").fetchone()[0]!=dump(account_id(acct)):raise Halt('different account')
def poll():
    acct=safe_account()
    with exclusive():
        db=sqlite3.connect(DB.as_uri()+'?mode=rw',uri=True,timeout=20,isolation_level=None)
        check_binding(db,acct)
        db.execute('insert into wallet values(?,?)',(time.time(),str(balance(acct))))
        log(**stats(db));db.close()
class Meter:
    def __init__(self):
        if (HERE/'CLOSED').exists():raise Halt('sealed ledger')
        self.lock=threading.Condition(threading.RLock())
        self.db=db=init_db(DB)
        self.acct=safe_account()
        if db.execute("select 1 from config where k='design'").fetchone():accept_date_spelling(db,self.acct)
        for k,obj in [('design',manifest()),('key',account_id(self.acct)),('cap',[BUDGET,RESERVE,'1.25'])]:
            db.execute("insert or ignore into config values(?,?)",(k,dump(obj)))
            if db.execute('select v from config where k=?',(k,)).fetchone()[0]!=dump(obj):raise Halt('pin mismatch')
        if db.execute("select count(*) from req where state='held'").fetchone()[0]:raise Halt('uncertain pending request')
        self.spent=db.execute('select coalesce(sum(reserved),0) from req').fetchone()[0]
        self.initialok=bool(db.execute("select 1 from req where state='ok'").fetchone())
        self.stop=None;self.total_limits=0;self.streak=0;self.last=0;self.active=0;self.pause_until=0
        self.delay=.40;self.maxactive=CONCURRENCY
        self.refresh()
        self.client=httpx.Client(base_url=BASE+'/v1/',headers={'Authorization':'Bearer '+self.acct.api_key},
            timeout=httpx.Timeout(420,connect=20),follow_redirects=False,
            limits=httpx.Limits(max_connections=16,max_keepalive_connections=16))
        log(phase='ready',**stats(db))
    def refresh(self):
        w=balance(self.acct)
        self.db.execute("insert into wallet values(?,?)",(time.time(),str(w)))
        first=Decimal(self.db.execute('select val from wallet order by rowid limit 1').fetchone()[0])
        self.drop=max(nano(first-w),0)
        self.wallet_at=time.monotonic()
        self.since_wallet=self.db.execute("select coalesce(max(id),0) from req where state='ok'").fetchone()[0]
        if self.drop>BUDGET or nano(w)<RESERVE: self.stop='wallet_guard'
    def reserve(self,c,stage,wire):
        assert len(wire.encode('utf8'))<=MAX_INPUT_BYTES
        sig=sha(wire)
        with self.lock:
            old=self.db.execute("select * from req where c=? and sig=? order by id desc limit 1",(c,sig)).fetchone()
            if old:
                if old['stage']!=stage or old['body']!=wire:raise Halt('replay mismatch')
                if old['state']=='ok':return None,old['answer']
                if old['state'] not in ('limit','denied'):raise Halt('unknown cost or receipt')
            while True:
                if (HERE/'PAUSE').exists():self.stop='pause'
                if self.stop:raise Halt(self.stop)
                now=time.monotonic()
                if now-self.wallet_at>=120:
                    try:self.refresh()
                    except Exception:
                        self.wallet_at=now-65;log(phase='balance_delayed')
                    continue
                # Protect all unsettled operations, plus at least 25 percent for invoicing differences.
                newer=self.db.execute("select coalesce(sum(reserved),0) from req where id>? or state='held'",(self.since_wallet,)).fetchone()[0]
                protected=max(self.spent,self.drop+newer)
                if protected+RESERVE>BUDGET:
                    if not self.active:
                        if self.spent+RESERVE<=BUDGET:
                            self.refresh()
                            if max(self.spent,self.drop)+RESERVE<=BUDGET:continue
                        self.stop='budget_guard';raise Halt(self.stop)
                elif self.active<(self.maxactive if self.initialok else 1) and now>=self.pause_until and now-self.last>=self.delay:
                    r=self.db.execute("insert into req(c,stage,sig,body,started,state,reserved) values(?,?,?,?,?,'held',?)",
                        (c,stage,sig,wire,time.time(),RESERVE))
                    self.spent+=RESERVE;self.active+=1;self.last=now
                    self.db.execute('insert into usage_log values(?,?,?)',(time.time(),protected+RESERVE,self.active))
                    return r.lastrowid,None
                self.lock.wait(.16)
    def request(self,c,stage,wire):
        for attempt in range(5):
            i,cached=self.reserve(c,stage,wire)
            if i is None:return cached
            try:
                x=self.client.post('chat/completions',content=wire.encode('utf8'),headers={'Content-Type':'application/json'})
                r=gw.decode(x,self.acct.api_key)
            except Exception as e:
                r=gw.decode(None,None);r['detail']=type(e).__name__
            if r['state']=='ok' and r['model'] not in RESPONSES:r['state']='wrong_model'
            cost=guarded(r['price'])
            if r['state'] not in ('ok','limit','denied'):cost=max(RESERVE,cost)
            with self.lock:
                self.db.execute("""update req set ended=?,state=?,reserved=?,http=?,model=?,finish=?,ni=?,no=?,hit=?,
                  reason=?,usd=?,answer=?,code=?,hints=? where id=?""",
                 (time.time(),r['state'],cost,*(r[k] for k in ('http','model','finish','ni','no','hit','reason','usd','answer','detail')),dump(r.get('hints')),i))
                self.spent+=cost-RESERVE;self.active-=1
                if r['state']=='ok':
                    if not self.initialok:log(phase='first',model=r['model'],usd=r['usd'])
                    self.initialok=True;self.streak=0
                    if i%32==0:log(phase='meter',**stats(self.db))
                elif r['state']=='limit':
                    self.total_limits+=1;self.streak+=1
                    now=time.monotonic()
                    if now>=self.pause_until:
                        self.maxactive=max(1,self.maxactive//2);self.delay=min(12,max(1.,self.delay*1.7))
                    delay=max(r['wait'],min(120,8*2**attempt))
                    self.pause_until=max(self.pause_until,now+delay)
                    if self.streak>=8 or self.total_limits>=20 or delay>240 or attempt==4:self.stop='rate_limited'
                    log(phase='limit',tags=r.get('hints'),delay=delay,active_limit=self.maxactive)
                else:
                    self.stop='http_or_meter_guard'
                    log(phase='halt',http=r['http'],state=r['state'],tag=r['detail'])
                self.lock.notify_all()
            if r['state']=='ok':return r['answer']
            if self.stop or r['state']!='limit':raise Halt(self.stop or 'failed request')
        raise Halt('throttled')
    def perform(self,h,n,c):
        with self.lock:
            if self.db.execute("select 1 from jobs where c=?",(c.key,)).fetchone():return
        row=run_case(h,self,c)
        with self.lock:self.db.execute('insert into jobs values(?,?,?,?)',(c.key,n,time.time(),dump(row)))
    def run(self,h):
        try:
            with ThreadPoolExecutor(max_workers=CONCURRENCY) as pool:
                for wave,cases in batches():
                    futures=[pool.submit(self.perform,h,wave,c) for c in cases]
                    for f in as_completed(futures):
                        try:f.result()
                        except Exception as e:
                            with self.lock:
                                if not self.stop:
                                    self.stop=str(e) if isinstance(e,Halt) else type(e).__name__
                                    log(phase='worker_halt',error=self.stop,lines=[(Path(t.filename).name,t.lineno) for t in traceback.extract_tb(e.__traceback__)])
                                self.lock.notify_all()
                    try:self.refresh()
                    except Exception:log(phase='wallet_delay')
                    log(phase=wave,stop=self.stop,**stats(self.db))
                    if self.stop:break
        finally:
            self.client.close()
            log(phase='end',stop=self.stop,**stats(self.db));self.db.close()
if __name__=='__main__':
    try:
        if sys.argv[1:]==['live']:
            with exclusive(),hle.HLE(CACHE) as h:Meter().run(Locked(h))
        elif sys.argv[1:]==['wallet']:poll()
        elif sys.argv[1:]==['status']:
            db=reader();log(**stats(db));db.close()
        else:raise Halt('use live, wallet or status')
    except Exception as e:
        log(phase='startup_error',error=str(e) if isinstance(e,Halt) else type(e).__name__,lines=[(Path(t.filename).name,t.lineno) for t in traceback.extract_tb(e.__traceback__)])
        sys.exit(2)
