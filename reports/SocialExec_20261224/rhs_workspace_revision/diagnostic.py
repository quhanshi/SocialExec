"""Post-hoc diagnostic on frozen C histories, schedules and model moves. No closed-loop policy claims."""
from component.evidence import Evidence
from scoring import *

def evaluate(flat):
    data=[]
    for (path,),rows in groupby([r for r in flat if r['arm']=='C'],['path']):
        ev=Evidence()
        for t in rows:
            use=ev.recommend(t['version'],t['base_p'],t['program_p'])
            # All comparisons retain the exact same manual answers. No new review is simulated.
            manual=not t['automatic']
            selected='model' if manual else 'revision' if use else 'original'
            p=t['p'] if manual or use else t['base_p']
            a=t['action'] if manual or use else t['base_action']
            p0=t['p'] if manual else t['base_p']
            a0=t['action'] if manual else t['base_action']
            if t['kind']=='native' or t['age'] in AGES:
                data.append(dict(case=t['case'],group=t['group'],kind=t['kind'],role=t['role'],
                    t=t['t'],age=t['age'],version=t['version'],n=ev.n,prior_gain=ev.gain,
                    selected=selected,q=t['q'],other=t['other'],base=p0,live=t['p'],gate=p,
                    base_action=a0,live_action=t['action'],gate_action=a,
                    base_mse=sq(p0,t['q']),live_mse=t['mse'],gate_mse=sq(p,t['q']),
                    base_brier=sq(p0,t['other']),live_brier=t['brier'],gate_brier=sq(p,t['other']),
                    base_correct=int(win(a0,t['other'],t['role'])),live_correct=t['correct'],
                    gate_correct=int(win(a,t['other'],t['role']))))
            ev.observe(t['other'])
    summary=[]
    for (kind,group),rows in groupby(data,['kind','group']):
        row=dict(kind=kind,group=group,n=len(rows),model=sum(r['selected']=='model'for r in rows),
            gate_used=sum(r['selected']=='revision'for r in rows),
            changed_p=sum(abs(r['gate']-r['live'])>1e-10 for r in rows),
            changed_action=sum(r['gate_action']!=r['live_action']for r in rows))
        for method in ('base','live','gate'):
            for metric in ('mse','brier','correct'):
                k=method+'_'+metric
                row[k]=avg(r[k]for r in rows)
        summary.append(row)
    return data,summary

def attribution(flat):
    out=[]
    for group in BRANCHES:
        for arm in ARMS:
            v=[r for r in flat if r['kind']=='fixed'and r['arm']==arm and r['group']==group and r['age'] in AGES]
            for cat in ('all','base','old_edit','new_edit'):
                def category(r):
                    if r['version']=='base':return 'base'
                    return 'old_edit' if r['last_change']<=FIXED[r['case']]['s']else 'new_edit'
                u=[r for r in v if cat=='all' or category(r)==cat]
                if not u:continue
                out.append(dict(group=group,arm=arm,version_group=cat,n=len(u),
                    reviewed=sum(1-r['automatic']for r in u),base_mse=avg(r['base_mse']for r in u),
                    active_mse=avg(r['program_mse']for r in u),final_mse=avg(r['mse']for r in u),
                    revision_delta=avg(r['program_mse']-r['base_mse']for r in u),
                    review_delta=avg(r['mse']-r['program_mse']for r in u)))
    return out
