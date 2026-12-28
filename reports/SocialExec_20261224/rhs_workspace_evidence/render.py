"""No external resources, network or executable model output in the report."""
from common_io import *
import re

def native_view(jobs):
    out={}
    for g in load(DATA/'native.json'):
        if g['mode']!='base':continue
        seq=[]
        for t in g['turns']:
            z=t['packet'];e=t['event']
            seq.append([e['my_choice'],e['opponent_choice'],e['my_payoff'],z['base'][1]if z['base_explicit']else None,0])
        out[g['case']]={'P03':seq}
    for g in jobs.values():
        if 'turns'not in g:continue
        seq=[]
        for t in g['turns']:
            z=t['packet'];e=t['event']
            seq.append([e['my_choice'],e['opponent_choice'],e['my_payoff'],t['answer']['p1']if 'answer'in t else z['p'],int('answer'in t)])
        out[g['case']][g['arm']]=seq
    return out

def val(z):
    if z=='':return None
    if re.fullmatch(r'-?\d+',z):return int(z)
    if re.fullmatch(r'-?\d+\.\d+(?:e[+-]?\d+)?|-?\d+e[+-]?\d+',z):return float(z)
    return z

def read(key):
    return [{k:val(v) for k,v in r.items()}for r in read_table(TABLES/(key+'.csv'))]

def feed(jobs,snapshot,billing,story,pilot):
    payload=dict(billing=billing,story=story,first=snapshot['jobs'],trajectories=native_view(jobs))
    for k in ('native_summary','trajectory_summary','room','cards','windows','display','alarm','fixed'):
        v=read(k)
        if k in ('fixed','alarm'):v=[r for r in v if r['wave']=='fresh' and (k=='alarm'and r['method']=='dynamic'or k=='fixed'and r['age']=='all')]
        if k in ('display','windows'):v=[r for r in v if r['h']==8 and (k=='windows'and r['new_return']or k=='display'and r['subset']=='all')]
        payload[k]=v
    for k,v in pilot.items():
        if k=='points':v=[{x:y for x,y in r.items()if x in ('case','role','noise','group','age','p','changed','turn','method','batch','q','y','move')}for r in v if r['method']in ('A','S','E')]
        if k=='terminal_changes':v=[{a:b for a,b in r.items()if a!='prefix_hash'}for r in v if r['method']in ('A','S','E')]
        if k=='summary':v=[r for r in v if r['scope']=='common_cases'and r['method']in ('A','S','E','P03','dynamic','static','half')]
        if k=='alerts':v=[r for r in v if r['wave']=='common_cases']
        if k=='comparison':v=[r for r in v if r['scope']=='common_cases']
        if k=='matched_receipts':v=[r for r in v if r['scope']=='same_name']
        if k=='native_summary':v=[r for r in v if r['group']in ('all','ToM2','WSLS')]
        payload['pilot_'+k]=v
    return payload

def save_view(doc,p):
    text=dump(doc).replace('<',r'\u003c').replace('>',r'\u003e').replace('&',r'\u0026')
    page=(HERE/'viewer.html').read_text('utf8').replace('__DATA__',text).replace('__JS__',(HERE/'client.js').read_text('utf8'))
    write(p,page)
    print(dump(dict(bytes=len(page.encode('utf8')),path=p.name)))

def render():
    keys=('points','summary','alerts','comparison','matched_receipts','native_summary','games','splits','copy','timing','terminal_games','terminal_changes')
    d=feed(load(DATA/'pilot_jobs.json'),load(DATA/'first_pass.json'),load(DATA/'pilot_billing.json'),
           load(HERE/'story.json'),{k:read('pilot_'+k)for k in keys})
    save_view(d,HERE/'index.html')

if __name__=='__main__':render()
