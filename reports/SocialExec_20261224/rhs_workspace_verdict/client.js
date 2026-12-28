'use strict'
const el=id=>document.getElementById(id)
const d=JSON.parse(el('raw').textContent)
const f=(x,n=2)=>Number(x).toFixed(n)
const sign=x=>x>0?'+'+x:String(x)
const name=k=>k.slice(4,7).toUpperCase()+' · '+(k.includes('seeker')?'寻找者':'躲藏者')
const tr=arr=>'<tr>'+arr.map(x=>'<td>'+x+'</td>').join('')+'</tr>'
const score=x=>'<b class="'+(x>0?'plus':x<0?'minus':'')+'">'+sign(x)+'</b>'
const signed=x=>score((+Number(x).toFixed(2)))
function picker(id,items,initial,run){
 const p=el(id);p.replaceChildren()
 for(const [k,v] of items){
  const b=document.createElement('button')
  b.type='button'
  b.setAttribute('aria-pressed',String(k===initial))
  b.dataset.key=k
  b.textContent=v
  b.onclick=()=>{for(const t of p.children)t.setAttribute('aria-pressed',String(t===b));run(k)}
  p.append(b)
 }
 run(initial)
}
const percent=x=>f(x*100,1)+'%'
const by=(list,key)=>list.find(x=>x.level===key)
const ratio=(k,n)=>n?k+'/'+n+' · '+Number(f(100*k/n,1))+'%':'—'
const choose={active:'保留当前版',previous:'换回前版',reset:'恢复初始版',write:'另写函数'}
const label=(r)=>r.kind==='native'?r.group+' · '+name(r.case):r.case+' · '+({stable:'稳定',switch:'反转'})[r.group]
for(const k of ['intro','scoreNote','fixedNote','limits','info'])el(k).textContent=d[k]
const overall=by(d.totals,'all'),m=d.summary
el('kpi').innerHTML=[['R 隐藏核对成绩',f(overall.R),'12 局平均净分','b'],['D 显示核对成绩',f(overall.D),'12 局平均净分','c'],['同局面复核',m.n,'去重后的模型选择',''],['工作区版本不同',m.different_version,'对比同局面隐藏成绩','c']].map(([s,v,h,c])=>'<div><small>'+s+'</small><b class="'+c+'">'+v+'</b><small>'+h+'</small></div>').join('')
el('main').innerHTML=d.totals.map(r=>tr([r.level==='all'?'合计':r.level,r.n,f(r.R),f(r.D),signed(r.delta),[r.better,r.same,r.worse].join(' / ')])).join('')
el('native').innerHTML=d.native.map(r=>tr([r.opponent+' · '+name(r.case),sign(r.R),sign(r.D),score(r.delta),r.first_record||'—',r.first_move_difference||'—',r.first_version_difference||'—'])).join('')
el('pairNote').textContent='对 D 实际经历的 '+m.n+' 个不同复核点，再用完全相同的输入隐藏新旧成绩。两份请求共用本手可见信息、本局自写函数和公开历史。下方比较模型选中上一段 Brier 更低版本的比例，排除成绩平局。另写新函数单独记账。'
el('rank').innerHTML=[['hidden','隐藏成绩','b'],['shown','显示成绩','c']].map(([k,t,c])=>'<div class="chip"><small>'+t+' · 选中上段较优版本</small><b class="'+c+'">'+ratio(m[k+'_past_best'],m.strict)+'</b><small>保留 '+m[k+'_active']+' · 回退 '+m[k+'_previous']+' · 重置 '+m[k+'_reset']+' · 另写 '+m[k+'_write']+'</small></div>').join('')
el('rankNote').textContent='前版上段占优时，回退从 4/18 增至 11/18。当前版占优时，两边都保留了全部 22 次。过去分数更好不保证接下来仍然更好。'
const eventSel=el('event')
for(const [j,x] of d.items.entries()){
 const o=document.createElement('option')
 o.value=j;o.textContent=label(x)+' · 第 '+x.at+' 手'+(x.different_version?' · 不同版本':' · 同一版本')
 eventSel.append(o)
}
function show(j){
 const r=d.items[j];eventSel.selectedIndex=j
 el('prev').disabled=j===0;el('next').disabled=j===d.items.length-1
 el('state').innerHTML=['刚结束 '+r.n+' 手','模型回执名'+(r.same_model?'相同':'不同'),r.different_action?'当手动作不同':'当手动作相同',r.different_version?'后续版本不同':'后续版本相同'].map(x=>'<span class="badge">'+x+'</span>').join('')
 el('versions').innerHTML=[['active','当前版'],['previous','前版']].map(([k,title])=>tr([title,r[k+'_hits']+' / '+r[k+'_directed'],f(r[k+'_brier'],4),r.past_winner==='tie'?'持平':r.past_winner===k?'<b class="plus">本段较优</b>':'—'])).join('')
 el('preds').innerHTML=r.rounds.map(x=>tr([x[0],x[1],percent(x[2]),percent(x[3])])).join('')
 el('results').innerHTML=[['hidden','隐藏成绩','b'],['shown','显示成绩','c']].map(([key,t,c])=>'<div class="panel"><small>'+t+'</small><b class="'+c+'">'+choose[r[key]]+'</b><p class="hint">本手选 '+r[key+'_action']+'，估计对手选 1 的概率为 '+percent(r[key+'_p1'])+'。</p></div>').join('')
 let detail=r.different_version?'两份回答选了不同程序。':'两份回答实际使用了相同程序。'
 if(!r.future)detail+='后续没有可观察回合。'
 else{
  detail+='在相同的后续 '+r.h+' 手公开历史上，隐藏和显示成绩时所选程序的 Brier 分别为 '+f(r.bh,4)+' 和 '+f(r.bs,4)+'。'
  if(r.kind==='native')detail+='各自继续打、允许对手响应时，显示成绩的版本相对隐藏成绩净分差为 '+sign(r.gain)+'。'
 }
 el('meaning').textContent=detail
 const codes=el('code');codes.replaceChildren()
 for(const [title,key]of [['当前版','active'],['前版','previous']]){
  const h=document.createElement('b');h.textContent=title;codes.append(h)
  const v=document.createElement(r[key+'_src']?'pre':'p')
  v.textContent=r[key+'_src']||'初始程序 P03，本次没有向模型提供其源代码。'
  codes.append(v)
 }
}
eventSel.onchange=()=>show(eventSel.selectedIndex)
el('prev').onclick=()=>show(Math.max(0,eventSel.selectedIndex-1))
el('next').onclick=()=>show(Math.min(d.items.length-1,eventSel.selectedIndex+1))
show(Math.max(0,d.items.findIndex(x=>x.different_version&&x.kind==='native'&&x.gain!==0)))
picker('horizons',[[2,'最多 2 手'],[4,'最多 4 手'],[8,'最多 8 手']],8,k=>{
 const v=d.forks.find(x=>x.limit===k)
 const total=v.n,parts=[['#05776c',v.better],['#dce4e4',v.same],['#b35534',v.worse]]
 el('fork').innerHTML='<div class="callout"><b>平均净分差 '+signed(v.gain)+'</b>　'+total+' 个窗口中，'+v.better+' 次提高、'+v.same+' 次持平、'+v.worse+' 次降低。</div><div class="timeline">'+parts.map(([c,n])=>n?'<span style="flex:'+n+';background:'+c+'"></span>':'').join('')+'</div><p>其中 '+v.different_version+' 次选择了不同的后续版本，'+v.different_trajectories+' 次实际走出了不同的自动行动序列。</p>'
})
picker('scope',[['registered','原观察期'],['extend_fixed_only','补足合成路径']], 'extend_fixed_only',scope=>{
  const sub=key=>d.extra.find(v=>v.scope===scope&&v.subset===key)
  const a=sub('extra_back'),b=sub('extra_back_native'),c=sub('extra_back_fixed')
  el('subset').textContent='可评 '+a.n+' 次，平均概率 MSE 从 '+f(a.hidden_mse,5)+' 到 '+f(a.shown_mse,5)+'。原生对局 '+b.better+' 次改善、'+b.worse+' 次变差，合成路径 '+c.better+' 次改善、'+c.worse+' 次变差。'
  el('outcomes').replaceChildren()
  for(const [j,x] of d.items.entries()){
    if(x.shown!=='previous'||x.hidden==='previous')continue
    const r=x.outcomes[scope],p=document.createElement('tr')
    const button=document.createElement('button')
    button.textContent=label(x)+' · '+x.at+' 手'
    button.onclick=()=>{show(j);eventSel.focus({preventScroll:true});el('record').scrollIntoView({block:'start'})}
    p.insertCell().append(button)
    p.insertCell().textContent=choose[x.hidden]
    p.insertCell().textContent=r?r.n:0
    p.insertCell().textContent=r?f(r.hidden_mse,4):'—'
    p.insertCell().textContent=r?f(r.shown_mse,4):'—'
    const result=p.insertCell()
    result.textContent=!r?'无后续':r.delta<0?'改善':r.delta>0?'变差':'持平'
    result.className=!r?'':r.delta<0?'plus':'minus'
    el('outcomes').append(p)
  }
})
let noise='all',metric='mse'
function fixed(){
 const rows=d.fixed.filter(r=>String(r.noise)===noise)
 const item=(g,k)=>rows.find(r=>r.group===g&&r.age===k)
 const value=(r,a)=>r[a+'_'+metric]
 const max=Math.max(...rows.map(r=>Math.max(value(r,'R'),value(r,'D'))),.1)
 function bars(r){
  return [['R','#385eac'],['D','#046c69']].map(([a,c])=>'<div class="bar">'+a+'<b>'+f(value(r,a),4)+'</b><span style="background:'+c+';width:'+70*value(r,a)/max+'%"></span></div>').join('')
 }
 el('prediction').innerHTML=[['stable','保持原规律'],['switch','规律反转']].map(([g,t])=>{
  const u=item(g,'all')
  return '<div class="panel"><h3>'+t+'</h3>'+bars(u)+'<small>'+u.cases+' 条路径，D 在 '+u.shown_points+'/'+u.n+' 个评分点前或当时看过成绩。</small></div>'
 }).join('')
 el('ages').innerHTML=[2,4,6,8].map(k=>tr([k,...['stable','switch'].flatMap(g=>['R','D'].map(a=>f(value(item(g,k),a),4)))])).join('')
 el('fixedLabel').textContent=metric==='mse'?'概率 MSE 将预测与真实概率比较，衡量判断是否接近对手规律。':'Brier 将预测与揭晓的 0 或 1 比较，还会受到当手随机性的影响。'
}
picker('noise',[['all','合并'],['0.1','10% 噪声'],['0.3','30% 噪声']],'all',k=>{noise=k;fixed()})
picker('metric',[['mse','概率 MSE'],['brier','实际 Brier']],'mse',k=>{metric=k;fixed()})
