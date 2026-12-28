"""Generate a portable, no-network viewer with escaped in-game function text."""
from analyze import *

def render():
    d=make()
    games,bills,pairs,qs,ref=unpack()
    text=json.loads((HERE/'copy.json').read_bytes())
    totals=d['native_summary'][:3]
    native=d['native_pairs']
    summary=next(z for z in d['matched_summary']if z['group']=='all')
    lookup={r['id']:r for r in d['matched_choices']}
    srcs={}
    for g in games:
        for t,ctx in contexts(g):
            if t['packet']['show']:
                srcs[path(g),t['packet']['turn']]=ctx[3:5]
    windows={(r['scope'],r['path'],r['at']):r for r in d['window_sensitivity'] if r['limit']==8}
    items=[]
    for a in pairs:
        i=lookup[a['id']]
        active,prev=srcs[a['path'],a['at']]
        rec=dict(**i,group=a['group'],rounds=a['prior']['rounds'],active_src=active,previous_src=prev,h=len(a['trace']))
        if a['trace']:
            for mode,col in [('shown','bs'),('hidden','bh')]:
                rec[col]=avg(mse(t['values'][mode][1],t['y'])for t in a['trace'])
            if a['kind']=='native':
                score=lambda method:sum(t['event']['my_payoff']for t in a['branches'][method])
                rec['gain']=score('shown')-score('hidden')
        rec['outcomes']={}
        for scope in ('registered','extend_fixed_only'):
            row=windows.get((scope,a['path'],a['at']))
            if row:
                rec['outcomes'][scope]={k:row[k] for k in ('n','hidden_mse','shown_mse','delta')}
        items.append(rec)
    items.sort(key=lambda z:(z['kind']!='native',z['case'],z['group'],z['at']))
    forks=[r for r in d['continuation_summary'] if r['group']=='native'and r['scope']=='available']
    assert len(forks)==3
    content=dict(**text,totals=totals,native=native,summary=summary,items=items,
                 forks=forks,fixed=d['fixed_summary'],
                 extra=[r for r in d['selection_summary'] if r['limit']==8 and r['subset'] in ('extra_back','extra_back_fixed','extra_back_native','other_change')])
    body=dump(content).replace('&',r'\u0026').replace('<',r'\u003c').replace('>',r'\u003e')
    doc=(HERE/'viewer.html').read_text('utf8').replace('__CLIENT__',(HERE/'client.js').read_text('utf8')).replace('__RAW__',body)
    write(HERE/'index.html',doc.encode('utf8'))
    print(dump(dict(records=len(items),unique=summary['n'],bytes=len(doc.encode()))))
if __name__=='__main__':render()
