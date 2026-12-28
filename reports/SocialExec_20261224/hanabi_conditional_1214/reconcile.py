"""Reconcile charged responses with actual balance deltas. No wallet amounts retained."""
from collections import Counter
from decimal import Decimal,ROUND_HALF_UP
import json,csv
from pathlib import Path
Q=Decimal('0.00000001')
def cash(v):
    return format(Decimal(str(v)).quantize(Q,rounding=ROUND_HALF_UP),'f')
def reconcile(rows,cost):
    ok=sorted([r for r in rows if r['state']=='ok'],key=lambda x:int(x['completion_order']))
    assert [int(r['completion_order']) for r in ok]==list(range(1,len(ok)+1))
    assert len({(r['c'],r['sig'])for r in ok})==len(ok)
    assert cost['states']==dict(Counter(r['state']for r in rows))
    assert sum(Decimal(r['usd'])for r in ok)==Decimal(cost['usd'])
    assert cost['peak_concurrency']<=16 and Decimal(cost['peak_guard'])<=3
    uniform=running=Decimal(0);counts={cash(running):0}
    by_label={}
    for i,r in enumerate(ok):
        expected=cash(Decimal(r['usd'])*Decimal('1.06'))
        assert expected==cash(r['est_drop'])
        uniform+=Decimal(expected)
        adjusted=Decimal(expected) if r['model']==cost['requested_model'] else Decimal(cash(r['usd']))
        running+=adjusted
        by_label[r['model']]=by_label.get(r['model'],Decimal(0))+adjusted
        counts[cash(running)]=i+1
    assert uniform==Decimal(cost['estimated'])
    actual=Decimal(cash(cost['drop']))
    snapshots=[]
    for w in cost['wallet_deltas']:
        d=cash(w['delta'])
        if snapshots and snapshots[-1]['debit']==d:continue
        snapshots.append(dict(t=w['relative_s'],debit=d,matched_completions=counts.get(d)))
    assert cash(actual)==snapshots[-1]['debit']
    return dict(requests=len(rows),charged=len(ok),http=dict(Counter(str(x['http'])for x in rows)),
        raw_sum_usd=str(cost['usd']),receipt_sum=cash(cost['usd']),uniform_106=cash(uniform),inferred_total=cash(running),
        inferred_by_label={k:cash(v)for k,v in by_label.items()},wallet_difference=cash(actual),
        matched=running==actual,unmatched_usd=cash(running-actual),wallet_minus_receipts=cash(actual-Decimal(cost['usd'])),
        remaining_after_wallet=cash(Decimal(3)-actual),peak_guard=cost['peak_guard'],peak_concurrency=cost['peak_concurrency'],
        elapsed_s=cost['elapsed_inference_s'],last_wallet_after_s=round(cost['wallet_deltas'][-1]['relative_s']-cost['elapsed_inference_s'],1),
        unique_balance_differences=snapshots)
if __name__=='__main__':
    import collect
    _,_,_,rr,cc=collect.snapshot()
    print(json.dumps(reconcile(rr,cc),ensure_ascii=False))
