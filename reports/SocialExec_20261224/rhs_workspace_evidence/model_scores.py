"""Generate descriptive paired comparisons for the primary and supplemental samples."""
from model_native import make_native
from model_fixed import make_fixed
from common_io import *
from decimal import Decimal
from pilot_audit import check_pilot
from payload import ARMS

def by_route(receipts):
    raw=[]
    for x in receipts:
        r=x.copy()
        phase,case,arm,*rest=r['c'].split('/')
        r.update(phase=phase,case=case,arm=arm,route=r['model']or 'none')
        raw.append(r)
    out=[]
    for axes in ((),('phase',),('arm',),('stage',),('route',),('phase','arm'),('phase','stage','finish'),('phase','arm','route')):
        for label,rows in group(raw,*axes):
            settled=[x for x in rows if x['state']=='ok']
            out.append(dict(by='/'.join(axes)or'all',label='/'.join(str(k)for k in label) or'all',requests=len(rows),
              returned=len(settled),usable=sum(bool(x.get('result_sha'))for x in settled),limits=sum(x['state']=='limit'for x in rows),
              length=sum(x['finish']=='length'for x in settled),inputs=sum(x['ni']or 0 for x in settled),
              outputs=sum(x['no']or 0 for x in settled),quoted=str(sum(Decimal(x['usd'])for x in settled)),
              estimated=str(sum(Decimal(x['expected']) for x in settled))))
    return out

def rounds():
    jobs=load(DATA/'pilot_jobs.json')
    receipts=load(DATA/'pilot_receipts.json')
    snap=load(DATA/'first_pass.json')
    first={k:v for k,v in jobs.items()if k in snap['jobs']}
    calls=[r for r in receipts if r['id']<=snap['last_id']]
    assert len(first)==len(snap['jobs'])
    assert check_pilot(first,calls)==snap['summary']
    yield 'primary',first,calls
    if len(calls)<len(receipts):
        assert set(jobs)-set(first)<={e['c']for e in snap['eligible']}
        yield 'supplemented',jobs,receipts

def make():
    tables=defaultdict(list)
    for phase,jobs,receipts in rounds():
        for name,v in (make_fixed(jobs,receipts)|make_native(jobs,receipts)|{'costs':by_route(receipts)}).items():
            tables['pilot_'+name].extend(dict(batch=phase,**r)for r in v)
    return dict(tables)
if __name__=='__main__':
    data=make()
    for n,v in data.items():
        if v:table(TABLES/(n+'.csv'),v)
    print(dump({k:len(v) for k,v in data.items()}))
