"""Descriptive comparisons. Calculate only after all the games are done."""
from collections import Counter, defaultdict
from statistics import fmean
from decimal import Decimal
from support import HERE, MODES, table, lines, sys
from analyze import analyze, accounting


def summarize(folder):
    summary,details,reviews=analyze(folder)
    records=lines(folder/'receipts.jsonl')
    by_id={r['id']:r for r in records}
    first={}; prices=[]; quality=[]
    for r in reviews:
        req=by_id[r['receipt_id']]
        first.setdefault((r['case'],req['request']),r['mode'])
    assert set(first)=={(r['case'],r['request'])for r in records}
    for m in MODES[1:]:
        rr=[r for r in reviews if r['mode']==m]
        invoiced=[r for r in records if first[r['case'],r['request']]==m]
        a=accounting(invoiced)
        prices.append(dict(mode=m,reviews=len(rr),reused=sum(r['reused']for r in rr),
                        paid=a['paid'],truncated=a['truncated'],http_429=a['http_429'],
                        requested_label=a['reported'].get(a['requested'],0),
                        date_label=a['reported'].get('deepseek-v4-1-flash-261214',0),
                        raw_usd=a['receipt_usd'],inferred_debit_usd=a['estimated_debit_usd']))
        for group in ('all','WSLS','ToM2','explicit','fallback','seeker','hider'):
            picked=[r for r in rr if group in ('all',r['opponent'],r['seat'],
                                'explicit'if r['current_forecast']is not None else'fallback')]
            if not picked:continue
            counts=Counter((r['program_payoff'],r['payoff']) for r in picked)
            quality.append(dict(mode=m,group=group,n=len(picked),both_win=counts[1,1],
                    both_lose=counts[-1,-1],saved=counts[-1,1],spoiled=counts[1,-1],
                    program_wins=counts[1,1]+counts[1,-1],model_wins=counts[1,1]+counts[-1,1],
                    change_rate=round((counts[-1,1]+counts[1,-1])/len(picked),6)))
    assert sum(p['paid'] for p in prices)==len([r for r in records if r['state']=='ok'])
    assert sum(p['reused'] for p in prices)==len(reviews)-len(first)
    return prices,quality


if __name__=='__main__':
    folder=HERE/sys.argv[1]
    prices,quality=summarize(folder)
    table(folder/'cost_by_arm.csv',prices)
    table(folder/'review_quality.csv',quality)
    for r in prices:print(r)
    for r in quality:
        if r['group']in ('all','explicit','fallback'):print(r)
