"""Cross-check the two local ledgers without reading API keys, raw reasoning or answers."""
from collections import defaultdict,Counter
from contextlib import closing
from decimal import Decimal
import json
from .native import HERE,plan,sha,dump,require
from .billing import GEN,GW,ledger,gateway
from .summarize import write


def audit():
    groups=defaultdict(Counter)
    account=set()
    concurrency=[]
    readings=[]
    charged=Decimal(0)
    protections=0
    events=set()
    pending=set()
    signatures={}
    for key,root in (("generation",GEN),("main",GW)):
        with closing(ledger.open_db(root,True)) as db:
            db.execute("BEGIN")
            get=lambda k:json.loads(db.execute("SELECT v FROM pin WHERE k=?",(k,)).fetchone()[0])
            account.add(get('account'))
            cap=get('limits')[0]
            require(cap==(230000000 if root==GEN else 4770000000),"unrecognized limits")
            reads=list(db.execute("SELECT t,val FROM wallet"))
            readings+=list((t,Decimal(x)) for t,x in reads)
            held=0
            for r in db.execute("SELECT id,scenario,turn,trial,body,sig,state,started,ended,reserved,ni,no,reason,model,usd,http,finish FROM req ORDER BY id"):
                task=r['scenario']
                kind,task_id,*rest=task.split('/')
                game=task_id.rstrip("0123456789")
                stage=groups[(kind,game)]
                active=(task,r['turn'],r['trial'])
                require(active not in events,"duplicate successful response")
                request=json.loads(r['body'])
                require(signatures.setdefault(active,r['sig'])==r['sig'],"retry changed request")
                require(request['model']==plan.MODEL and request['reasoning_effort']=='low' and
                        request['max_tokens']==32768 and 'temperature' not in request and r['trial']==3 and
                        sha(r['body'])==r['sig'],"request settings")
                require(game in ('hanabi','ct','rhs') and kind in ('online','draft','table'),"unknown job")
                held+=r['reserved']
                concurrency.append((r['started'],1))
                if r['ended']:concurrency.append((r['ended'],-1))
                stage["requests"]+=1
                if r['state']=='ok':
                    events.add(active)
                    require(r['model'] in gateway.ALIASES and r['no']<=32768 and r['reason']<=r['no'],"response identity")
                    stage['ok']+=1
                    stage['input_tokens']+=r['ni']
                    stage['output_tokens']+=r['no']
                    stage['reasoning_inside_output']+=r['reason']
                    stage['quoted_usd']+=Decimal(r['usd'])
                    charged+=gateway.estimated_drop(r['usd'],r['model'])
                    stage['truncated']+=int(r['finish']=='length')
                else:
                    pending.add(active)
                    stage['missing_receipt']+=1
            require(held<=cap,"reservation overflow")
            protections+=held
    require(len(account)==1,"ledger identity")
    current=peak=0
    for t,d in sorted(concurrency):
        current+=d
        peak=max(peak,current)
    require(peak<=16,"shared concurrency")
    readings.sort()
    drop=readings[0][1]-readings[-1][1]
    require(drop<=5,"wallet decrease")
    columns=["requests","ok","input_tokens","output_tokens","reasoning_inside_output","quoted_usd","truncated","missing_receipt"]
    rows=[dict(stage=k,game=name,**{f:g[f] for f in columns}) for (k,name),g in sorted(groups.items())]
    print("requests",sum(r['requests'] for r in rows),"received",len(events),"outstanding",len(pending-events),
          "in_flight",current,"peak",peak,"receipts",sum(r['quoted_usd'] for r in rows),"estimated",charged,
          "drop",drop,"protected",protections/gateway.UNIT)
    if not current:
        write("costs.csv",rows)
        details=dict(usd_limit=5,peak=peak,unrecovered=len(pending-events),
            lost_attempts=sum(r["missing_receipt"] for r in rows),successful=len(events),
            quote_usd=str(sum(r['quoted_usd'] for r in rows)),estimated_debit_usd=str(charged),
            last_wallet_decrease_usd=str(drop.quantize(Decimal("0.00000001"))),
            reserved_including_losses=protections/gateway.UNIT)
        (HERE/"accounting.json").write_text(dump(details)+"\n",encoding="utf8")


if __name__=="__main__":audit()
