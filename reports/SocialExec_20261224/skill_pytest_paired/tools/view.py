"""Standalone offline view. Uses only the redacted tables, no account or private log."""
import csv
from collections import Counter
from decimal import Decimal
from html import escape
import json
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
DATA=ROOT/'data'
def load(name):
    with (DATA/(name+'.csv')).open(encoding='utf-8-sig',newline='') as f:
        return list(csv.DictReader(f))

summary=json.loads((DATA/'summary.json').read_bytes())
pairs=load('pairs')
games=load('games')
checks=load('play_checks')
tests=load('pytest')
ledger=summary['ledger']
index={(r['scenario'],r['arm']):r for r in games}
names={'hanabi':'花火','rhs':'重复捉迷藏','ct':'彩色筹码谈判'}
notes={'hanabi':'共有 11 对。D33 和 D34 各有一方因失去全部生命而得零分。新版只在 D36 测试过一次函数。',
       'rhs':'7 对得分相同。D48 和 D43 的分差分别为 +12 和 −8。10 次测试均通过，含一次主动复测。',
       'ct':'D03 原组手动报价成交，新版手动报价后对方退出。去掉这一对，其余 9 对的平均分差为 +6.11。'}
html=['''<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>工作区程序试跑 · 36 对开发整局</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f4f5f0;color:#133031;font:16px/1.68 "Segoe UI","Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums}
main{width:min(1020px,94%);margin:30px auto 80px}header{background:#103837;color:#f6f8ee;border-radius:19px;padding:clamp(22px,5vw,46px)}
small{font-size:.83rem;letter-spacing:.04em}h1,h2,h3,p{margin:0 0 12px}h1{font-size:clamp(25px,4.6vw,42px);line-height:1.3;margin-top:14px}h2{margin-top:32px;font-size:23px}
nav{display:flex;gap:12px;flex-wrap:wrap;margin:18px 0}a{color:#006960;text-underline-offset:4px}nav a{background:#fff;border:1px solid #dce5de;border-radius:40px;padding:5px 16px;text-decoration:none}
.grid{display:grid;grid-template-columns:repeat(3,1fr);gap:12px}.card,section{background:white;border-radius:16px;border:1px solid #d6e2da;padding:21px}section{margin-top:18px}section h2{margin-top:0}.card strong{display:block;font-size:29px;margin:6px 0}
.good,.up{color:#007562}.loss,.down{color:#a34526}.flat,.muted{color:#526662}.key{color:#b5edc7}b{font-weight:650}
.bar{display:flex;gap:2px;height:9px;margin:14px 0}.bar i{border-radius:2px;background:#198a75}.bar i:nth-child(2){background:#c7d3d0}.bar i:last-child{background:#cc785b}
details{border-top:1px solid #dce5de;margin-top:14px;padding-top:12px}summary{cursor:pointer;color:#006960;font-weight:600;min-height:34px}
.scroll{overflow:auto}table{white-space:nowrap;border-collapse:collapse;width:100%;font-size:14px;margin-bottom:12px}th,td{padding:9px 10px;text-align:right;border-bottom:1px solid #e4e9e7}th{font-weight:600;background:#f1f6f3}th:first-child,td:first-child{text-align:left}tr:hover td{background:#f3f8f6}
footer{font-size:14px;color:#53685e;padding:20px 4px}footer a{margin-right:14px}
@media(max-width:650px){main{margin-top:10px}.grid{grid-template-columns:1fr}.card,section{padding:16px}.card strong{display:inline-block;padding-left:16px}.card p{margin:3px 0}h2{font-size:20px}th,td{padding:7px}}
@media print{body{background:white}main{width:100%}header{background:white;color:#133031}nav{display:none}section{break-inside:avoid}.key{color:#006960}}
</style></head><body><main>
<header><small class="key">SocialExec　/　开发集整局对照　·　2026-12-24 UTC</small>
<h1>工作区试跑了 11 次，<br>没有一次触发纠错。</h1>
<p>模型会测试、复测并授权。所有候选都通过了本批检查，因此无法估计被提醒后能改对多少。花火中，根据当时线索必错的出牌全部由模型手动选择。</p>
<small>36 对开局　·　33 对有效　·　72 条路径重放一致　·　实际扣款 $0.98936006 / $5</small></header>
<nav><a href="#scores">整局得分</a><a href="#decisions">手动与程序</a><a href="#trials">逐次测试</a><a href="#cost">开销与失败</a></nav>
<h2 id="scores">新版减去原 Skill 的平均分差</h2>
<p class="muted">B 为原 Skill。V 在安装前加入 pytest 和再次授权。三项任务分别计分，以下仅使用双方均有终分的开局。</p><div class="grid">''']

def fmt(v, digits=2):
    v=float(v)
    css='up' if v>0 else 'down' if v<0 else 'flat'
    text=f'{v:+.{digits}f}' if v else '0'
    return f'<b class="{css}">{text}</b>'

def tab(headers,rows):
    return ('<div class="scroll"><table><thead><tr>'+''.join('<th>'+x+'</th>' for x in headers.split('|'))+
            '</tr></thead><tbody>'+''.join('<tr>'+''.join(f'<td>{v}</td>' for v in row)+'</tr>' for row in rows)+
            '</tbody></table></div>')

for g,label in names.items():
    s=summary['scores'][g]
    bars=''.join(f'<i style="flex:{s[x]}"></i>' for x in ('up','same','down'))
    html.append(f'''<div class="card"><b>{label}</b><strong>{fmt(s['diff'])}</strong>
    <p>{s['B']:.2f} → {s['V']:.2f}　·　{s['n']} 对</p><div class="bar">{bars}</div>
    <small>提高 {s['up']}　持平 {s['same']}　降低 {s['down']}</small></div>''')
html.append('</div><section><h2>逐局比较</h2><p>展开任务查看初始程序被新函数改动的手数，以及每边实际调用模型的次数。</p>')
for g,label in names.items():
    rows=[]
    for p in sorted((p for p in pairs if p['game']==g),key=lambda p:p['scenario']):
        rows.append([p['scenario'],int(float(p['B'])),int(float(p['V'])),fmt(p['delta'],0)]+
                    [p['B_'+k]+' → '+p['V_'+k] for k in ('install','change_move','requests')])
    html.append(f'<details{" open" if g=="hanabi" else ""}><summary>{label}　{len(rows)} 对</summary><p>{notes[g]}</p>')
    html.append(tab('开局|B 得分|V 得分|分差|安装次数|改动动作|模型回复',rows)+'</details>')
html.append('''</section><section id="decisions"><h2>花火的手动选择最值得复核</h2>
<p>新版的 16 次误出中，12 次是手动出牌。公开线索已经能排除成功的 9 次全为手动。7 次颜色和点数均已知，牌面点数恰好比对应进度高 1。</p>''')
html.append(tab('出牌来源|原 Skill 误出 / 出牌|新版误出 / 出牌',[
    ['模型手动','6 / 11','12 / 24'],['程序与初始建议相同','8 / 103','3 / 88'],
    ['新程序改变建议后出牌','无出牌','1 / 1'],['全部','14 / 114','16 / 113']]))
html.append('''<p>新版 D36 第 9 手是唯一一次由函数改为出牌。点数为 0，颜色尚未确定，五种颜色中有三种可成功。实际出牌失败。测试中的 25 次可判定出牌都是已知颜色，没有覆盖这个分支。</p>
<details><summary>核对 13 次确定会误出的手动操作</summary><p class="muted">牌位、点数和进度采用环境的原始数值。点数要等于进度。每个候选点数与相容颜色的进度都不相等时，才能在行动前确定必错。</p>''')
html.append(tab('组别|开局|第几手|牌位|候选点数|对应颜色与进度|剩余生命',[
    [escape(v[x]) for x in ('arm','scenario','turn','slot','ranks','progress','lives_before')]
    for v in checks if v['rule_result']=='impossible'])+'</details></section>')
html.append('''<section id="trials"><h2>程序是否实际用到了测试？</h2>
<p>程序安装次数从 21 降到 10，改动初始动作的次数从 58 降到 24。新版在 10 个决策点试跑了 11 份候选，只有捉迷藏 D43 主动复测，前后两次均通过。</p>''')
html.append(tab('任务|开局|手数|提交序号|合成输入|直接给出动作|通过后授权',[
    [names[r['game']],r['scenario'],r['turn'],r['trial'],r['total'],r['moves'],'是' if r['authorized']=='1' else '否']
    for r in tests]))
html.append('''<p class="muted">通过仅描述所覆盖的行为。合成输入不包含最优动作标签。两组都可以继续手动行动。</p></section>
<section id="cost"><h2>回复、令牌与费用</h2>''')
bills=[]
for who,scope in [('完整配对',set(x['scenario'] for x in pairs)),('全部路径',set(x['scenario'] for x in games))]:
    for arm in 'BV':
        active=[r for r in games if r['arm']==arm and r['scenario'] in scope]
        bills.append([who,arm]+[f'{sum(int(r[k]) for r in active):,}' for k in ('requests','tokens_in','tokens_out')]+
                     [f"{sum(Decimal(r['usd']) for r in active):.8f}"])
html.append(tab('范围|组别|模型回复|输入 token|输出 token|分摊美元',bills))
html.append('''<p>失败的三条路径为 B 组花火 D05、B 组谈判 D15 和 V 组谈判 D20。三处均耗尽回复次数，最后一次均把预测字段放在了决策顶层。三对开局不纳入得分，全部回复照常计费。</p>
<p class="muted">网关回执 502 条，并发峰值 16，未出现 429。此次只做开发对照。相同底局会重复使用，小样本分差不能证明稳定收益。</p></section>
<footer>查看原表　<a href="data/pairs.csv">配对得分</a><a href="data/pytest.csv">试跑</a><a href="data/installed.csv">安装后复核</a><a href="data/play_checks.csv">出牌证据</a><a href="data/failures.csv">失败原因</a><a href="data/billing.csv">计费</a></footer>
</main></body></html>''')
(ROOT/'index.html').write_text('\n'.join(html),encoding='utf8')
