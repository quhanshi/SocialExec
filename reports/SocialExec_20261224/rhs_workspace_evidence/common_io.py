"""File helpers intentionally independent of model clients and simulation code."""
from pathlib import Path
import csv, io, json, hashlib
from collections import Counter, defaultdict
from statistics import fmean

HERE = Path(__file__).resolve().parent
DATA = HERE / 'data'
TABLES = HERE / 'tables'
OLD = Path('reports/SocialExec_20261224/rhs_workspace_verdict')
PARENT_HASH = '4434ca11e11d4e821fc40f79ef4f021a704b8ce1b1b7b1da453fff0b86378f3a'
PLAN_HASH = '3899a39805c91903e8d548c468a01f91085c3e5e5cf78a565023718fc9769f98'
AGES = (2,4,6,8)
BRANCHES = ('stable','switch')

def dump(obj):
    return json.dumps(obj, sort_keys=True, allow_nan=False, ensure_ascii=False, separators=(',',':'))

def sha(b):
    return hashlib.sha256(b if isinstance(b,bytes) else b.encode('utf8')).hexdigest()

def write(p,b):
    if isinstance(b,str): b=b.encode('utf8')
    p.parent.mkdir(exist_ok=True, parents=True)
    if p.exists():
        if p.read_bytes()!=b: raise ValueError('conflicting output '+p.name)
    else:
        with p.open('xb') as f: f.write(b)

def save(p,obj): write(p,dump(obj)+'\n')
def load(p): return json.loads(p.read_bytes())
def lines(p): return [json.loads(s) for s in p.read_text('utf8').splitlines()]
def read_table(p):
    with p.open(encoding='utf-8-sig',newline='') as h: return list(csv.DictReader(h))
def table(p,rows):
    if not rows: raise ValueError('empty '+p.name)
    s=io.StringIO(newline='')
    w=csv.DictWriter(s,fieldnames=tuple(rows[0]),lineterminator='\n')
    w.writeheader()
    for r in rows:
        w.writerow({k:dump(v) if isinstance(v,(list,dict,tuple)) else round(v,10) if isinstance(v,float) else v for k,v in r.items()})
    write(p,s.getvalue().encode('utf-8-sig'))

def group(rows,*keys):
    d=defaultdict(list)
    for r in rows: d[tuple(r[k] for k in keys)].append(r)
    return sorted(d.items())

def mean(xs):
    a=[x for x in xs if x is not None]
    return fmean(a) if a else None
def wtl(values):
    # Signed so positive means improved.
    v=list(values)
    return dict(better=sum(d>1e-9 for d in v),same=sum(abs(d)<=1e-9 for d in v),worse=sum(d< -1e-9 for d in v))
