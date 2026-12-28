"""Local diagnostic. Recreate paired records from the *previous* trial, never sent for inference."""
from common import *

def segment(games):
    out=[]
    with Guest('R') as box:
        for g in games:
            reset_box(box,'R')
            todo=[]
            for i,(c,r)in enumerate(zip(publics(g),g['turns']),1):
                x=box.step(c)
                assert all(x[k]==v for k,v in r['packet'].items() if k!='shadow')
                y=r['event']['opponent_choice']
                for row,choices in todo:
                    if i-row['at']>8:continue
                    pred=projection(box,c,choices)
                    row['predictions'].append([i,y,pred['active'][1],pred['previous'][1]])
                if x['receipt']:
                    if x['comparison']:
                        data=x['comparison']
                        case=dict(case=g['case'],kind=g['kind'],group=label(g),at=i,
                           known=data['n'],active=data['active']['brier'],previous=data['previous']['brier'],
                           past=leader(data),selected=selected(x,r['change']),predictions=[])
                        out.append(case)
                        todo.append((case,dict(active=box.source,previous=box.backup)))
                    change=box.apply(r['patch'])
                    assert change['version']==r['change']['version'] and change['result']==r['change']['result']
    return out

def summarizes(raw):
    rows=[]
    for t in raw:
        for k in (2,4,8):
            v=t['predictions'][:k]
            if not v:continue
            a=fmean((z[2]-z[1])**2 for z in v)
            b=fmean((z[3]-z[1])**2 for z in v)
            rows.append({**{z:v for z,v in t.items()if z!='predictions'},'limit':k,'size':len(v),
                         'next_active':a,'next_previous':b,
                         'last_winner':a if t['past']!='previous' else b,
                         'follows':None if t['past']=='tie' or abs(a-b)<1e-9 else int((a<b)==(t['past']=='active'))})
    out=[]
    for (group,k),v in groupby(rows,['group','limit']):
        observed=[r for r in v if r['follows'] is not None]
        out.append(dict(group=group,limit=k,windows=len(v),previous_ahead=sum(r['past']=='previous'for r in v),
                active=avg(r['next_active']for r in v),previous=avg(r['next_previous']for r in v),
                last_winner=avg(r['last_winner']for r in v),strict=len(observed),same_winner=sum(r['follows']for r in observed)))
    return rows,out

if __name__=='__main__':
    assert sha((OLD/'proof.csv').read_bytes())=='8f76a88330ee7ef5cdd3a0adee25612a581d83cd44365ab248b309d792bde8e3'
    games=[x for x in lines(OLD/'data/games.jsonl')if x['arm']=='C']
    assert len(games)==44
    with ThreadPoolExecutor(max_workers=3)as ex:
        raw=sum(ex.map(segment,[games[j::3] for j in range(3)]),[])
    rows,out=summarizes(raw)
    save_lines(DATA/'prior_local.jsonl',raw)
    table(HERE/'tables/prior_windows.csv',rows)
    table(HERE/'tables/prior_local.csv',out)
    print(dump(dict(paths=len(games),opportunities=len(raw),summary=[r for r in out if r['limit']==8])))
