"""Offline result tables and independent audit. Does not read credentials or use a network."""
from collections import Counter
from itertools import product
from decimal import Decimal, ROUND_HALF_UP
from statistics import fmean
from native import MODES, cases, audit
from support import HERE, lines, save_lines, table, sha, dump, public, save
from review import wire, parse, MODEL, MAXOUT
import sqlite3, json, sys


def export(folder, dbpath):
    """Only export sanitized accounting and the public play record. The database stays local."""
    db=sqlite3.connect(dbpath.as_uri()+'?mode=ro',uri=True)
    db.row_factory=sqlite3.Row
    jobs={(r['wave'], r['c'].split('/')[0]):json.loads(r['payload']) for r in db.execute('select * from jobs')}
    ordered=[jobs[m,c]for m,c in product(MODES[1:],dict(cases())) if (m,c)in jobs]
    assert len(ordered)==len(jobs)
    receipts=[]
    for r in db.execute("select * from req order by id"):
        assert r['state'] in ('ok','limit') and r['sig']==sha(r['body'])
        body=json.loads(r['body'])
        assert body['model']==MODEL and r['c'] in dict(cases())
        normal=body['max_tokens']
        assert normal=={'action':MAXOUT,'action_long':32768}[r['stage']]
        body['max_tokens']=MAXOUT
        key=sha(dump(body))
        valid=r['state']=='ok' and r['finish']=='stop'
        if r['state']=='ok':
            assert r['model'] in (MODEL,'deepseek-v4-1-flash-261214')
            assert valid or (r['finish']=='length' and not r['answer'] and r['reason']==normal==r['no'])
        rec={k:r[k] for k in ('id','state','http','model','finish','ni','no','reason','hit','usd')}
        receipts.append(dict(**rec,case=r['c'],sig=r['sig'],request=key,max_tokens=normal,
                             choice=parse(r['answer']) if valid else None))
    balances=[Decimal(r[0]) for r in db.execute('select val from wallet order by rowid')]
    peak,guard=db.execute("select max(n_active),max(held) from usage_log").fetchone()
    pins={r[0]:json.loads(r[1]) for r in db.execute("select k,v from config where k in ('design','retry')")}
    assert sha(dump(pins['design']))==pins['retry']['pin']
    summary=accounting(receipts)
    summary.update(wallet_difference=str((balances[0]-balances[-1]).quantize(Decimal('0.00000001'))),
                   peak_concurrent=peak,peak_guard_usd=guard/1e9,limit_usd=3)
    assert peak<=6 and guard<=3*10**9 and Decimal(summary['wallet_difference'])<=3
    db.close()
    save_lines(folder/'native_live.jsonl',ordered)
    save_lines(folder/'receipts.jsonl',receipts)
    save(folder/'cost.json',summary)
    save(folder/'pins.json',pins)
    return summary


def accounting(receipts):
    paid=[r for r in receipts if r['state']=='ok']
    usd=sum(Decimal(r['usd']) for r in paid)
    predicted=sum((Decimal(r['usd'])*(Decimal("1.06") if r['model']==MODEL else 1)).quantize(
        Decimal("0.00000001"),rounding=ROUND_HALF_UP) for r in paid)
    return dict(requested=MODEL,reported=dict(Counter(r['model']for r in paid)),paid=len(paid),
        http_429=len(receipts)-len(paid),usable=sum(r['choice']is not None for r in paid),
        truncated=sum(r['finish']=='length'for r in paid),long_retries=sum(r['max_tokens']>MAXOUT for r in paid),
        receipt_usd=str(usd),estimated_debit_usd=str(predicted),input_tokens=sum(r['ni']for r in paid),
        output_tokens=sum(r['no']for r in paid),reasoning_tokens=sum(r['reason']for r in paid))


def analyze(folder):
    base={g['case']:g for g in lines(folder/'native_baseline.jsonl')}
    games=lines(folder/'native_live.jsonl')
    receipts=lines(folder/'receipts.jsonl')
    billing=json.loads((folder/'cost.json').read_bytes())
    assert all(billing[k]==v for k,v in accounting(receipts).items())
    effective={}; original={}; seen=set()
    for r in receipts:
        if r['state']!='ok':continue
        name=(r['case'],r['request'])
        if r['max_tokens']==MAXOUT:
            assert r['sig']==r['request'] and name not in original
            original[name]=r
        else:
            assert original[name]['finish']=='length' and original[name]['choice'] is None
            assert original[name]['id']<r['id']
        if r['choice'] is not None:
            assert name not in effective
            effective[name]=r
    assert len(base)==12 and set(base)==set(dict(cases()))
    details=[]; reviews=[]; summary=[]
    for case,params in cases():
        raw=base[case]
        assert all(raw[k]==v for k,v in params.items())
        a=audit(raw)
        details.append(dict(case=case,mode='never',seat=a['seat'],opponent=a['opponent'],baseline=a['score'],
                            score=a['score'],delta=0,asks=0,changed=0,saved=0,spoiled=0,
                            instant=0,rest=0,used_retry=0,auto=50,explicit=a['explicit'],wrong=a['wrong']))
    for g in games:
        case=g['case']; mode=g['mode']; role=g['evaluated_seat']
        assert mode in MODES[1:] and all(g[k]==v for k,v in dict(cases())[case].items())
        alias=dict(case=case,mode=mode,seat=role,opponent=g['other_roles'])
        bits=[]; stats=Counter()
        prev=None
        automatic=0; miss_count=0
        assert len(g['turns'])==50
        for i,t in enumerate(g['turns'],1):
            packet=t['packet']; note=packet['receipt']; event=t['event']
            c=public(role,bits)
            assert t['c_hash']==sha(dump(c)) and packet['turn']==event['round']==i
            if prev and prev['packet']['move'] is not None and prev['packet']['forecast'] is not None:
                guess=prev['packet']['forecast']; reply=bits[-1][1]
                miss_count=(miss_count+1) if guess!=reply else 0
            else:
                guess=reply=None; miss_count=0
            # A second implementation in the offline audit only. It never schedules a model call.
            must_review={'miss':miss_count==1,'three':miss_count==3,'periodic':automatic==8}[mode]
            assert must_review==(note is not None)==(packet['move'] is None)
            a=event['my_choice']; b=event['opponent_choice']; score=event['my_payoff']
            assert score==(1 if (a==b)==(role=='seeker') else -1)
            expected=packet['candidate']['action']
            if note is not None:
                assert note==dict(after=i-1,forecast=guess,revealed=reply,consecutive_misses=miss_count)
                body=wire(c,note)
                name=(case,sha(body))
                assert name in effective
                rec=effective[name]
                full=json.loads(body);full['max_tokens']=rec['max_tokens']
                assert sha(dump(full))==rec['sig'] and a==rec['choice']
                alt=1 if (expected==b)==(role=='seeker') else -1
                delta=score-alt
                assert (a!=expected)==(delta!=0)
                reviews.append(dict(**alias,turn=i,receipt_id=rec['id'],retry=rec['max_tokens']!=MAXOUT,
                    reused=name in seen,previous_forecast=guess,revealed=reply,streak=miss_count,
                    current_forecast=packet['forecast'],suggestion=expected,action=a,
                    opponent_after_submission=b,program_payoff=alt,payoff=score,instant=delta))
                seen.add(name)
                stats['asks']+=1; stats['changed']+=int(delta!=0)
                stats['saved']+=int(delta>0); stats['spoiled']+=int(delta<0)
                stats['instant']+=delta; stats['used_retry']+=int(rec['max_tokens']!=MAXOUT)
                automatic=0
            else:
                assert packet['move']==packet['candidate']==dict(action=a)
                automatic+=1;stats['auto']+=1
                if packet['forecast'] is not None:
                    stats['explicit']+=1; stats['wrong']+=int(packet['forecast']!=b)
            bits.append((a,b));prev=t
        old=base[case]['score'];delta=g['score']-old
        assert sum(t['event']['my_payoff'] for t in g['turns'])==g['score']
        if not stats['changed']:
            assert [t['event']for t in g['turns']]==[t['event']for t in base[case]['turns']]
        row=dict(**alias,baseline=old,score=g['score'],delta=delta)
        row.update({k:stats[k]for k in ('asks','changed','saved','spoiled','instant')})
        row['rest']=delta-row['instant']
        row.update({k:stats[k]for k in ('used_retry','auto','explicit','wrong')})
        details.append(row)
    assert len({(r['case'],r['mode'])for r in details})==len(details)
    if len(games)==36:assert set(effective)==seen
    for field,value in [('all',None),('opponent','WSLS'),('opponent','ToM2'),('seat','seeker'),('seat','hider')]:
        for m in MODES:
            rows=[r for r in details if r['mode']==m and (field=='all' or r[field]==value)]
            if not rows:continue
            row=dict(group=value or 'all',mode=m,games=len(rows),
                     **{k:round(fmean(r[k]for r in rows),6)for k in ('baseline','score','delta')},
                     better=sum(r['delta']>0 for r in rows),same=sum(r['delta']==0 for r in rows),
                     worse=sum(r['delta']<0 for r in rows),total_delta=sum(r['delta']for r in rows))
            row.update({k:sum(r[k]for r in rows) for k in (
                 'asks','changed','saved','spoiled','instant','rest','auto','explicit','wrong','used_retry')})
            summary.append(row)
    return summary,details,reviews


if __name__=='__main__':
    folder=HERE/sys.argv[1]
    if sys.argv[2:]==['export']:print(export(folder,HERE/'run.sqlite3'))
    results=analyze(folder)
    for n,rows in zip(('native_summary','native_pairs','reviews'),results):
        if rows:table(folder/(n+'.csv'),rows)
    for r in results[0][:12]:
        print(*(r[k]for k in 'group mode games score delta better same worse asks changed saved spoiled instant rest'.split()))
