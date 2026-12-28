"""Embed a compact read-only view. Model-written code is escaped JSON rendered as text only."""
from analyze import *
def render():
    d=make()
    cases=d['attribution']
    native=[g for g in lines(DATA/'games.jsonl') if g['kind']=='native']
    turns={}
    patches={}
    for g in native:
        turns.setdefault(g['case'],{})[g['arm']]=[
            [t['action'],t['event']['opponent_choice'],t['event']['my_payoff'],'attempts'in t,
             t.get('change',{}).get('result')] for t in g['turns']]
        patches.update({(g['case'],t['packet']['turn']):t['patch']for t in g['turns'] if changed(t)})
    cont={(r['case'],r['at']):r for r in d['continuations']}
    edit=[]
    for e in d['edits']:
        if e['kind']!='native':continue
        idx=(e['case'],e['at'])
        edit.append({**e,**cont[idx],'patch':patches[idx]})
    common=d['common_window']
    diff=[r['delta']for r in common]
    windows=[dict(k='common',n=len(diff),impact=avg(diff),**countsign(diff))]
    windows.extend([r for r in d['continuation_summary']if r['group']=='all'])
    fixed=d['fixed_summary']
    bills=json.loads((DATA/'reconciled.json').read_bytes())
    audit=json.loads((DATA/'audit.json').read_bytes())
    charge=json.loads((DATA/'meter.json').read_bytes())
    reply=lines(DATA/'receipts.jsonl')
    comment=(HERE/'fixed_comment.txt').read_text('utf8').strip()
    example=next(g for g in lines(DATA/'games.jsonl') if g['case']=='p02' and g['arm']=='C' and g['branch']=='switch')
    points=[r for r in d['fixed_points']if r['case']=='p02' and r['group']=='switch']
    assert len(points)==4 and points[2]['C_p']==0 and points[2]['q']==.9
    content=dict(totals=d['native_summary'][:3],parts=cases,turns=turns,edits=edit,windows=windows,fixed=fixed,
        points=points,example=example['turns'][27]['patch'],
        fixedIntro='16 对新生成的前史，每对共享本方行动和随机扰动。一条延续原规律，一条中途从模仿变为反向选择，或反过来。只衡量下一手的预测，不将建议动作写回固定历史。',
        fixedComment=comment,audit=f"24 局原生对局、64 条固定路径均完成。共核验 {audit['turns']:,} 个回合，{len(reply)} 次请求中有一次断连，原输入续跑成功。并发峰值 {charge['max_active']}。账户扣款约 {float(bills['usd']):.4f} 美元，上限 3 美元。")
    text=dump(content).replace('&',r'\u0026').replace('<',r'\u003c').replace('>',r'\u003e')
    result=(HERE/'viewer.html').read_text('utf8').replace('__CLIENT__',(HERE/'client.js').read_text('utf8')).replace('__RAW__',text)
    write(HERE/'index.html',result.encode('utf8'))
if __name__=='__main__':render()
