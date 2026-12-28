"""Offline comparison only. Never send baseline moves or scores into the online process."""
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
import csv,json
from .native import HERE,RUN,WORKERS,panel,plan,sha,Path,require,opening,load_csv,freeze,games,prompt,dump


def jobs():
    rows={r["pair_key"]:(k,r) for k,r in panel().items()}
    pairs={s["pair_key"]:s for s in load_csv(HERE/'reference.csv')}
    require(set(pairs)==set(rows),'pair table')
    for p,r in pairs.items():
        k,t=rows[p]
        require(r['opening_sha256']==t['opening_sha256'],'text opening')
        yield k,t,"Text",Path(r["text_record"]),float(r['Text'])
    root=Path('runs/socialexec_p68')
    for r in load_csv(root/'summary/results.csv'):
        p=r['pair_key']
        k,t=rows[p]
        method={'T':'ToM-Guide','H':'Hypothetical Minds'}.get(r['method'],r['method'])
        file=root/r['trace']
        require(sha(file.read_bytes())==r['trace_sha256'] and r['opening']==t["opening_sha256"] and
                float(r['score'])==float(pairs[p][method]),'external alignment')
        yield k,t,method,file,float(r['score'])


def run(data):
    key,row,arm,path,score=data
    name,seat=row["benchmark"],row["evaluated_seat"]
    d=json.loads(path.read_bytes())
    if 'episode' in d:
        require(d['pair']==row['pair_key'] and d['valid'] and d['episode']['opening']==row['opening_sha256'],"pure text id")
        moves=d['episode']['moves']
        end=d['episode']['end']
    else:
        require(d['pair_key']==row['pair_key'],'trace mismatch')
        events=d['events']
        end=d['score_raw']['termination_reason']
        if name=='ct':
            moves=[dict(action=e['outcome'],**({'offer':e['offer_for_actor']} if e['outcome']=='propose' else {}))
                   for e in events if e["kind"]=="ct_action" and e['player']==seat]
        elif name=='hanabi':
            moves=[e['move'] for e in events if e['kind']=='hanabi_move' and e['player']==seat]
        else:
            moves=[{'action':e[seat+'_action']} for e in events if e['kind']=='rhs_round']
    digest=[]
    with opening(row) as (game,state):
        for i,m in enumerate(moves):
            require(not game.is_terminal(state),"early end "+key)
            obs=prompt.observation(game,state,seat,i+1)
            digest.append(sha(dump(obs)))
            games.advance(game,state,seat,m)
        require(game.is_terminal(state),"late end "+key)
        result=game.score(state)
        require(result["primary_score"]==score and result['termination_reason']==end,"score mismatch "+key+" "+arm)
    return dict(key=key,method=arm,score=score,termination=end,turns=len(moves),initial_view=digest[0] if digest else None,
                pair=row["pair_key"],opening=row["opening_sha256"],moves_sha=sha(dump(moves)))


if __name__=='__main__':
    plan.check_images()
    inputs=list(jobs())
    require(len(inputs)==111,"size")
    with ThreadPoolExecutor(WORKERS) as pool:
        rows=[]
        for n,item in enumerate(pool.map(run,inputs),1):
            rows.append(item)
            if n%12==0:print(n,flush=True)
    for k in panel():
        views={x['initial_view'] for x in rows if x['key']==k}
        require(len(views)==1,"first visible view mismatch "+k)
        pure=RUN/'pure'/(k+'.json')
        if pure.exists():
            steps=json.loads(pure.read_bytes())["turns"]
            require((steps[0]['visible_sha'] if steps else None) in views,"pure view mismatch "+k)
    freeze(RUN/'historical_replay.json',rows)
    print("verified",len(rows),sum(r["turns"] for r in rows),"turns",Counter(r['method'] for r in rows))
