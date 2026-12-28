"""Replay any completed cases using model final answers without network traffic.
The public archive has decisions and safe receipt fields. No key, headers, wallet values or gateway requests.
"""
from pathlib import Path
from collections import Counter
import csv,io,sys
from experiment import *
import measure
def output_bytes(path,data):
    path=Path(path);path.parent.mkdir(parents=True,exist_ok=True)
    if path.exists():
        if path.read_bytes()!=data: raise RuntimeError('artifact conflict '+path.name)
    else:path.write_bytes(data)
def write_log(p,rows):
    output_bytes(p,(''.join(dump(x)+'\n' for x in rows)).encode('utf8'))
def write_json(p,data):
    s=json.dumps(data,indent=2,ensure_ascii=False,allow_nan=False)+'\n'
    output_bytes(p,s.encode('utf8'))
def write_table(p,rows):
    if not rows:return
    out=io.StringIO(newline='')
    writer=csv.DictWriter(out,fieldnames=list(rows[0].keys()),lineterminator='\n');writer.writeheader()
    for r in rows:
        w={k:(dump(v) if type(v) in (dict,list) else v)for k,v in r.items()}
        writer.writerow(w)
    output_bytes(p,out.getvalue().encode('utf-8-sig'))
def read_log(p):return [json.loads(r) for r in p.read_text(encoding='utf8').splitlines() if r]
class Replay:
    def __init__(self,answers):
        self.by={(r['case'],r['sig']):r for r in answers};self.used=set()
        assert len(self.by)==len(answers)
    def request(self,key,stage,wire):
        k=(key,sha(wire))
        if k not in self.by: raise ValueError('different sent input, case '+key+' '+stage)
        item=self.by[k];assert item['stage']==stage and key not in wire
        self.used.add(k)
        return item['answer']
def compare(data,answers,cache,folder=None):
    # All scoring uses fresh legal-state replay, not recorded score labels.
    pool=design.cases(8)
    engine=Replay(answers)
    counts=Counter()
    starts=[];paths=[];bad=[]
    with hle.HLE(cache)as h:
        seen=set()
        for row in data:
            key=row['case'];assert key not in seen;seen.add(key)
            c=pool[key]
            assert dump(run_case(h,engine,c))==dump(row),key
            if row['missing']:
                bad.append(dict(case=key,group=c.budget,cause=row['missing']));continue
            s,ps=measure.score(h,c,row)
            starts.append(s)
            paths.extend(ps)
            for v in ps:
                if v['free_action'] is None or v['draft_action'] is None:
                    bad.append(dict(case=key,group=c.budget,cause='missing '+v['branch']))
                if v['delegated']:
                    assert v['conditional_action']==v['rule_action'] and v['gate']=='matched'
                else:
                    assert v['conditional_action']==v['free_action']
        assert set(engine.by)==engine.used
    totals=dict(cases=len(data),replayed_responses=len(engine.used),missing=bad)
    for group in ('tight','open'):
        ss=[s for s in starts if s['group']==group]
        pp=[p for p in paths if p['group']==group]
        if ss:
            rec=measure.summary(ss,pp)
            rec['hold_or_switch']={}
            for branch in ('stay','shift'):
                matched=[p for p in pp if p['branch']==branch and p['delegated'] and not p['early']]
                rec['hold_or_switch'][branch]=measure.pairs(matched,'saved')
            rec['valid_uncommitted']=sum(p['gate']=='matched' and not p['delegated'] for p in pp)
            rec['own_target_correct']=sum(p['rule_target']==p['true_target'] for p in pp if p['delegated'] and not p['early'])
            rec['triggered_after_early']=sum(p['early'] and p['delegated'] for p in pp)
            rec['triggered_early_action']=sum(p['early'] and p['free_action']==p['conditional_action'] for p in pp)
            rec['diagnosis']={}
            for stage in ('draft','free','conditional'):
                rec['diagnosis'][stage]=dict(
                    saved=sum(x[stage+'_saved']==True for x in pp),
                    valid=sum(x[stage+'_saved'] is not None for x in pp),
                    pairs=sum(x[stage+'_pair']==True for x in ss),
                    pair_valid=sum(x[stage+'_pair'] is not None for x in ss))
            rec['first_decision']=dict(
                pref=sum(s['correct_preference'] for s in ss),cards=sum(s['correct_critical'] for s in ss),
                initial_slot=sum(s['correct_target'] for s in ss),
                registered_both=sum(s['n_committed']==2 for s in ss))
            rec['joint']=[dict(deck=b,**measure.pairs([s for s in ss if s['block']==b],'pair')) for b in sorted({s['block'] for s in ss})]
            totals[group]=rec
    if folder:
        write_json(folder/'scores.json',totals)
        write_table(folder/'starts.csv',starts);write_table(folder/'paths.csv',paths)
    return totals,starts,paths
def verify(folder,cache):
    totals,starts,paths=compare(read_log(folder/'choices.jsonl'),read_log(folder/'answers.jsonl'),cache)
    assert json.loads((folder/'scores.json').read_bytes())==totals
    assert len(paths)==len(starts)*2
    for row in csv.DictReader((folder/'proof.csv').open(encoding='utf-8-sig')):
        p=folder/row['name'];assert sha(p.read_bytes())==row['sha256'],p.name
    print('PASS',len(starts),'paired starts',len(paths),'branches',totals['replayed_responses'],'matched inputs')
if __name__=='__main__':
    folder=Path(__file__).resolve().parent
    cache=Path(sys.argv[1]) if len(sys.argv)>1 else CACHE
    verify(folder,cache)
