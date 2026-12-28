"""Offline-only verification from a SocialRSI checkout. No provider import or model connection."""
from pathlib import Path
import ast,hashlib,csv,json,tempfile,sys,types,re
from decimal import Decimal
ROOT=Path(__file__).resolve().parent
if not __debug__:raise RuntimeError('Run with Python assertions enabled.')
def read(p):return json.loads((ROOT/p).read_bytes())
def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest()
def table(p):
    with p.open(encoding='utf-8-sig',newline='')as f:return list(csv.DictReader(f))
def verify():
    assert (ROOT/'CLOSED').exists()
    items=table(ROOT/'proof.csv')
    assert len(items)==len({p['name']for p in items})
    assert {p['name']for p in items}=={p.name for p in ROOT.iterdir() if p.is_file() and p.name!='proof.csv'}
    for p in items:
        assert Path(p['name']).name==p['name']
        assert digest(ROOT/p['name'])==p['sha256'],p['name']
    print('PASS',len(items),'artifact hashes')
    manifest=read('protocol.json')
    # The transport adapter is irrelevant for replay. Read its immutable literals and
    # construct only the four constants which the frozen experiment imports from it.
    const={x.targets[0].id:ast.literal_eval(x.value) for x in ast.parse((ROOT/'route.py').read_text('utf8')).body
           if isinstance(x,ast.Assign) and isinstance(x.targets[0],ast.Name) and x.targets[0].id in ('BASE','MODEL')}
    assert const==dict(BASE=manifest['api'],MODEL=manifest['model'])
    cache=Path(sys.argv[1]) if len(sys.argv)>1 else Path(tempfile.gettempdir())/'socialexec-hanabi-ce'
    cfg=types.ModuleType('route')
    cfg.MODEL=const['MODEL'];cfg.BASE=const['BASE'];cfg.HERE=ROOT;cfg.CACHE=cache
    sys.modules['route']=cfg
    import offline as off
    import breakdown,evidence,inspection,render,reconcile
    base=Path(off.design.__file__).parent
    for name,value in manifest['sources'].items():
        if name=='gateway_fixed.py':continue
        p=ROOT/name if (ROOT/name).is_file() else base/name
        assert digest(p)==value,name
    assert manifest['cases']=={k:off.sha(off.dump([c.setup,c.deck])) for k,c in off.design.cases(8).items()}
    assert manifest['order']=={w:[c.key for c in cases] for w,cases in off.batches()}
    assert manifest['policy']==off.PLAN and manifest['system']==off.SYSTEM
    cost=read('metering.json')
    assert cost['design_sha']==off.sha(off.dump(manifest))
    rec=table(ROOT/'receipts.csv')
    for r in rec:r['id']=int(r['id'])
    assert reconcile.reconcile(rec,cost)==read('billing_check.json')
    assert len({r['id']for r in rec})==len(rec)
    assert Decimal(cost['drop'])<=3 and Decimal(cost['usd'])<=3
    print('PASS design, source fingerprints, receipt totals, budget and stored balance checks')
    rs=off.read_log(ROOT/'choices.jsonl')
    ans=off.read_log(ROOT/'answers.jsonl')
    paid=[r for r in rec if r['state']=='ok' and r['completed_case']=='True']
    assert [(r['c'],r['stage'],r['sig'])for r in paid]==[(a['case'],a['stage'],a['sig'])for a in ans]
    assert {s['case'] for s in rs}<=set(manifest['cases'])
    assert len(rs)==sum(cost['done'].values())
    with tempfile.TemporaryDirectory() as tmp:
        d=Path(tmp)
        totals,ss,pp=off.compare(rs,ans,cache,d)
        extra,mix,details,cells=breakdown.build(ss,pp,rec,d)
        st,chain,checks=evidence.stages(ss,pp,rs,cache,d)
        au,ws=inspection.audit(ss,pp,rs,checks,rec,cache,d)
        render.build(d,totals,extra,st,ws)
        for p in d.iterdir():
            reference=ROOT/p.name
            if p.suffix=='.json':assert json.loads(p.read_bytes())==read(p.name),p.name
            else:assert p.read_bytes()==reference.read_bytes(),p.name
        for g in ('tight','open'):
            a=totals[g];x=extra[g]
            assert a['per_branch']['improved']==x['thrown_out']
            assert a['per_branch']['harmed']==x['rescued']
            assert st[g]['review_failed_after_both']==a['correct_rule_lost_in_review']
            assert a['per_start']['n']==a['n']
            assert a['per_branch']['n']==a['paths']
        saved=set()
        for r in ws:
            if r['delegated']:saved.update(r['receipt_ids'])
        assert len(saved)==cost['skippable_calls']
        assert sum(Decimal(r['usd']) for r in paid if r['id'] in saved)==Decimal(cost['skippable_receipt_usd'])
        print('PASS',len(ss),'starts',len(pp),'branches',totals['replayed_responses'],'request hashes')
        print('PASS native action outcomes, decision stages, program checks and standalone viewer')
    assert 'gateway_fixed' not in sys.modules
if __name__=='__main__':verify()
