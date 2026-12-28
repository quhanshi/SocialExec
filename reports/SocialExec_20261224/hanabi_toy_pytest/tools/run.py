"""Read a sealed Skill ledger and send no data outside this machine.

Use the project root as cwd. The host reads code as text only. All evaluation,
including pytest, uses the same networkless guest and AST/step checks as the experiment.
"""
import argparse
from collections import Counter
from contextlib import closing
import csv
import hashlib
import json
from pathlib import Path
import sqlite3
import subprocess

HERE=Path(__file__).resolve().parent
PROJECT=Path.cwd()
GUEST=PROJECT/'src/socialrsi/experiments/socialexec_loop/guest'
IMAGE='sha256:13b17740058fba4900bcf2207822cc87f9bc14123887bf6b5b28c0ca56313e66'
PROOF='01508fa17124e34bef7f57def030c5a700805f41949fd7f964a3514fdb177311'
BOOT="""import json,sys,os,pathlib
bundle=json.load(sys.stdin)
for key, text in bundle.items():
    if pathlib.PurePath(key).name!=key:raise RuntimeError('name')
    with open(key,'x',encoding='utf8') as f:f.write(text)
os.execv(sys.executable,[sys.executable,'-B','guest.py',sys.argv[1]])
"""


def sha(x):
    return hashlib.sha256(x.encode() if isinstance(x,str) else x).hexdigest()


def check(v,name):
    if not v:
        raise ValueError(name)


def isolate(phase,codes,snaps=None):
    paths=[HERE/'guest.py', HERE/'play_cases.py', *(GUEST/f for f in
            ('loop_edit.py','loop_events.py','loop_evidence.py'))]
    files={f.name:f.read_text(encoding='utf8') for f in paths}
    files['candidates.json']=json.dumps(codes,allow_nan=False)
    if phase=='replay':
        files['snapshots.json']=json.dumps(snaps,allow_nan=False)
    cmd=['docker','run','--pull=never','--rm','-i','--network','none','--read-only',
         '--user','1000:1000','--cap-drop','ALL','--security-opt','no-new-privileges:true',
         '--memory','384m','--memory-swap','384m','--cpus','1','--pids-limit','32',
         '--tmpfs','/work:rw,nosuid,size=24m,uid=1000,gid=1000',
         '--tmpfs','/tmp:rw,noexec,nosuid,size=16m,uid=1000,gid=1000',
         '-e','PYTEST_DISABLE_PLUGIN_AUTOLOAD=1','-e','PYTHONDONTWRITEBYTECODE=1','-w','/work',
         IMAGE,'python','-I','-B','-c',BOOT,phase]
    p=subprocess.run(cmd,input=json.dumps(files).encode(),capture_output=True,timeout=90)
    if p.returncode:
        msg=p.stderr.decode(errors='replace')
        raise RuntimeError('guest failed: '+' '.join(msg.splitlines()[-3:])[:330])
    return json.loads(p.stdout)


def archive(root):
    proof=(root/'verified.json').read_bytes()
    check(sha(proof)==PROOF and (root/'CLOSED').is_file(),'not the frozen study')
    known=json.loads(proof)['rows']
    codes={}; snapshots={}; facts={}
    db=(root/'loop.sqlite3').resolve().as_uri()+'?mode=ro'
    with closing(sqlite3.connect(db,uri=True)) as cn:
        pins=json.loads(cn.execute("select v from pin where k='design'").fetchone()[0])
        for name in ('loop_edit.py','loop_events.py','loop_evidence.py'):
            check(sha((GUEST/name).read_bytes())==pins['parent']['source']['guest/'+name],name)
        for k,raw in cn.execute("select scenario,payload from done where game='hanabi' order by scenario"):
            check(sha(raw)==known[k], 'record integrity')
            row=json.loads(raw)
            turns=row['payload']['turns']
            versions={}
            for t in turns:
                if t['edit']=='install' and t['changed']:
                    version=k+'-'+str(t['turn'])
                    source=t['attempts'][-1]['reply']['code']
                    check(t['version']==sha(source),'function hash')
                    codes[version]=source
                    versions[t['turn']]=version
            for t in turns:
                if not (t['program'] and t['move']!=t['base']['move'] and t['move']['action_type']=='PLAY'):
                    continue
                n=t['turn']
                check(n in versions,'no review at changed play')
                sid=versions[n]
                trial=len(t['attempts'])-1
                body=cn.execute("select body from req where scenario=? and turn=? and trial=? and state='ok'",
                                (k,n,trial)).fetchone()[0]
                check(any(w['turn']==n and w['trial']==trial and sha(body)==w['wire_sha256'] for w in row['wire']),
                      'prompt integrity')
                state=json.loads(json.loads(body)['messages'][1]['content'])
                view={name:state[name] for name in ('state','game','history','base','hint','stats')}
                check(view['base']==t['base'] and 'own_hand' not in view['state'],'seat view')
                later=[v for t0,v in versions.items() if t0>n]
                snapshots[sid]=dict(x=view,versions=[sid]+later[:1])
                facts[sid]=dict(move=t['move'],misfire=bool(t['public_feedback'][0]['misfire']))
    check(len(codes)==11 and len(snapshots)==3,'incomplete capture')
    return codes,snapshots,facts


def table(path,rows):
    with path.open('w',newline='',encoding='utf-8-sig') as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]))
        w.writeheader();w.writerows(rows)


def run(root,out):
    codes,snaps,facts=archive(root)
    results=isolate('tests',codes)
    detailed=[]
    for rec,ev in zip(results['rows'],results['events'],strict=True):
        key,group,color,height,rank,slot,action=rec
        test,outcome=ev
        check(action in ('certain','impossible','defer','forecast','other','review','ambiguous'),'invalid function')
        check(key+'-'+group in test and outcome=={'certain':'passed','impossible':'failed'}.get(action,'skipped'),
              'unrelated pytest error')
        check((action!='certain' or height==rank) and (action!='impossible' or height!=rank),'toy check')
        detailed.append(dict(version=key,group=group,color=color,progress=height,rank=rank,slot=slot,
                             result=action,pytest=outcome))
    by=[]
    for key in codes:
        small=Counter(z['result'] for z in detailed if z['version']==key and z['group']=='pair')
        more=Counter(z['result'] for z in detailed if z['version']==key and z['group']=='extra')
        check(sum(small.values())==2 and sum(more.values())==144,'grid size')
        by.append(dict(version=key,source_sha256=sha(codes[key]),pair_playable=small['certain'],
                       pair_impossible=small['impossible'],extra_playable=more['certain'],
                       extra_impossible=more['impossible'],other=146-sum(small[z]+more[z] for z in ('certain','impossible'))))
    # Only after testing, associate each warning with the outcome logged after the original move.
    replay=isolate('replay',codes,snaps)['replay']
    matches=[]
    for r in replay:
        sid=r['case']
        original=sid==r['version']
        if original:
            check(r['move']==facts[sid]['move'],'mismatch to recorded action')
            check((r['kind']=='impossible')==facts[sid]['misfire'],'mismatch to recorded evidence')
        m=r['move']
        matches.append(dict(case=sid,version=r['version'],original=int(original),verdict=r['kind'],
                           action=m['action_type'],index=m.get('card_index',''),actual_misfire=int(facts[sid]['misfire']) if original else ''))
    summary=dict(versions=len(codes),source_proof=PROOF,image=IMAGE,pytest=results['pytest'],
                 exit_code=results['exit'],tests=len(detailed),counts=dict(Counter(z['pytest'] for z in detailed)),
                 pair_alerts=[v['version'] for v in by if v['pair_impossible']],
                 extra_alerts=[v['version'] for v in by if v['extra_impossible']],
                 no_play=[v['version'] for v in by if v['other']==146],
                 original_overrides=len(snaps),old_and_later=len(matches),model_requests=0,usd=0)
    out.mkdir(exist_ok=True,parents=True)
    table(out/'checks.csv',detailed);table(out/'versions.csv',by);table(out/'replay.csv',matches)
    (out/'results.json').write_text(json.dumps(summary,sort_keys=True,indent=2),encoding='utf8')
    print(json.dumps(summary))


if __name__=='__main__':
    cli=argparse.ArgumentParser()
    cli.add_argument('archive',type=Path)
    cli.add_argument('output',type=Path)
    args=cli.parse_args()
    run(args.archive,args.output)
