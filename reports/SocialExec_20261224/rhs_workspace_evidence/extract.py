"""Verify a sealed predecessor and extract only the numbers needed for offline rescoring."""
from common_io import *

def extract():
    assert sha((HERE/'PLAN.md').read_bytes())==PLAN_HASH
    assert sha((OLD/'proof.csv').read_bytes())==PARENT_HASH
    for r in read_table(OLD/'proof.csv'):
        p=(OLD/r['file']).resolve()
        assert p.is_relative_to(OLD.resolve()) and len(p.read_bytes())==int(r['bytes'])
        assert sha(p.read_bytes())==r['sha256']
    games={'/'.join((g['kind'],g['case'],'D',g.get('branch','play'))):g
           for g in lines(OLD/'data/games.jsonl') if g['arm']=='D'}
    later={(v['path'],v['at']):v['trace']for v in lines(OLD/'data/tail_fixed.jsonl')}
    evidence={r['id']:r for r in read_table(OLD/'tables/matched_choices.csv')}
    turns={(x['path'],int(x['turn'])):x for x in read_table(OLD/'tables/turns.csv') if x['arm']=='D'}
    forks={(r['id'],int(r['limit'])):r for r in read_table(OLD/'tables/native_continuations.csv')}
    paths=[]
    for p in lines(OLD/'data/paired.jsonl'):
        at=p['at'];key=p['path'];name=p['id']
        decision=evidence[name]
        g=games[key]
        past=g['turns'][:at-1]
        assert g['turns'][at-1]['packet']['comparison']==p['prior']
        history=[[t['event']['my_choice'],t['event']['opponent_choice']]for t in past]
        trace=later.get((key,at),p['trace'])
        assert trace[:len(p['trace'])]==p['trace']
        raw=[dict(y=t['y'],q=t['q'],**{k:v[1]for k,v in t['values'].items()})for t in trace]
        rows=p['prior']['rounds']
        qr=[float(turns[key,j]['q']) for j,*_ in rows]
        for j,y,a,b in rows:
            assert [j,history[j-1][1],round(float(turns[key,j]['program']),8),round(float(turns[key,j]['previous_p']),8)]==[j,y,a,b]
        continuation={str(h):{k:int(forks[name,h][k])for k in ('length','gain','combined','immediate')} for h in (2,4,8)} if p['kind']=='native' else {}
        paths.append(dict(id=name,kind=p['kind'],case=p['case'],group=p['group'],at=at,
            history=history,rows=rows,priors=qr,leader=p['earlier'],hidden=p['pick_hidden'],shown=p['pick_shown'],
            different=int(decision['different_version']),same_name=int(decision['same_model']),
            original=len(p['trace']),future=raw,continuation=continuation))
    assert len(paths)==44 and len(evidence)==len({p['id'] for p in paths})==40
    points=[]
    for r in read_table(OLD/'tables/fixed_points.csv'):
        t=int(r['turn'])
        k='fixed/'+r['case']+'/D/'+r['group']
        x=turns[k,t]
        assert x['p']==r['D_p'] and x['q']==r['q']
        points.append(dict(case=r['case'],group=r['group'],turn=t,age=int(r['age']),q=float(r['q']),
              d=float(x['p']),r=float(r['R_p']),base=float(x['original']),base_explicit=int(x['original_explicit']),
              active=float(x['program']),previous=float(x['previous_p']) if x['previous_p'] else None,
              shown=int(x['times_shown'])>0,manual=int(x['manual'])))
    assert len(points)==128
    return dict(parent=PARENT_HASH,paths=paths,points=points,
                old=load(OLD/'pairs.json'),
                p03={r['case']:int(r['P03']) for r in read_table(OLD/'tables/native_pairs.csv')})

if __name__=='__main__':
    obj=extract()
    save(DATA/'prior.json',obj)
    print('Frozen decision paths',len(obj['paths']),'paired points',len(obj['points']))
