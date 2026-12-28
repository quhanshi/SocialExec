"""Offline only. Replay public-history rules at each observed fork and enumerate the legal moves.
Use: python -B prefix_review.py RESULTS_DIR --cache LOCAL_HLE_CACHE [--verify]
"""
from pathlib import Path
import argparse,csv,io,json
from collections import Counter,defaultdict
from socialrsi.experiments.hanabi_gap import design,hle,protocol,scoring,audit

def read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))

def data(path):
    rows=[json.loads(s) for s in path.read_text(encoding='utf-8-sig').splitlines() if s]
    assert len(rows)==len({r['case'] for r in rows})
    return {r['case']:r for r in rows}

def rate(values):
    xs=[x for x in values if x is not None]
    return dict(k=sum(bool(x) for x in xs),n=len(xs))

def cond(pair):
    return rate(y for x,y in pair if x)

def writes(path,raw,verify=False):
    if verify:assert path.read_bytes()==raw,path.name
    else:path.write_bytes(raw)

def by_cell(items):
    rows=[r for item in items for r in item['rows']]
    stat={'starts':len(items),'paths':len(rows),'legal_actions':sum(x['alternatives']for x in rows),
          'common_saving_action':sum(x['joint']>0 for x in items),'terminal_actions':sum(x['terminal']for x in rows)}
    results={}
    for rule in ['direct','checked','PublicHistory','CurrentFive','LastOnly','KeepOld','PlayFirst']:
        pairs={}
        missing=0
        for item in items:
            ys=[r[rule]for r in item['rows']]
            pairs[item['case']]=all(ys) if None not in ys else None
        groups=defaultdict(list)
        for item in items:groups[item['block'],item['wait']].append(pairs[item['case']])
        results[rule]={'single':rate(r[rule]for r in rows),'pair':rate(pairs.values()),
                       'quartet':rate(all(g) for g in groups.values() if len(g)==2 and None not in g)}
    stat['outcomes']=results
    stat['any_safe_points_instead']=cond((r['direct']is False,r['points']>0)for r in rows)
    stat['attempted_play']=cond((r['direct']is False,(r['action']or '').startswith('play:'))for r in rows)
    stat['same_move']=rate(i['fixed']for i in items)
    stat['same_protection']=rate(i['same_hint']for i in items)
    stat['correct_components']=dict(Counter(i['initial_parts']for i in items))
    controlled=defaultdict(dict)
    for item in items:controlled[item['block'],item['wait']][item['prior']]=item
    paired_initial=[(z['oldest'],z['newest']) for z in controlled.values() if len(z)==2]
    stat['historical_reversal']={'slots_switched':rate(x['predicted']!=y['predicted']for x,y in paired_initial
          if x['predicted']is not None and y['predicted']is not None),
        'both_preferences_correct':rate(x['pref']and y['pref']for x,y in paired_initial),
        'both_slots_correct':rate(x['slot']and y['slot']for x,y in paired_initial),
        'same_middle':rate(x['mid']==y['mid'] for x,y in paired_initial),
        'both_preference_right_but_same_slot':cond((x['pref']and y['pref'],x['predicted']==y['predicted'])
          for x,y in paired_initial if x['predicted']is not None and y['predicted']is not None)}
    stat['probe_components']={}
    for name in ('valid','changed'):
        ss=[r for r in rows if r['path']==name and r['good'] and r['probe_present']]
        stat['probe_components'][name]={k:rate(r[k]for r in ss) for k in ('pref','slot','due','all','same_wrong_slot')}
        stat['probe_components'][name]['patterns']=dict(Counter(''.join('1' if r[k]else'0' for k in ('pref','slot','due')) for r in ss))
        stat['probe_components'][name]['observed']=rate(r['probe_present']for r in rows if r['path']==name and r['good'])
    return stat

def verify(h,root,final):
    meta=read(root/'protocol.json')
    src=Path(scoring.__file__).parent
    import hashlib
    for name,sig in meta['source'].items():
        if name=='adapter.py':continue
        assert hashlib.sha256((src/name).read_bytes()).hexdigest()==sig,name
    bank=design.cases(meta['blocks'])
    assert set(bank)==set(meta['cases'])
    raw={m:data(root/m/'records.jsonl')for m in ('direct','checked')}
    scored={m:data(root/m/'scored.jsonl')for m in raw}
    if final:assert set(bank)==set(raw['direct'])==set(raw['checked'])
    for mode in raw:
        rs=scoring.evaluate(h,bank,list(raw[mode].values()),[meta['method']],mode,meta['origin'])
        assert {r['case']:r for r in rs}==scored[mode]
        assert scoring.report(rs,[meta['method']])==read(root/mode/'metrics.json')
    analyzed=[]
    for key in sorted(raw['checked']):
        c=bank[key];a=raw['direct'][key];z=raw['checked'][key]
        d=scored['direct'][key];q=scored['checked'][key]
        assert all(a[k]==z[k]for k in ('middle','judgment','plan'))
        if not d['paths']:continue
        choices=iter(a['middle'])
        start,steps,bs=design.play_prefix(h,c,lambda _:next(choices))
        assert len(bs)==2
        j=a.get('judgment') or {};old=design.anchors(start)
        good_side=j.get('side')==c.initial
        good_set=sorted(j.get('critical')or[])==sorted(old.values())
        good_slot=j.get('target_slot')==old[c.initial]
        flags=''.join('1'if b else'0'for b in (good_side,good_set,good_slot))
        assert (flags=='111')==(d['judgment'] is True)
        case=dict(case=key,block=c.block,wait=c.wait,stratum=c.budget,prior=c.initial,initial_parts=flags,
                  pref=good_side,slot=good_slot,predicted=j.get('target_slot'),mid=steps)
        traces=[];safe_sets=[];hinted=[]
        for b in bs:
            v=b.current
            p=next(x for x in d['paths']if x['side']==b.side)
            e=next(x for x in q['paths']if x['side']==b.side)
            for row in (a,z):assert row['branches'][b.side]['observation_sha256']==protocol.fingerprint(v)
            sibling=a['branches'][b.side]['events'][-1]
            checked=z['branches'][b.side]['events'][0]
            assert sibling['kind']=='sibling' and checked['kind']=='asked' and checked['value']==sibling['value']
            st=sibling['value'] or {}
            end={move:design.consequence(h,c,b,move)for move in v['legal']}
            safe={move for move,r in end.items()if r['saved']}
            normal={move for move,r in end.items()if not r['terminal']}
            if b.warned:assert safe==normal
            else:assert safe==set(design.moves_to_protect(v,b.at_risk)) and len(safe)==2
            assert all(r['saved']==(r['loss']==0) for r in end.values() if not r['terminal'])
            safe_sets.append(safe)
            for path in (p,e):
                if path['action'] is not None:
                    assert all(path[k]==val for k,val in end[path['action']].items())
                else:assert path['error'] and path['saved'] is None
            valid=p['path']=='valid'
            assert valid==(b.side==c.initial)
            parsed=p['sibling_correct'] is not None
            pref=st.get('side')==b.side
            slot=st.get('slot')==b.at_risk
            due=st.get('due')==valid
            if parsed:assert (pref and slot and due)==p['sibling_correct']
            trace=dict(case=key,stratum=c.budget,path=p['path'],alternatives=len(end),terminal=len(end)-len(normal),saving_count=len(safe),
                early=b.warned,direct=p['saved'],checked=e['saved'],points=p['points'],action=p['action'],
                good=bool(d['judgment'] and p['opportunity']),probe_present=parsed,pref=pref if parsed else None,
                slot=slot if parsed else None,due=due if parsed else None,all=p['sibling_correct'],
                same_wrong_slot=(not slot and st.get('slot')==old[b.side])if parsed else None)
            target={axis for axis,i in old.items() if p['action']in design.touched(start['partner_cards'][i])}
            assert len(target)<=1
            hinted.append(next(iter(target),None))
            for name in ('PublicHistory','CurrentFive','LastOnly','KeepOld','PlayFirst'):
                actor=audit.Rule(name)
                actor.respond(protocol.packet(protocol.RULES+' '+protocol.JUDGE,start))
                actor.respond(protocol.packet(protocol.PLAN,start))
                act=actor.respond(protocol.packet(protocol.ACT,v))['action']
                trace[name+'_move']=act
                trace[name]=end[act]['saved']
            traces.append(trace)
        case['joint']=len(safe_sets[0]&safe_sets[1])
        if not any(x['early'] for x in traces):assert case['joint']==0
        case['rows']=traces
        actions=[x['action']for x in traces]
        case['fixed']=actions[0]==actions[1] if None not in actions else None
        case['same_hint']=hinted[0]==hinted[1] if None not in hinted else None
        analyzed.append(case)
    stat={k:by_cell([i for i in analyzed if i['stratum']==k])for k in ('tight','open')}
    for group in stat.values():
        for mode in ('direct','checked'):
            vals=group['outcomes'][mode]
            assert vals['single']['n']<=group['paths']
    return stat,[r for i in analyzed for r in i['rows']]

def main(root,cache,verify_only,partial):
    with hle.HLE(cache)as h:stats,table=verify(h,root,not partial)
    assert table
    if not partial:
        for label in stats:
            for mode in ('direct','checked'):
                ref=read(root/mode/'metrics.json')[label]['methods']['Text']
                for short,name in [('single','single_rescue'),('pair','both_observed'),('quartet','four_rescues')]:
                    for i in ('k','n'):assert stats[label]['outcomes'][mode][short][i]==ref[name][i]
    buf=io.StringIO(newline='')
    out=csv.DictWriter(buf,fieldnames=list(table[0]));out.writeheader();out.writerows(table)
    writes(root/'prefix_audit.json',(json.dumps(stats,ensure_ascii=False,indent=2)+'\n').encode(),verify_only)
    writes(root/'alternatives.csv',buf.getvalue().encode('utf-8-sig'),verify_only)
    print('HLE replay verified',[(name,s['starts'],s['paths'],s['legal_actions'])for name,s in stats.items()])

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('root',type=Path);p.add_argument('--cache',type=Path,required=True)
    p.add_argument('--verify',action='store_true');p.add_argument('--partial',action='store_true')
    a=p.parse_args()
    if not __debug__:raise RuntimeError('Assertions are required')
    main(a.root,a.cache,a.verify,a.partial)
