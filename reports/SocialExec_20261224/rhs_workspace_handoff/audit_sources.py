"""Study-specific verification of code, public input, return labels, billing lag and roles."""
from pathlib import Path
from decimal import Decimal,ROUND_HALF_UP
from collections import Counter
import json,sqlite3,sys
from support import HERE, table, sha, lines, save, dump
from review import MODEL
from analyze import analyze

def route_summary(folder):
    rows=lines(folder/'receipts.jsonl')
    requests={r['id']:r for r in rows}
    _,details,reviews=analyze(folder)
    result=[]
    for g in details:
        if g['mode']=='never':continue
        rr=[r for r in reviews if r['mode']==g['mode'] and r['case']==g['case']]
        alias=[r for r in rr if requests[r['receipt_id']]['model']!=MODEL]
        exact=[r for r in rr if requests[r['receipt_id']]['model']==MODEL]
        assert len(alias)+len(exact)==g['asks']
        result.append(dict(case=g['case'],mode=g['mode'],opponent=g['opponent'],reviews=len(rr),
           same_label=len(exact),date_label=len(alias),same_label_gain=sum(x['instant']for x in exact),
           date_label_gain=sum(x['instant']for x in alias),delta=g['delta']))
    return result


def audit_cost(folder):
    """Only deltas and completion indices are exported. No balances or credential information."""
    db=sqlite3.connect((HERE/'run.sqlite3').as_uri()+'?mode=ro',uri=True)
    db.row_factory=sqlite3.Row
    running=Decimal('0.00000000')
    lookup={running:0}
    for i,r in enumerate(db.execute("select * from req where state='ok' order by ended,id"),1):
        price=Decimal(r['usd'])*(Decimal('1.06')if r['model']==MODEL else 1)
        running+=price.quantize(Decimal('0.00000001'),rounding=ROUND_HALF_UP)
        lookup[running]=i
    checks=[]
    balances=db.execute("select t,val from wallet order by rowid").fetchall()
    first,finish=db.execute("select min(started),max(ended) from req").fetchone()
    for r in balances:
        drop=(Decimal(balances[0][1])-Decimal(r[1])).quantize(Decimal('0.00000001'),rounding=ROUND_HALF_UP)
        checks.append(dict(seconds_since_start=round(r['t']-first),debit_usd=str(drop),matched_completions=lookup.get(drop)))
    db.close()
    if checks[-1]['matched_completions']!=i:
        raise ValueError('Wallet not reconciled, do not publish')
    return dict(matched=True,paid=i,api_time_seconds=round(finish-first),
                last_check_delay_s=round(balances[-1][0]-finish),balance_checks=checks)


def audit_files(folder):
    files=['src/socialrsi/workspace/handoff.py','src/socialrsi/workspace/shell_lib/handoff/monitor.py',
           'src/socialrsi/workspace/shell_lib/handoff/seat_rhs.py','src/socialrsi/workspace/shell_lib/handoff/GUIDE.md',
           'tests/social_tom/test_workspace_handoff.py','docs/SocialExec_研究提纲.md',
           'reports/SocialExec_20261220/p80/programs/p03.json']
    mapping={p:sha(Path(p).read_bytes())for p in files}
    assert mapping[files[5]]=='460f3bc2e38d5e3a234b2bfacabd1c3a98dd835eadc3b61ca33ee3712708f910'
    for k in files[:5]:
        path=HERE/('component' if '/shell_lib/' in k else '')/Path(k).name
        assert sha(path.read_bytes())==mapping[k]
    return mapping


if __name__=='__main__':
    folder=HERE/sys.argv[1]
    save(folder/'billing_check.json',audit_cost(folder))
    save(folder/'project_files.json',audit_files(folder))
    table(folder/'return_labels.csv',route_summary(folder))
    print('reconciled and checked')
