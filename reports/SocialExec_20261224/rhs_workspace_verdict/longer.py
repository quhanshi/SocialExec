"""Post-hoc fixed-history sensitivity only. Complete eight future observations from the
already-frozen 50-round synthetic sequences. No new seed, policy action, handoff or inference.
"""
from common import *
from replay import review_case

def extend(games,probes,paired):
    out=[]
    with Guest('D')as b:
        for g in games:
            reset_box(b,'D')
            z=FIXED[g['case']]
            br=g['branch']
            plans=[]
            for i,(c,t)in enumerate(zip(publics(g),g['turns']),1):
                x=b.step(c)
                assert x==t['packet']
                if x['show']:
                    ident=review_case(g,t)
                    alt=probes[ident]['patch']
                    programs=dict(active=b.source,previous=b.backup,shown=resulting(b.source,b.backup,t['patch'],t['change']),
                                  hidden=resulting(b.source,b.backup,alt,b.preview(alt)))
                    plans.append((i,ident,programs))
                if x['receipt']:assert b.apply(t['patch'])==t['change']
            for i,ident,programs in plans:
                trace=[]
                for j in range(i+1,i+9):
                    v=public(g['evaluated_seat'],list(zip(z['focal'][:j-1],z[br][:j-1])))
                    pred=projection(b,v,programs)
                    trace.append(dict(at=j,y=z[br][j-1],q=truth(z,br,j),values=pred))
                before=paired[path(g),i]['trace']
                assert trace[:len(before)]==before
                out.append(dict(id=ident,case=g['case'],group=br,path=path(g),at=i,original=len(before),trace=trace))
    return out

if __name__=='__main__':
    games=[g for g in lines(DATA/'games.jsonl')if g['kind']=='fixed' and g['arm']=='D']
    probes={p['context']:p for p in lines(DATA/'copies.jsonl')}
    pairs0={(t['path'],t['at']):t for t in lines(DATA/'paired.jsonl')if t['kind']=='fixed'}
    with ThreadPoolExecutor(max_workers=3)as ex:
        tasks=[ex.submit(extend,games[i::3],probes,pairs0) for i in range(3)]
        out=sorted(sum([t.result()for t in tasks],[]),key=lambda r:(r['path'],r['at']))
    assert len(out)==len(pairs0)
    save_lines(DATA/'tail_fixed.jsonl',out)
    print(dump(dict(windows=len(out),rechecked=sum(t['original']for t in out),extended=sum(8-t['original']for t in out))))
