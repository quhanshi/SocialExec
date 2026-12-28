"""Recompute the study from sanitized CSV files. No third-party packages or credentials."""
import argparse
import csv
import hashlib
import json
import math
from pathlib import Path
from statistics import mean, median
from collections import Counter,defaultdict

HERE=Path(__file__).resolve().parent
GAMES=('ct','hanabi','rhs')


def check(cond,msg):
    if not cond:
        raise ValueError(msg)


def convert(key,z):
    raw={'scenario','game','arm','unit','partner','seat','termination','review_reason','observed','active','issue','colors','ranks','progress','initial',
         'move','base','state','opening','first_input','route','status','finish','result'}
    if key in raw or not z:
        return z
    return float(z) if key in {'score','usd','duration_s','forecast','prior_forecast','base_forecast'} else int(z)


def read(folder,name):
    with (folder/(name+'.csv')).open(encoding='utf-8-sig',newline='') as f:
        return [{k:convert(k,v) for k,v in row.items()} for row in csv.DictReader(f)]


def avg(xs):
    return round(mean(xs),6) if xs else None


def coverage_status(cov,r):
    return next(z['state'] for z in cov if z['arm']==r['arm'] and z['scenario']==r['scenario'])


def study(data):
    g=read(data,'games')
    a=read(data,'actions')
    cov=read(data,'coverage')
    fees=read(data,'billing')
    failures=read(data,'failures')
    extended=read(data,'play_overrides')
    met=json.loads((data/'receipt.json').read_bytes())
    rec=met['receipt']
    check(len(cov)==72 and len({(r['arm'],r['scenario']) for r in cov})==72,'missing planned cases')
    check(sum(r['state']=='complete' for r in cov)==len(g),'coverage')
    check(math.isclose(sum(r['usd'] for r in fees),float(rec['estimated']),abs_tol=1e-7) and
          abs(float(rec['estimated'])-float(rec['drop']))<1e-7 and float(rec['drop'])<=3,'cost mismatch')
    check(rec['peak_guard']<=3 and rec['peak']<=16 and met['cap']==3,'guard mismatch')
    check(Counter(f['state'] for f in fees)==rec['states'],'charges')
    check(len(g)<=72 and len({r['arm']+r['scenario'] for r in g})==len(g),'duplicate')
    actions=defaultdict(list)
    charges=defaultdict(list)
    for t in a:
        actions[t['arm']+t['scenario']].append(t)
    for f in fees:
        charges[f['arm']+f['scenario']].append(f)
    check(len(a)==sum(r['turns'] for r in g),'orphan turn')
    for z in cov:
        case=z['arm']+z['scenario']
        check(z['paid']==sum(f['state']=='ok' for f in charges[case]),'fee count')
        check(abs(z['usd']-sum(f['usd'] for f in charges[case]))<1e-7,'fee sum')
    actual={(z['scenario'],z['arm'],z['turn'],z['misfire']) for z in a if z['game']=='hanabi' and z['change_move'] and z['play']}
    check(actual=={(z['scenario'],z['arm'],z['turn'],z['misfire']) for z in extended},'override coverage')
    for z in extended:
        if z['observed']=='1':
            fireworks=[int(x) for x in z['progress'].split()]
            ranks=[int(x) for x in z['ranks'].split()]
            check(len(fireworks)==len(z['colors'].split()),'color constraints')
            check(z['playable']==sum(r==f for r in ranks for f in fireworks) and z['types']==len(fireworks)*len(ranks),'card constraints')
            check((z['playable'] or z['misfire']) and (z['playable']<z['types'] or not z['misfire']),'play outcome')
    for r in failures:
        check(coverage_status(cov,r)=='three_invalid_answers','failure status')
    for r in g:
        key=r['arm']+r['scenario']
        steps=actions[key]
        check([t['turn'] for t in steps]==list(range(1,r['turns']+1)),'non-sequential')
        check(r['requests']==r['billed']==sum(x['state']=='ok' for x in charges[key]),'billing count')
        check(abs(r['usd']-sum(x['usd'] for x in charges[key]))<1e-7,'billing sum')
        check(r['submitted']>=r['install'] and r['change_move']<=r['rule_branch']<=r['revised_exec'],'edits')
        check(r['turns']==50 if r['game']=='rhs' else r['turns']>=1, 'turn count')
        for k in set(steps[0])&set(r)-{'game','scenario','arm'}:
            check(sum(t[k] for t in steps)==r[k],key+' count '+k)
        for t in steps:
            check(not t['program'] or t['move']==t['active'],'changed automatic move')
            check(t['change_move']==int(bool(t['version'] and t['program'] and t['move']!=t['base'])),'move effect')
            check(t['reuse_move']==int(bool(t['change_move'] and not t['control'])),'reuse')
            check(t['manual_change']==int(not t['program'] and t['move']!=t['active']),'manual')
            if t['game']=='hanabi':
                check(t['convert']==int(t['manual_change'] and t['move'].startswith('PLAY') and
                     (t['active'].startswith('DISCARD') or t['active'].startswith('REVEAL'))),'play conversion')
                check(t['convert_miss']==t['convert']*t['misfire'],'misfire')
    coverage={(z['arm'],z['scenario']):z for z in cov}
    for z in cov:
        if z['arm']=='A':
            b=coverage[('B',z['scenario'])]
            check(z['opening']==b['opening'],'different starts')
            if z['first_input'] and b['first_input']:
                check(z['first_input']==b['first_input'],'different snapshots')
    overview={}
    comparisons=[]
    pair_map={r['arm']+r['scenario']:r for r in g}
    for game in GAMES:
        pairs=[]
        common=[]
        for r in sorted(g,key=lambda r:r['scenario']):
            j=r['scenario']
            if r['arm']!='A' or r['game']!=game or 'B'+j not in pair_map:
                continue
            b=pair_map['B'+j]
            check(all(r[k]==b[k] for k in ('seat','partner','unit','game')),'different identities')
            divergence=None
            mechanism='same'
            for t,u in zip(actions['A'+j],actions['B'+j]):
                check(t['observed']==u['observed'],'different before action')
                check(t['base']==u['base'],'starting program changed on the common prefix')
                if t['move']!=u['move']:
                    divergence=t['turn']
                    def source(row):
                        if row['program'] and row['change_move']:return 'program'
                        if not row['program'] and row['manual_diff_base']:return 'manual'
                        return 'base_move'
                    mechanism=source(t)+'/'+source(u)
                    break
                check(t['event_y']==u['event_y'],'different outcome to same move')
                if t['forecast']!='' and u['forecast']!='':
                    check(t['event_y'] in (0,1),'missing y')
                    common.append(((t['forecast']-t['event_y'])**2,(u['forecast']-u['event_y'])**2))
            if divergence is None:
                check(r['score']==b['score'] and r['turns']==b['turns'],'identical actions inconsistent')
            pairs.append(dict(scenario=j,unit=r['unit'],game=game,partner=r['partner'],seat=r['seat'],
                        a=r['score'],b=b['score'],delta=b['score']-r['score'],first=divergence,source=mechanism,
                        install_a=r['install'],install_b=b['install'],effect_a=r['effect'],effect_b=b['effect'],
                        moves_a=r['change_move'],moves_b=b['change_move'],calls_a=r['billed'],calls_b=b['billed']))
        comparisons.extend(pairs)
        ids={d['scenario'] for d in pairs}
        delta=[r['delta'] for r in pairs]
        units=sorted({r['unit'] for r in pairs})
        loo={u:avg([r['delta'] for r in pairs if r['unit']!=u]) for u in units} if len(units)>1 else {}
        byunit={u:avg([r['delta'] for r in pairs if r['unit']==u]) for u in units}
        partners=sorted({r['partner'] for r in pairs})
        byopp={name:dict(n=sum(r['partner']==name for r in pairs),
                       a=avg([r['a'] for r in pairs if r['partner']==name]),
                       b=avg([r['b'] for r in pairs if r['partner']==name]),
                       delta=avg([r['delta'] for r in pairs if r['partner']==name])) for name in partners}
        d=dict(n=len(ids),a=avg([z['a'] for z in pairs]),b=avg([z['b'] for z in pairs]),delta=avg(delta),
               median=median(delta) if delta else None,win=sum(x>0 for x in delta),tie=delta.count(0),
               loss=sum(x<0 for x in delta),same=sum(v['first'] is None for v in pairs),
               units=byunit,unit_avg=avg(list(byunit.values())),leave_out=loo,partners=byopp)
        d['common_forecasts']=dict(n=len(common),a=avg([x[0] for x in common]),b=avg([x[1] for x in common]))
        d['first_actions']=dict(Counter(t['source'] for t in pairs))
        for arm in 'AB':
            sub=[r for r in g if r['arm']==arm and r['scenario'] in ids]
            sums={k:round(sum(r[k] for r in sub),8) for k in sub[0] if type(sub[0][k]) in (int,float)} if sub else {}
            cnt={k:sum(r[k]>0 for r in sub) for k in sums}
            d[arm]=dict(sums=sums,games=cnt)
        overview[game]=d
    incomplete=[r['arm']+r['scenario']+' '+r['state'] for r in cov if r['state']!='complete']
    byarm={arm:dict(calls=sum(x['arm']==arm and x['state']=='ok' for x in fees),
                    usd=round(sum(x['usd'] for x in fees if x['arm']==arm),8),
                    input_tokens=sum(x['ni'] for x in fees if x['arm']==arm),
                    output_tokens=sum(x['no'] for x in fees if x['arm']==arm),
                    models=dict(Counter(x['route'] for x in fees if x['arm']==arm and x['state']=='ok')))
           for arm in 'AB'}
    return dict(overview=overview,arms=byarm,receipt=rec,incomplete=incomplete,failures=failures,overrides=extended,
                pairs=comparisons,turns=len(a),games=len(g),guide=met['guide'])


def plain(obj):
    return json.dumps(obj,ensure_ascii=False,indent=2,sort_keys=True)+'\n'


def save_or_check(path,content,build):
    if build:
        path.write_bytes(content.encode())
    else:
        check(path.read_bytes()==content.encode(),'file changed '+path.name)


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--build',action='store_true')
    parser.add_argument('--report',type=Path,default=HERE.parent)
    args=parser.parse_args()
    root=args.report
    src=root/'data'
    meta=study(src)
    check(hashlib.sha256((root/'SKILL.md').read_text(encoding='utf8').strip().encode()).hexdigest()==meta['guide'],'guide mismatch')
    save_or_check(src/'summary.json',plain(meta),args.build)
    trace=defaultdict(list)
    for r in read(src,'actions'):
        trace[r['arm']+r['scenario']].append([r[k] for k in ('turn','move','base','active','program','control',
                'version','install','swap','reset','change_p','misfire','review_reason','status')])
    payload=json.dumps(dict(**meta,trace=trace),ensure_ascii=False,sort_keys=True,separators=(',',':'))
    page=(root/'tools/view.html').read_text(encoding='utf8').replace('PAYLOAD_HERE',payload.replace('<','\\u003c'))
    save_or_check(root/'index.html',page,args.build)
    if not args.build:
        file=root/'integrity.json'
        known=json.loads(file.read_bytes())
        for name,digest in known.items():
            check(hashlib.sha256((root/name).read_bytes()).hexdigest()==digest,'hash '+name)
    print('Verified',len(meta['pairs']),'native pairs,',meta['turns'],'turns.')
    for name,r in meta['overview'].items():
        print(name,r['n'],r['a'],r['b'],r['delta'])
    print('USD',meta['receipt']['drop'])


if __name__=='__main__':
    main()
