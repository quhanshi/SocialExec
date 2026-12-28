from pathlib import Path
import collections as co, json,csv,itertools,sqlite3,os,re,sys
from collections import Counter,defaultdict
R=Path('reports');P=R/'SocialExec_20261220';R24=R/'SocialExec_20261224';R25=R/'SocialExec_20261225';U=Path('runs');G=('ct','rhs','hanabi')
def data(f):
 with Path(f).open(encoding='utf-8-sig') as fp:return list(csv.DictReader(fp))
def getj(f):return json.loads(Path(f).read_bytes())
def js(f):
 with Path(f).open(encoding='utf-8-sig') as fp:
  for l in fp:
   if l.strip():yield json.loads(l)
def db(f):
 return sqlite3.connect(Path(f).resolve().as_uri()+'?mode=ro',uri=True)
loops=['unified_1224/run01','skill_1224/pair01','checked_live_1225/pair01','face_live_1225/pair01','history_live_1225/pair01','expand_1225/private/G']

import argparse, hashlib, math
from contextlib import closing
p=argparse.ArgumentParser()
p.add_argument('--work',type=Path,default=Path(__file__).resolve().parent.parent,help='Directory with the local live-run databases')
p.add_argument('--out',type=Path,default=Path(__file__).resolve().parent)
args=p.parse_args()
W=args.work
OUT=args.out
OUT.mkdir(exist_ok=True,parents=True)
records=[]
observed=set()
dups=Counter()
phases=['早期整局','P60–63','P67–80','RHS 交还等专项','循环与 Skill、pytest','历史回放初测','历史回放扩展']
methods=['普通纯文本','增强文本','其他基线','历代工作区及专项','最新 H']
def add(phase,run,key,arm,pair,score,*,kind=3,trial='main',reuse=False,called=True,src='',end=''):
 g,protocol,item,seat,other,se,rep=pair.split('::')
 assert g in G and se.startswith("s") and rep.startswith('r'),pair
 assert (run,key) not in observed,(run,key)
 observed.add((run,key))
 ok=score is not None and score!=''
 if ok:
  v=float(score)
  assert -100000 < v < 100000 and (g!='rhs' or -50<=v<=50 and v%2==0) and (g!='hanabi' or 0<=v<=25),(pair,score)
 # No raw responses, code, prompts, credentials or accounting data are exported.
 records.append(dict(game=g,phase=phases[phase],run=run,arm=arm,method=methods[kind],trial=trial,
     valid=int(ok),score=float(score) if ok else '',shared_copy=int(reuse),model_used=int(called),
     single_play=int(ok and not reuse),model_play=int(ok and called and not reuse),item=item,seat=seat,
     other=other,seed=se,repeat=rep,protocol=protocol,pair=pair,record_id=key,source=str(src).replace('\\','/'),terminal=end))

# Use original benchmark logs, including old benchmark versions. P63/overlap is a mirror.
oldfiles=['ct','hanabi','rhs','socialexec_r15_p60','socialexec_p61','socialexec_p62','socialexec_p63','socialexec_p68']
seen={}
otherarms={'hypothetical_minds_adapted','tom_guide_adapted','cac_hanabi','codeact','codeact_memory','structured_rhs','k_level_ct','sherlock_hanabi'}
for dr in oldfiles:
 files=sorted((U/dr).rglob('episodes.jsonl'),key=lambda q:('overlap' in q.parts,str(q)))
 for f in files:
  for r in js(f):
   if r.get('run_mode') not in ('screen_live','dev_smoke') or r.get('benchmark') not in G:continue
   g=r['benchmark'];arm=r['arm']
   digest=hashlib.sha256(json.dumps(r,sort_keys=True).encode()).hexdigest()
   if digest in seen:
    assert 'overlap' in f.parts and dr=='socialexec_p63'
    dups[g]+=1
    continue
   seen[digest]=f
   assert 'overlap' not in f.parts and r['model_calls']>0
   ok=r['primary_score'] is not None and not r['parse_failed'] and not r.get('failure_reason')
   assert ok==(r['termination_reason']!='parse_failed')
   if arm=='text_base':kind=1 if dr=='socialexec_r15_p60' else 0
   elif arm in ('response_text','forecast_text','archive_text'):kind=1
   elif arm in otherarms:kind=2
   else:
    assert arm.startswith('socialexec'),arm
    kind=3
   add(0 if dr in G else 2 if dr=='socialexec_p68' else 1, f.parent.relative_to(U).as_posix(),r['record_key'],arm,r['pair_key'],
       r['primary_score'] if ok else None,kind=kind,trial='smoke' if r['run_mode']=='dev_smoke' else 'main',src=f,end=r['termination_reason'])
assert sum(dups.values())==29,dups
# New text games and real workspace matches. Historical text, scripts, repeated P75 round 1 and suffix-only tests are not new matches.
for i,pattern,expected in [(67,'text/finished/*.json',60),(69,'finished/*.json',30),(70,'finished/*.json',15),
                           (71,'live/finished/*.json',15),(73,'finished/*.json',30),(75,'r[23]/finished/*.json',40),
                           (79,'*/text/*/finished/*.json',30),(80,'text/*/finished/*.json',6)]:
 folder=U/f'socialexec_p{i}'
 files=sorted(folder.glob(pattern));assert len(files)==expected,(i,len(files))
 for f in files:
  r=getj(f);a=r.get('episode',r)
  assert r.get('valid',True) and not r.get('parse_failed') and r['pair']==a['pair'] and a['score'] is not None
  assert a['end'] in ('withdrawn','deal_accepted','completed_50_rounds','life_exhausted','deck_exhausted')
  text=i in (67,79,80)
  if not r["calls"]:assert i==67 and a['end']=='withdrawn'
  add(2,f.parent.relative_to(U).as_posix(),f.stem,a['arm'],a['pair'],a['score'],kind=0 if text else 3,called=bool(r['calls']),src=f,end=a['end'])

# Recent 3-environment loop. Cross-check 6 separate source databases against exported tables.
check_files=[R24/'socialexec_loop_three/data/pairs.csv',R24/'skill_paired/data/games.csv',
             R24/'skill_pytest_paired/data/games.csv',W/'face_live_1225/face_rank_paired/data/games.csv',
             R25/'workspace_replay_paired/pairs.csv',R25/'expanded_development/native_pairs.csv']
native={}
controls=[]
for j,folder in enumerate(loops):
 path=Path(folder)/'loop.sqlite3'
 with closing(db(W/path)) as conn:
  rows={s:json.loads(v) for s,v in conn.execute('select scenario,payload from done order by scenario')}
  requestors={s for s, in conn.execute('select distinct scenario from req')}
 assert len(rows)==[36,72,72,72,72,192][j] and requestors<=rows.keys()
 table=data(check_files[j])
 ref={}
 for t in table:
  if j==0:ref[t['case']]=t['loop']
  elif j<4:ref[t['arm']+t['scenario']]=t['score']
  else:
   for k in ['V','H']:ref[k+t['case']]=t[k]
  if j in (0,5):controls.append(dict(game=t['game'],batch=folder,case=t['case'],score=t['base' if j==0 else 'P']))
 for s,r in rows.items():
  payload=r.get('payload') if j else r
  v=payload.get('score') if payload else None
  with_model=s in requestors
  if j<4:assert with_model
  if v is None:assert ref.get(s) in ('',None),(s,ref.get(s))
  else:assert float(v)==float(ref[s]),(s,v,ref[s])
  if j==0 and r['game']=='rhs':
   parts=r['pair'].split('::')
   native['_'.join(parts[2:5])]=r['pair']
  if j>=4:
   twin=rows[('H' if s[0]=='V' else 'V')+s[1:]]
   assert twin['pair']==r['pair'] and bool(twin.get('fork'))==bool(r.get('fork'))
   if not r.get('fork'):
    twin_scenario=('H' if s[0]=='V' else 'V')+s[1:]
    assert (s in requestors) != (twin_scenario in requestors)
    assert r['wire']==twin['wire'] and v==(twin.get('payload') or {}).get('score'),s
   else:assert with_model
  add(4 if j<4 else j+1,folder,s,r['arm'],r['pair'],v,kind=4 if r['arm']=='H' else 3,
      reuse=not with_model,src='work/'+path.as_posix(),end=(payload or {}).get('termination','') or '')
assert len(native)==12 and len(controls)==132
# Only original 50-turn games, no fixed histories, probes, frozen P03 controls or 8-turn rollouts.
hd=data(R24/'rhs_workspace_handoff/dev/native_pairs.csv')
asks={(r['case'],r['mode']):int(r['asks']) for r in hd}
rv=data(R24/'rhs_workspace_revision/tables/native_pairs.csv')
vd=data(R24/'rhs_workspace_verdict/tables/native_pairs.csv')
ev=[r for r in data(R24/'rhs_workspace_evidence/tables/pilot_games.csv') if r['batch']!='primary']
assert len(ev)==12 and all(r['complete']=='1' for r in ev)
for j,kind in enumerate(['handoff','revision','verdict','evidence']):
 folder=f'rhs_{kind}_1224'
 path=Path(folder)/('new.sqlite3' if j==3 else 'run.sqlite3')
 with closing(db(W/path)) as conn:
  rows=[(s,w,json.loads(p)) for s,w,p in conn.execute('select c,wave,payload from jobs order by c') if 'rhs_s' in s and w!='probe']
 assert len(rows)==[36,24,24,36][j]
 matches={}
 if j==0:reference={(r['case'],r['mode']):float(r['score'])for r in hd}
 elif j<3:reference={(r['case'],a):float(r[a])for r in (rv if j==1 else vd) for a in ('BC' if j==1 else 'RD')}
 else:reference={(r['case'],k):float(r[k]) for r in ev for k in 'ASE'}
 for s,w,r in sorted(rows,key=lambda t: (t[1]=='native_D',t[0])):
  case=r['case'];arm=r.get('arm',r.get('mode'))
  assert len(r['turns'])==50 and r['score'] is not None
  assert reference[case,arm]==r['score'],(case,arm,reference[case,arm],r['score'])
  digest=hashlib.sha256(json.dumps(r['turns'],sort_keys=True).encode()).hexdigest()
  shared=(case,digest) in matches and j in (0,2)
  called=j!=0 or asks[case,arm]>0
  if shared:assert j==2 or not called
  matches[case,digest]=s
  add(3,folder,s,arm,native[case],r['score'],reuse=shared,called=called,src='work/'+path.as_posix(),end='completed_50_rounds')
def counts(rows):
 a=[r for r in rows if r['valid']]
 return dict(scored=len(a),single=sum(r['single_play'] for r in a),model_play=sum(r['model_play'] for r in a),
             no_score=len(rows)-len(a),units=len(set(r['item'] for r in a)),seeds=len(set(r['seed'] for r in a)),
             conditions=len(set(r['pair'] for r in a)))
def summary(rows,keys):
 d=defaultdict(list)
 for r in rows:d[tuple(r[k] for k in keys)].append(r)
 return [dict(**dict(zip(keys,k)),**counts(rs))for k,rs in sorted(d.items())]
def save(name,rows):
 with (OUT/name).open('w',encoding='utf-8-sig',newline='') as fp:
  w=csv.DictWriter(fp,fieldnames=rows[0].keys())
  w.writeheader();w.writerows(rows)
main=[r for r in records if r['trial']=='main']
current=[r for r in main if r['method']==methods[4]]
for game in G:
 a=[r for r in main if r['game']==game]; b=[r for r in current if r['game']==game]
 print(game,counts(a),'H valid / scheduled',sum(r['valid'] for r in b),len(b))
 print('phases',[counts([r for r in a if r['phase']==k])['scored'] for k in phases])
 print('methods',[counts([r for r in a if r['method']==k])['scored'] for k in methods])
 print('shared',Counter(r['phase'] for r in a if r['valid'] and r['shared_copy']))
print('all',counts(main),'current valid / scheduled',sum(r['valid'] for r in current),len(current),'backup',dups)
def score_table(keys):
 return [{k:v for k,v in row.items() if k not in ('single','model_play')} for row in summary(main,keys)]

def verify_later():
 # Independent source tables. P75 round 1 was reported already in P73.
 for i,fn in [(67,'games'),(69,'games'),(70,'games'),(71,'online_games'),(73,'games'),(75,'pairs')]:
  table=data(P/f'p{i}'/f'{fn}.csv')
  rows=[r for r in main if r['run'].startswith(f'socialexec_p{i}/')]
  actual=Counter((r['pair'],r['arm'],r['score']) for r in rows)
  if i==75:
   ref=Counter((r['pair'],k,float(r[k])) for r in table if r['rep']!='1' for k in ['prior','compare'])
  else:
   ref=Counter((r['pair'],r.get('arm','checked'),float(r['score'])) for r in table if i!=67 or r['arm']=='text')
  assert actual==ref,(i,list((actual-ref).items())[:1],list((ref-actual).items())[:1])
 for i in [60,62,63]:
  rows=[r for r in main if f'_p{i}/' in r['run']]
  if i==63:
   ref=Counter((r['pair'],float(r[k]))for r in data(P/'p63/v01/pairs.csv')for k in ['text','candidate'])
   actual=Counter((r['pair'],r['score'])for r in rows)
  else:
   ref=Counter((r['game'],r['item'],r['seat'],r['other'],float(r['score'])) for r in data(P/f'p{i}/games.csv'))
   actual=Counter((r['game'],r['item'],r['seat'],r['other'],r['score'])for r in rows)
  assert actual==ref,i
verify_later()
matching=[]
totals=[]
by_method=defaultdict(set)
case_lookup={}
for row in main:
 if row['valid']:
  by_method[row['method']].add(row['pair'])
 if row['arm']=='V' and row['phase'] in phases[5:]:
  case_lookup[row['pair']]=row
for r in current:
 v=case_lookup[r['pair']]
 matching.append(dict(game=r['game'],case=r['record_id'][1:],item=r['item'],seat=r['seat'],other=r['other'],
                 H=r['valid'],V=v['valid'],paired_H_V=int(bool(r['valid'] and v['valid'])),
                 shared_H_V=int(bool(r['shared_copy'] or v['shared_copy'])),
                 **{name:int(bool(r['valid']) and r['pair'] in by_method[name]) for name in methods[:3]}))
for g in G:
 a=[r for r in main if r['game']==g]
 b=[r for r in matching if r['game']==g]
 totals.append(dict(game=g,**counts(a),**{m:sum(r['valid'] for r in a if r['method']==m) for m in methods},
    H_planned=len(b),H_units=len(set(r['item']for r in b if r['H'])),H_V=sum(r['paired_H_V'] for r in b),
    H_shared_valid=sum(r['shared_H_V']*r['paired_H_V'] for r in b),
    H_text=sum(r[methods[0]] for r in b),H_enhanced=sum(r[methods[1]] for r in b),H_external=sum(r[methods[2]] for r in b),
    H_program=sum(r['game']==g for r in controls),smoke=sum(r['valid'] for r in records if r['game']==g and r['trial']=='smoke')))
assert len(matching)==len(case_lookup)==len(controls)==132
assert Counter((t['game'],t['case']) for t in matching)==Counter((t['game'],t['case']) for t in controls)
assert all(math.isfinite(float(r['score'])) for r in controls)
assert [r['case'] for r in matching if not r['H']]==['D22','D39']
assert all(q['scored']==sum(q[m] for m in methods) for q in totals)
assert sum(r['scored'] for r in totals)==3303 and sum(r['single'] for r in totals)==3199
assert sum(r['H_text'] for r in totals)==27 and sum(r['H_external'] for r in totals)==0
assert sum(q['H_shared_valid'] for q in totals)==91
assert [q['scored'] for q in totals]==[1412,851,1040]
assert [q['single'] for q in totals]==[1401,815,983]
assert [q['model_play'] for q in totals]==[1400,809,983]
assert [q['H_text'] for q in totals]==[11,12,4]
save('summary.csv',totals)
save('current_matches.csv',matching)
save('games.csv',records)
save('batches.csv',score_table(['game','phase','run','arm','method']))
save('methods.csv',score_table(['game','method','arm']))
save('protocols.csv',summary(main,['game','protocol']))
save('stages.csv',summary(main,['game','phase']))
save('program_controls.csv',controls)
