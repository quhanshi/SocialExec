"""Recompute the published numbers from redacted tables with Python's standard library."""
from collections import Counter
import csv
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
from statistics import mean

root=Path(__file__).resolve().parents[1]
data=root/'data'


def tab(n):
    with (data/(n+'.csv')).open('r',encoding='utf-8-sig',newline='') as f:
        return list(csv.DictReader(f))


def require(ok,label):
    if not ok:
        raise ValueError(label)


def check():
    s=json.loads((data/'summary.json').read_bytes())
    require(s['paired']==33 and s['phase']=='verified' and s['trial_paths']==72,'sample')
    g,p,a,t,b,f,h,c,i=[tab(n) for n in ('games','pairs','actions','pytest','billing','failures','plays','play_checks','installed')]
    good={r['scenario'] for r in p}
    by={(r['arm'],r['scenario']):r for r in g}
    require(len(by)==len(g)==72 and len(good)==len(p)==33,'pair count')
    require({(r['arm'],r['scenario']) for r in g if r['complete']=='0'}==
            {(r['arm'],r['scenario']) for r in f}=={('B','D05'),('B','D15'),('V','D20')},'missing outcomes')
    require(good=={r['scenario'] for r in g if all(by[x,r['scenario']]['complete']=='1' for x in 'BV')},'pairing')
    require(sum(r['finish']=='length' for r in b)==31 and all(r['http']=='200' and r['state']=='ok' for r in b)
            and len(set(r['id'] for r in b))==len(b)==502,'request records')
    require(sum(Decimal(r['usd']) for r in b)==Decimal(s['ledger']['drop'])==Decimal('0.98936006')<=5,'wallet')
    for (arm,scenario),game in by.items():
        bills=[r for r in b if (r['arm'],r['scenario'])==(arm,scenario)]
        require(len(bills)==int(game['requests']) and all(sum(Decimal(r[k]) for r in bills)==Decimal(game[k])
                for k in ('usd','tokens_in','tokens_out')),'per-episode cost')
        if game['complete']=='1':
            acts=[r for r in a if (r['arm'],r['scenario'])==(arm,scenario)]
            require(len(acts)==int(game['turns']) and sum(int(r['requests']) for r in acts)==len(bills),'turns')
            require(all(sum(int(r[k]) for r in acts)==int(game[k]) for k in
                        ('install','control','revised_exec','change_move','effect','reuse_move','tests','misfire','play')),
                    'action rollup')
    for row in p:
        k=row['scenario']
        require(all(by[x,k]['score']==row[x] for x in 'BV') and
                float(row['V'])-float(row['B'])==float(row['delta']),'paired scores')
    for game,r in s['scores'].items():
        sub=[x for x in p if x['game']==game]
        require(len(sub)==r['n'] and all(mean(float(x[k]) for x in sub)==r[k] for k in 'BV'),'mean')
        units=set(x['unit'] for x in sub)
        diff=[float(x['delta']) for x in sub]
        omitted=[mean(float(x['delta']) for x in sub if x['unit']!=u) for u in units]
        require(mean(diff)==r['diff'] and [min(omitted),max(omitted)]==r['without_one_unit']
                and sum(d>0 for d in diff)==r['up'] and diff.count(0)==r['same']
                and sum(d<0 for d in diff)==r['down'],'group sensitivity')
    require(len(t)==11 and sum(int(r['authorized']) for r in t)==10 and all(r['status']=='pass' for r in t)
            and sum(int(r['total']) for r in t)==246 and len(i)==31,'tests')
    require({(r['scenario'],r['turn'],r['source']) for r in t if r['authorized']=='1'}==
            {(r['scenario'],r['turn'],r['revision']) for r in i if r['arm']=='V'},'test-to-install')
    require(Counter((x['arm'],x['status']) for x in i)=={('V','pass'):10,('B','pass'):18,
            ('B','uncovered'):2,('B','failed'):1},'post-hoc tests')
    require(all(r['actor']=='manual' and r['misfire']=='1' for r in c if r['rule_result']=='impossible'),'attribution')
    require(len(a)==2062 and len(h)==236,'raw coverage')
    for arm,profile in [('B',(1016,216,21,58,46,114,14,11,6,4,2)),('V',(1006,255,10,24,18,113,16,24,12,9,7))]:
        turns=[r for r in a if r['scenario'] in good and r['arm']==arm]
        plays=[r for r in h if r['scenario'] in good and r['arm']==arm]
        manual=[r for r in plays if r['actor']=='manual']
        actual=(len(turns),*(sum(int(r[k]) for r in turns) for k in ('requests','install','change_move','reuse_move')),
                len(plays),sum(int(r['misfire']) for r in plays),len(manual),sum(int(r['misfire']) for r in manual),
                sum(r['public_test']=='impossible' for r in plays),sum(int(r['known_one_higher']) for r in c if r['arm']==arm))
        require(actual==profile,'published profile '+arm)
    views={(x['arm'],x['scenario'],x['turn']):x for x in a
           if x['scenario'] in good and x['game']=='hanabi' and x['control']=='1'}
    both={(k,t) for arm,k,t in views if arm=='B' and ('V',k,t) in views and
          views[arm,k,t]['observed']==views['V',k,t]['observed']}
    require(len(both)==31 and Counter(r['arm'] for r in c if r['rule_result']=='impossible'
            and (r['scenario'],r['turn']) in both)=={'B':3,'V':4},'same visible situation')
    if (root/'integrity.json').is_file():
        for path,digest in json.loads((root/'integrity.json').read_bytes()).items():
            require(sha256((root/path).read_bytes()).hexdigest()==digest,'file changed: '+path)
    print('Verified: 72 paths, 33 complete pairs, 502 receipts, 11 test reports, 31 installs, USD 0.98936006')


if __name__=='__main__':
    check()
