"""Scoring, audits, export. Local analysis only. Never request model inference."""
from meter import reader, stats, RESPONSES
from offline import *
from route import BUDGET,UNIT,guarded,estimated_drop,nano,Decimal
import statistics, time, re
def snapshot():
    db=reader()
    try:
        db.execute('begin')
        inputs=json.loads(db.execute("select v from config where k='design'").fetchone()[0])
        assert inputs==manifest()
        ps=[dict(x) for x in db.execute('select * from req order by id')]
        records=[json.loads(r['payload']) for r in db.execute("select * from jobs order by c")]
        costs=stats(db)
        peak,conc=db.execute('select max(held),max(n_active) from usage_log').fetchone()
        w=[(t,Decimal(v))for t,v in db.execute('select t,val from wallet order by rowid')]
        costs['peak_guard']=str(Decimal(peak)/UNIT)
        costs['peak_concurrency']=conc
        costs['design_sha']=sha(dump(inputs))
        old=db.execute("select v from config where k='initial_design'").fetchone()
        review=db.execute("select v from config where k='first_response_review'").fetchone()
        if old and review:
            first=json.loads(old[0])
            meter_hash=first['sources']['meter.py']
            first['sources']['meter.py']=inputs['sources']['meter.py']
            assert first==inputs
            costs['meter_revision']={'original_sha':meter_hash,'receipt':json.loads(review[0])}
        costs['wallet_deltas']=[dict(relative_s=round(t-ps[0]['started'],1),delta=str(w[0][1]-v)) for t,v in w]
        assert peak<=BUDGET and conc<=16
    finally:db.close()
    cases={x['case'] for x in records}
    assert len(cases)==len(records)
    ok=[r for r in ps if r['state']=='ok']
    allowed={'own','partner_knowledge','partner_cards','life','information','deck_size','fireworks','legal','history'}
    duplicate=set()
    for r in ok:
        assert r['http']==200 and r['model'] in RESPONSES and r['reserved']==guarded(nano(r['usd']))
        assert sha(r['body'])==r['sig'] and r['c'] not in r['body']
        assert (r['c'],r['sig']) not in duplicate
        duplicate.add((r['c'],r['sig']))
        b=json.loads(r['body'])
        assert set(b)=={'model','reasoning_effort','max_tokens','messages','response_format'}
        assert b['model']==MODEL and b['reasoning_effort']=='low' and b['max_tokens']==MAXOUT
        for m in b['messages']:
            assert set(m)=={'role','content'}
            if m['role']=='user':
                payload=json.loads(m['content'])
                assert set(payload)<={'instruction','observation','own_policy_receipt'}
                if 'observation' in payload:assert set(payload['observation'])==allowed
                if 'own_policy_receipt' in payload:
                    assert set(payload['own_policy_receipt'])<={'status','action','delegated','observed_discard','original_target','current_target'}
        assert not re.search(r'sk-[a-zA-Z0-9_-]{18,}',r['answer'])
    for r in records:
        assert all(k in inputs['cases'] for k in [r['case']])
    costs['billed_incomplete_inputs']=sum(r['c']not in cases for r in ok)
    costs['requested_model']=MODEL;costs['reported_models']=dict(Counter(r['model']for r in ok))
    costs['model_billing']={m:dict(count=sum(r['model']==m for r in ok),
                usd=str(sum(Decimal(r['usd']) for r in ok if r['model']==m))) for m in costs['reported_models']}
    costs['requests_by_stage']={}
    for label in sorted({r['stage']for r in ok}):
        selected=[r for r in ok if r['stage']==label]
        costs['requests_by_stage'][label]=dict(n=len(selected),input=sum(r['ni'] for r in selected),
             output=sum(r['no'] for r in selected),reasoning=sum(r['reason']for r in selected),
             median_s=round(statistics.median(r['ended']-r['started'] for r in selected),1),
             usd=str(sum(Decimal(r['usd']) for r in selected)))
    costs['finish_reasons']=dict(Counter(str(r['finish']) for r in ok))
    costs['elapsed_inference_s']=round(max((r['ended']for r in ok),default=ps[0]['started'])-ps[0]['started'],1)
    costs['unstarted']=[k for k in inputs['cases'] if k not in {r['c'] for r in ps}]
    costs['partial']=[k for k in sorted({r['c'] for r in ps}) if k not in cases]
    costs['coverage']=dict(Counter(r['c'].split('-')[2] for r in ok))
    answers=[dict(case=r['c'],stage=r['stage'],sig=r['sig'],answer=r['answer']) for r in ok if r['c']in cases]
    receipts=[]
    completion={r['id']:i+1 for i,r in enumerate(sorted(ok,key=lambda x:(x['ended'],x['id'])))}
    for r in ps:
        row={k:r[k] for k in ('id','c','stage','sig','state','http','model','finish','ni','no','hit','reason','usd')}
        row['s']=round(r['started']-ps[0]['started'],3)
        row['duration']=round(r['ended']-r['started'],3) if r['ended'] else None
        row['completed_case']=r['c'] in cases
        row['completion_order']=completion.get(r['id'])
        row['est_drop']=str(estimated_drop(r['usd'])) if r['usd'] else None
        receipts.append(row)
    return inputs,records,answers,receipts,costs
def collect(folder=None):
    inputs,records,answers,receipts,costs=snapshot()
    totals,starts,paths=compare(records,answers,CACHE,folder)
    saved_calls=[]
    for v in paths:
        if v['delegated']:
            key=v['case']
            row=next(x for x in records if x['case']==key)
            rs=next(x for x in row['branches'] if x['public_sha']==v['visible_signature'])
            assert rs['receipt']['delegated']
            window_order=(0,1) if int(row['initial_sha'][-1],16)%2 else (1,0)
            index=window_order.index(rs['i'])
            window_requests=[r for r in receipts if r['c']==key and r['stage'].startswith('window') and r['state']=='ok']
            selected=window_requests[2*index:2*index+2]
            assert [r['stage'] for r in selected]==['window_draft','window_review']
            saved_calls.extend(selected)
    costs['skippable_calls']=len(saved_calls)
    costs['skippable_receipt_usd']=str(sum((Decimal(r['usd']) for r in saved_calls),Decimal(0)))
    if folder:
        assert 'held' not in costs['states']
        write_log(folder/'choices.jsonl',records);write_log(folder/'answers.jsonl',answers)
        write_table(folder/'receipts.csv',receipts)
        write_json(folder/'metering.json',costs)
        write_json(folder/'protocol.json',inputs)
        for name in ('plan.md','experiment.py','route.py','meter.py','measure.py','offline.py','test_offline.py','collect.py'):
            output_bytes(folder/name,(HERE/name).read_bytes())
        output_bytes(folder/'CLOSED',b'Archive only. All charges belong to original ledger. No new dispatch.\n')
    return totals,starts,paths,costs
if __name__=='__main__':
    totals,ss,pp,costs=collect()
    print(dump({k:v for k,v in costs.items() if k in ['states','usd','drop','estimated','peak_concurrency','reported_models','finish_reasons','skippable_calls']}))
    print('completed',len(ss),'missing',len(totals['missing']))
    for kind in ('tight','open'):
        if kind in totals:
            r=totals[kind]
            print(kind,dump({k:r[k] for k in ('n','initial','gate_counts','delegated','per_start','per_branch','free_draft_review','delegated_consequence','correct_rule_lost_in_review')}))
