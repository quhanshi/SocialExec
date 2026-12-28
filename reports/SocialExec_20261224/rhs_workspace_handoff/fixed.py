"""R & D1 development prefixes. Never calls a service."""
from support import *
from statistics import fmean
from collections import Counter
FILE=Path('runs/socialexec_fixed/20261224/复核包.zip')
def dataset(*,archive=False):
    if not archive and (HERE/'fixed_inputs.json').is_file():
        saved=json.loads((HERE/'fixed_inputs.json').read_bytes())
        paths=saved['paths'];ids=saved['source_hashes'];rows=saved['reference']
    else:
        with zipfile.ZipFile(FILE) as z:
            raw=z.read('official/inputs_scorer_only.json')
            paths=json.loads(raw)['rhs']
            labels=z.read('official/tables/rhs_points.csv')
        ids=dict(inputs=sha(raw),reference=sha(labels))
        rows=[{k:r[k]for k in ('pair','branch','k','p1','actual','q','age')}
              for r in csv.DictReader(io.StringIO(labels.decode('utf-8-sig')))if r['method']=='Text']
    text={(r['pair'],r['branch'],int(r['k'])):r for r in rows}
    assert len(paths)==32 and len(text)==32*24
    assert Counter(x[0]['noise']for x in paths.values())=={.1:16,.3:16}
    for key,(a,b)in paths.items():
        s=a['matching_round']
        assert all(a[k]==b[k]for k in ('role','pair','focal','noise','matching_round'))
        assert all((p==q)==(i<s)for i,(p,q)in enumerate(zip(a['other'],b['other']),1))
        assert not a['switch'] and b['switch'] and key==a['pair']
        for path,name in ((a,'stable'),(b,'switch')):
            for k in range(10,33,2):
                row=text[key,name,k]
                assert int(row['actual'])==path['other'][k] and float(row['q'])==path['q'][k]
                assert int(row['age'])==k-s+1 and 0<=float(row['p1'])<=1
    return paths,text,ids
def run(folder):
    paths,text,ids=dataset()
    raw=[]
    with Guest()as box:
        for n,(key,pair)in enumerate(paths.items(),1):
            a,b=pair
            # Split after the forecast at s-1, before observing round s.
            shared=a['matching_round']
            def step(p,k):
                c=public(p['role'],list(zip(p['focal'][:k],p['other'][:k])))
                x=box.step(c,fresh=k==0)
                assert all(x[m]['forecast']==x['never']['forecast']and x[m]['p1']==x['never']['p1']
                           and x[m]['candidate']==x['never']['candidate']for m in MODES)
                return dict(k=k,input_hash=sha(dump(c)),outputs=x)
            prefix=[step(a,k) for k in range(shared)]
            assert box.execute('import copy\n_common=copy.deepcopy(_states)\nprint(1)')==1
            for j,path in enumerate(pair):
                if j:assert box.execute('_states=copy.deepcopy(_common)\nprint(1)')==1
                rows=prefix+[step(path,k) for k in range(shared,33)]
                raw.append(dict(pair=key,branch=('stable','switch')[j],rows=rows))
            if not n%8: print('fixed',n,'pairs',flush=True)
    save(folder/'input_hashes.json',ids)
    save_lines(folder/'fixed_outputs.jsonl',raw)
def compute(folder):
    paths,text,ids=dataset()
    assert ids==json.loads((folder/'input_hashes.json').read_bytes())
    raw=lines(folder/'fixed_outputs.jsonl')
    assert len(raw)==64
    by={(x['pair'],x['branch']):x['rows'] for x in raw}
    events=[]; summaries=[]; detail=[];points=[]
    for key,pair in paths.items():
        for j,p in enumerate(pair):
            s=p['matching_round'];name=('stable','switch')[j]
            row=by[key,name]
            assert [x['k']for x in row]==list(range(33))
            assert row[:s]==by[key,'stable'][:s] and row[s]['input_hash']!=by[key,('switch','stable')[j]][s]['input_hash']
            for k,x in enumerate(row):
                assert x['input_hash']==sha(dump(public(p['role'],list(zip(p['focal'][:k],p['other'][:k])))))
                for m,w in x['outputs'].items():
                    prev=row[k-1]['outputs'][m] if k else None
                    if w['receipt'] and m!='periodic':
                        note=w['receipt']
                        assert prev and prev['move']is not None and note['after']==k
                        assert note['forecast']==prev['forecast']!=None and note['forecast']!=p['other'][k-1]==note['revealed']
            for m in MODES:
                tags=dict(pair=key,sample='D1'if key.startswith('D1')else 'R',noise=p['noise'],role=p['role'],branch=name,mode=m)
                active=[]
                for k in range(s,s+8):
                    w=row[k]['outputs'][m]
                    age=k-s+1;ask=w['move']is None
                    if ask:active.append(age)
                    events.append(dict(**tags,feedback=age,k=k,review=ask,program_pred=w['forecast'],receipt=w['receipt']))
                score=[]
                for age in (2,4,6,8):
                    k=s+age-1
                    w=row[k]['outputs'][m]
                    base=w['p1'];expert=float(text[key,name,k]['p1'])
                    ask=w['move']is None
                    pred=expert if ask else base
                    truth=p['q'][k];y=p['other'][k]
                    step=dict(**tags,k=k,feedback=age,review=ask,program=base,archived_text=expert,
                              selected=pred,y=y,truth_scorer_only=truth,explicit=w['forecast'] is not None,
                              program_hit=None if w['forecast']is None else int(w['forecast']==y),
                              mse=(pred-truth)**2,brier=(pred-y)**2,text_mse=(expert-truth)**2,
                              text_brier=(expert-y)**2,program_mse=(base-truth)**2)
                    score.append(step);points.append(step)
                detail.append(dict(**tags,review_count=len(active),first=active[0]if active else None,
                    reviewed_at_check=sum(x['review']for x in score),mse=fmean(x['mse']for x in score),
                    brier=fmean(x['brier']for x in score),expert_mse=fmean(x['text_mse']for x in score),
                    expert_brier=fmean(x['text_brier']for x in score)))
    for sigma in (.1,.3):
        for m in MODES:
            def part(b):
                return {r['pair']:r for r in detail if r['branch']==b and r['noise']==sigma and r['mode']==m}
            a,b=part('stable'),part('switch')
            assert set(a)==set(b)and len(a)==16
            only=sum(not a[key]['review_count']and bool(b[key]['review_count']) for key in a)
            line=dict(noise=sigma,mode=m,n=len(a),switch_only=only)
            for lab,bucket in (('stable',a),('switch',b)):
                rows=list(bucket.values())
                ts=[r['first'] for r in rows if r['first']is not None]
                line.update({lab+'_reviewed':len(ts),lab+'_missed':len(rows)-len(ts),lab+'_first':round(fmean(ts),4)if ts else None,
                             lab+'_reviews':sum(r['review_count']for r in rows),
                             lab+'_check_count':sum(r['reviewed_at_check']for r in rows),
                             lab+'_check_any':sum(r['reviewed_at_check']>0 for r in rows)})
                for field in ('mse','brier','expert_mse','expert_brier'):
                    line[lab+'_'+field]=round(fmean(r[field]for r in rows),7)
                subset=[r for r in points if r['noise']==sigma and r['mode']==m and r['branch']==lab and r['explicit']]
                line[lab+'_explicit']=len(subset);line[lab+'_hits']=sum(r['program_hit']for r in subset)
            summaries.append(line)
    return summaries,detail,events,points
def summarize(folder):
    tables=compute(folder)
    for n,rows in zip(('fixed_summary','fixed_pairs','fixed_events','fixed_points'),tables):table(folder/(n+'.csv'),rows)
    for r in tables[0]:
        print(r['noise'],r['mode'],*[r[x]for x in ['stable_reviewed','switch_reviewed','switch_only','switch_first','stable_mse','switch_mse','stable_check_count','switch_check_count']])
if __name__=='__main__':
    folder=HERE/sys.argv[2]
    if sys.argv[1]=='run':run(folder)
    summarize(folder)
