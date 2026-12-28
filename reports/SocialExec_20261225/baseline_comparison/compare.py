"""Rebuild same-start comparisons from SocialRSI locally. Reads episode metadata, no API."""
from pathlib import Path
from statistics import fmean
import csv, io, json, sys

OUT=Path(__file__).resolve().parent
R=Path("reports")
P=R/"SocialExec_20261220"
L=R/"SocialExec_20261224"/"socialexec_loop_three"/"data"
Q=R/"SocialExec_20261225"
BIG=Q/"expanded_development"
assert sys.argv[1:] in ([],["--check"])
verify=bool(sys.argv[1:])

def rows(path):
    with path.open(encoding="utf-8-sig",newline="") as f:
        return list(csv.DictReader(f))

def export(name, data):
    f=io.StringIO(newline="")
    w=csv.DictWriter(f,fieldnames=list(data[0]),lineterminator="\n")
    w.writeheader()
    w.writerows(data)
    raw=f.getvalue().encode("utf-8-sig")
    if verify:
        assert (OUT/name).read_bytes()==raw,name
    else:
        (OUT/name).write_bytes(raw)

def load(p):
    return json.loads(p.read_bytes())

pilot=rows(Q/"workspace_replay_paired"/"pairs.csv")
latest=rows(BIG/"native_pairs.csv")
model=load(L/"protocol.json")["model"]
jobs={j["condition"]:j for j in load(L/"protocol.json")["jobs"]}
bykey={(j["pair_key"],j["opening"]):k for k,j in jobs.items()}
assert len(bykey)==len(jobs)==len(pilot)==36
def number(v):
    return float(v) if v!="" else None
scores={r["case"]:dict(H=number(r["H"]),V=number(r["V"])) for r in pilot}
assert set(scores)==set(jobs) and {k for k,v in scores.items() if v['H'] is None}=={'D22','D39'}
for r in rows(L/"pairs.csv"):
    k=r["case"]
    assert [r[c] for c in ('unit','game','seat','partner')]==[jobs[k][c] for c in ('base_unit','benchmark','seat','partner')]
    scores[k]["Program"]=float(r["base"])

def episodes(label, run, arm="A"):
    for line in (Path("runs")/run/"episodes.jsonl").read_text(encoding="utf-8-sig").splitlines():
        r=json.loads(line)
        if r.get('arm_alias')!=arm:continue
        key=bykey.get((r["pair_key"],r["opening_sha256"]))
        if not key:continue
        j=jobs[key]
        assert (r['benchmark'],r["item_id"],r["evaluated_seat"],r["other_roles"],str(r["env_seed"]),r["protocol_version"])==tuple(
            j[x] for x in ("benchmark","base_unit","seat","partner","environment_seed","protocol"))
        assert r['model']==model and r['reasoning_effort']=='low' and not r['parse_failed'] and r['model_calls']>0
        if arm=="A":assert r["arm"]=="text_base"
        assert label not in scores[key],(run,key,label)
        scores[key][label]=float(r["primary_score"])

for g in ('ct','rhs'):
    for n in ('as012_screen_p3','as01234_screen_p4')+(('ac1f4f5_screen_rules2_p2','acff4_screen_rules2_p1') if g=='ct' else ('acc1c2_screen_p2',)):
        episodes('Text_'+n[-2:].upper(),g+'/'+g+'_'+n)
for stage in ("stage1","stage2"):
    episodes("Enhanced_P60","socialexec_r15_p60/"+stage)
    episodes("R15_P60","socialexec_r15_p60/"+stage,"SocialExec")
for part in ('ct','interactive'):
    episodes('Text_P61','socialexec_p61/A1/'+part)
    episodes('R17_P61','socialexec_p61/SD2/'+part,'SocialExec+Domain')
for part in ('ct_repeat_a','ct_repeat_b','rhs_cross','rhs_repeat'):
    episodes('Text_P62','socialexec_p62/'+part)
    episodes('R17_P62','socialexec_p62/'+part,'SocialExec+Domain')
for g in ('ct','rhs','hanabi'):
    episodes('Text_P63','socialexec_p63/text/original_'+g)
    episodes('R18_P63','socialexec_p63/v01/original_'+g,'SocialExec+Domain')

pairs=[]
for k,s in sorted(scores.items()):
    j=jobs[k]
    assert 'Enhanced_P60' in s and 'R15_P60' in s
    for col,val in s.items():
        if col=='H':continue
        pairs.append(dict(case=k,game=j['benchmark'],unit=j['base_unit'],seat=j['seat'],partner=j['partner'],
            version=j['protocol'],method=col,baseline=val,current=s['H'],
            difference=s['H']-val if s['H'] is not None and val is not None else None))

def stats(group,arm,items):
    ok=[x for x in items if x['difference'] is not None]
    if not ok:return
    units={r['unit'] for r in ok}
    diff=[z['difference'] for z in ok]
    omit=[fmean(r['difference'] for r in ok if r['unit']!=u) for u in units] if len(units)>1 else []
    return dict(panel='screen',group=group,baseline=arm,overlap=len(items),n=len(ok),units=len(units),
        H=round(fmean(z['current'] for z in ok),6),other=round(fmean(z['baseline'] for z in ok),6),
        delta=round(fmean(diff),6),wins=sum(x>0 for x in diff),ties=diff.count(0),losses=sum(x<0 for x in diff),
        omit_min=round(min(omit),6) if omit else None,omit_max=round(max(omit),6) if omit else None)

summary=[]
for g in ('ct','rhs','ToM2','WSLS','hanabi'):
    for a in sorted(set(z['method'] for z in pairs)):
        m=stats(g,a,[r for r in pairs if r['method']==a and g in (r['game'],r['partner'])])
        if m:summary.append(m)
assert all(len([r for r in latest if r['game']==g])==48 for g in ['rhs','hanabi'])
for g in ('rhs','hanabi'):
    for a in ('P','V'):
        x=[dict(unit=r['unit'],baseline=float(r[a]),current=float(r['H']),difference=float(r['H'])-float(r[a]))
           for r in latest if r['game']==g]
        y=stats(g,a,x)
        y['panel']='expanded'
        z=load(BIG/'result.json')['native'][g]['complete_comparisons']['H-'+a]
        assert abs(y['delta']-z['delta'])<1e-5 and y['wins']==z['better'] and y['losses']==z['worse']
        summary.append(y)

external=rows(Path('runs/socialexec_p68/summary/results.csv'))
assert len(external)==75
ref=[]
for g in ('ct','rhs','hanabi'):
    ts=[z for z in external if z['benchmark']==g]
    assert not any((z['pair_key'],z['opening']) in bykey or z['opening'][:14] in {r['unit'] for r in latest} for z in ts)
    groups={a:[r for r in ts if r['method']==a] for a in sorted({r['method'] for r in ts})}
    assert len(groups)==5 and len({frozenset(x['pair_key'] for x in v) for v in groups.values()})==1
    for a,u in groups.items():
        ref.append(dict(game=g,method=a,n=len(u),mean=round(fmean(float(r['score']) for r in u),6),
                        same_opening_text=round(fmean(float(r['text']) for r in u),6),current_overlap=0))
export('by_case.csv',pairs)
export('summary.csv',summary)
export('external_p68.csv',ref)
print('Verified 36 earlier starts, 96 expanded starts, 75 external results,',len(summary),'comparisons')
