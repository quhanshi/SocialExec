"""Offline integrity checks. This script has no network or project dependency."""
from pathlib import Path
import csv,json,hashlib,sys
from decimal import Decimal,ROUND_HALF_UP
from collections import Counter

def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def lines(path):return [json.loads(s)for s in path.read_text(encoding='utf-8-sig').splitlines()if s]
def records(path):
    with path.open(encoding='utf-8-sig',newline='')as f:return list(csv.DictReader(f))
def read(path):return json.loads(path.read_text(encoding='utf-8-sig'))
def verify(root):
    assert __debug__
    index=(root/'manifest.sha256').read_text(encoding='utf-8-sig').splitlines()
    files=set()
    for s in index:
        h,key=s.split('  ',1)
        p=(root/key).resolve()
        assert p.is_relative_to(root.resolve())and not p.is_symlink() and p.is_file()
        assert key not in files and digest(p)==h,key
        files.add(key)
    assert {'README.md','REPRODUCE.md','audit_counts.py','prefix_review.py','adapter.py','verify_bundle.py',
        'starts.csv','paths.csv','alternatives.csv','counts.json','protocol.json','meter.json','receipts.csv',
        'exceptions.json','prefix_audit.json','billing_check.json'}<=files
    meta=read(root/'protocol.json');meter=read(root/'meter.json')
    assert meta['source']['adapter.py']==digest(root/'adapter.py')
    keys=set(meta['cases'])
    assert len(keys)==64
    d=records(root/'starts.csv');p=records(root/'paths.csv')
    assert {r['case']for r in d}==keys and len(d)==64
    assert len(p)==128 and {(r['case'],r['path'])for r in p}=={(k,b)for k in keys for b in ['valid','changed']}
    assert Counter(r['stratum']for r in d)=={'open':32,'tight':32}
    for x in d:
        note=meta['cases'][x['case']]
        assert x['block']==note['block'] and x['stratum']==note['budget']
        assert int(x['wait_limit'])==note['wait'] and x['prior']==note['priority']
    parsed={}
    for mode in meta['modes']:
        a=lines(root/mode/'records.jsonl')
        z=lines(root/mode/'scored.jsonl')
        assert len(a)==len(z)==64 and {r['case']for r in z}=={r['case']for r in a}==keys
        assert all(x['mode']==mode and x['origin']=='elicited' and x['method']=='Text' for x in a+z)
        assert all(x['protocol']==meta['protocol']for x in a)
        parsed[mode]={r['case']:r for r in a}
        assert all((mode+'/'+x)in files for x in ['records.jsonl','scored.jsonl','metrics.json','matrix.csv'])
    for k in keys:
        a=parsed['direct'][k];b=parsed['checked'][k]
        for f in ['judgment','plan','middle']:assert a[f]==b[f]
        assert set(a['branches'])==set(b['branches'])=={'newest','oldest'}
        for s in a['branches']:
            u=a['branches'][s];v=b['branches'][s]
            assert u['observation_sha256']==v['observation_sha256']
            assert [e['kind'] for e in u['events']]==['action','sibling']
            assert [e['kind'] for e in v['events']]==['asked','action']
            assert u['events'][1]['value']==v['events'][0]['value']
    log=records(root/'receipts.csv')
    assert {r['c'] for r in log}==keys and len(log)==meter['calls']
    assert all(r['http']=='200' and r['state']=='ok' and r['model']==meta['model']for r in log)
    assert len(log)==len({(r['c'],r['sig'])for r in log})
    assert Counter(r['stage']for r in log)=={'judge':64,'plan':64,'condition':128,'postcheck':128,
        'act':sum(int(x['actual_wait'])for x in d)+128}
    usd=sum(Decimal(r['usd'])for r in log)
    assert usd==Decimal(meter['receipt_usd'])<=3
    assert meter['peak_reserved_and_billed']<=3 and meter['peak_workers']<=16
    check=read(root/'billing_check.json')
    assert Decimal(check['receipt_usd'])==usd
    tick=Decimal('0.00000001')
    prefix={};total=Decimal('0')
    for i,r in enumerate(sorted(log,key=lambda x:int(x['completion_index'])),1):
        assert int(r['completion_index'])==i
        expected=(Decimal(r['usd'])*Decimal('1.06')).quantize(tick,rounding=ROUND_HALF_UP)
        assert expected==Decimal(r['usd_at_106pct_rounded'])
        total+=expected
        prefix[i]=total
    observed={Decimal(w['wallet_drop_usd']).quantize(tick,rounding=ROUND_HALF_UP)for w in check['observed_while_running']+check['observed_after_closure']}
    derived={prefix[w['completed_prefix']] for w in check['empirical_check']['matching_prefixes']}
    assert derived==observed-{Decimal('0')} and len(derived)==5
    for w in check['empirical_check']['matching_prefixes']:
        assert prefix[w['completed_prefix']]==Decimal(w['account_decrease_usd'])
    assert total==Decimal(check['latest_wallet_drop_usd']).quantize(tick,rounding=ROUND_HALF_UP)<=3
    print('Reconciled five wallet updates, USD',total)
    print('Verified',len(files),'files,',len(d),'starts,',len(p),'paths,',len(log),'receipts, USD',usd)
if __name__=='__main__':
    if not __debug__:raise RuntimeError('Assertions must be enabled')
    verify(Path(sys.argv[1]).resolve())
