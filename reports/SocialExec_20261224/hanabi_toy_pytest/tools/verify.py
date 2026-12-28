"""Recompute the published counts without a Docker daemon or the private archive."""
from collections import Counter
import csv
import hashlib
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
DATA=ROOT/'data'


def read(name):
    with (DATA/(name+'.csv')).open(encoding='utf-8-sig',newline='') as f:
        return list(csv.DictReader(f))


def check(v, msg):
    if not v:
        raise ValueError(msg)


def main():
    for path,expected in json.loads((ROOT/'integrity.json').read_bytes()).items():
        check(hashlib.sha256((ROOT/path).read_bytes()).hexdigest()==expected,path)
    rows=read('checks')
    versions=read('versions')
    replay=read('replay')
    s=json.loads((DATA/'results.json').read_bytes())
    check(len(rows)==s['tests']==1606 and len(versions)==s['versions']==11,'coverage')
    check(Counter(r['pytest'] for r in rows)==s['counts'],'test outcomes')
    unique=set()
    for r in rows:
        h,n,i=map(int,(r['progress'],r['rank'],r['slot']))
        key=(r['version'],r['color'],h,n,i)
        check(key not in unique and r['color']!='W' and h!=1 and i not in {0,3},'case disjointness')
        unique.add(key)
        check(r['pytest']=={'certain':'passed','impossible':'failed'}.get(r['result'],'skipped'),'classification')
        if r['result'] in ('certain','impossible'):
            check((n==h)==(r['result']=='certain'),'visible rule')
    for v in versions:
        sample=[r for r in rows if r['version']==v['version']]
        check(sum(r['pytest']=='skipped' for r in sample)==int(v['other']),'skipped')
        for group,num in [('pair',2),('extra',144)]:
            part=[r for r in sample if r['group']==group]
            check(len(part)==num,'grid')
            for flag,result in [('impossible','failed'),('playable','passed')]:
                check(int(v[group+'_'+flag])==sum(r['pytest']==result for r in part),'per-function results')
    for group in ('pair','extra'):
        alerts=sorted({r['version'] for r in rows if r['group']==group and r['pytest']=='failed'})
        check(alerts==s[group+'_alerts'],'reported alerts')
    check([v['version'] for v in versions if int(v['other'])==146]==s['no_play'],'no action coverage')
    observed=[r for r in replay if r['original']=='1']
    later=[r for r in replay if r['original']=='0']
    check(len(observed)==3 and len(later)==2,'snapshot count')
    check(sorted(r['case'] for r in observed if r['actual_misfire']=='1')==s['pair_alerts']==s['extra_alerts'],'historical events')
    check(sorted(r['case'] for r in later)==s['pair_alerts'] and
          all(r['actual_misfire']=='' and r['verdict']=='defer' for r in later),'later version annotations')
    print('Verified',len(versions),'versions,',len(rows),'examples,',len(observed),'archived overrides,',len(later),'later revisions.')
    print(s['counts'],s['pair_alerts'])


if __name__=='__main__':
    main()
