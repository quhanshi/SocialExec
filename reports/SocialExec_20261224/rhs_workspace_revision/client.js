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
function plot(a,b,xvalues,kind){
 const isScore=kind==='score'
 const w=isScore?820:380,h=isScore?180:187
 const L=43,R=18,T=18,B=30
 const max=Math.max(...a,...b),min=Math.min(...a,...b)
 const top=isScore?Math.max(4,Math.ceil(max/4)*4):Math.max(.1,Math.ceil(max*10)/10)
 const bot=isScore?Math.min(-4,Math.floor(min/4)*4):0
 const X=i=>L+(w-L-R)*i/(a.length-1),Y=v=>T+(h-B-T)*(top-v)/(top-bot)
 const lab=(x,y,s,align='middle')=>'<text fill="#49636b" x="'+x+'" y="'+y+'" text-anchor="'+align+'" font-size="'+(isScore?14:12)+'">'+s+'</text>'
 let out='<svg role="img" aria-label="'+(isScore?'两组逐轮累计净分':'两组的预测误差，越低越好')+'" viewBox="0 0 '+w+' '+h+'">'
 for(let j=0;j<=4;j++){
  const q=bot+j/4*(top-bot),y=Y(q)
  out+='<path d="M '+L+' '+y+' H '+(w-R)+'" stroke="#dce6e5" />'+lab(L-7,y+4,isScore?q:f(q), 'end')
 }
 for(const [c,z] of [['#385eac',a],['#046c69',b]]){
  out+='<polyline points="'+z.map((m,i)=>X(i)+','+Y(m)).join(' ')+'" stroke="'+c+'" stroke-width="3" fill="none" stroke-linecap="round" stroke-linejoin="round" '+(z===b?'stroke-dasharray="6 4"':'')+' />'
  if(!isScore)z.forEach((m,i)=>{out+='<circle fill="'+c+'" r="4" cx="'+X(i)+'" cy="'+Y(m)+'"><title>'+((z===b)?'C':'B')+' '+f(m,4)+'</title></circle>'})
 }
 for(const x of xvalues)out+=lab(X(isScore?x:x/2-1),h-8,x)
 return out+'</svg>'
}
el('totals').innerHTML=d.totals.map(r=>tr([r.group==='all'?'合计':r.group,r.n,f(r.P03),f(r.B),f(r.C),signed(r.C_minus_B),[r.better,r.equal,r.worse].join(' / ')])).join('')
el('parts').innerHTML=d.parts.filter(x=>x.opponent==='ToM2').map(x=>tr([name(x.case),score(x.manual_delta),score(x.edit_delta),score(x.C_minus_B)])).join('')+tr(['合计',score(44),score(-10),score(34)])
const sel=el('case')
for(const x of d.parts){
 const o=document.createElement('option');o.value=x.case;o.textContent=x.opponent+'　'+name(x.case);sel.append(o)
}
function showCase(k){
 const row=d.parts.find(x=>x.case===k),t=d.turns[k],v=d.edits.filter(x=>x.case===k)
 el('caseScore').textContent='整局净分　P03 '+sign(row.P03)+'　B '+sign(row.B)+'　C '+sign(row.C)
 const cum=z=>z.reduce((a,b)=>{a.push(a[a.length-1]+b[2]);return a},[0])
 el('series').innerHTML=plot(cum(t.B),cum(t.C),[0,10,20,30,40,50],'score')
 el('first').textContent=row.first_source==='none'?'两组 50 手动作完全相同。':'第 '+row.first_t+' 手首次分歧，'+({both_review:'当时双方都由模型接管。',both_auto:'当时双方都由程序自动行动。',mixed:'两边的交还时机不同。'}[row.first_source])
 const cell=r=>[r[0]+(r[3]?' · 模型':' · 自动'),r[1],sign(r[2])]
 el('turns').innerHTML=t.B.map((x,i)=>tr([i+1,...cell(x),...cell(t.C[i]),({install:'写入',reset:'撤销'})[t.C[i][4]]||'—'])).join('')
 el('edits').replaceChildren()
 if(!v.length){el('editDetail').textContent='这一局 C 组没有改动程序。';return}
 picker('edits',v.map(r=>[r.at,'第 '+r.at+' 手'+(r.operation==='reset'?' · 撤销':'')]),v[0].at,at=>{
  const x=v.find(r=>r.at===at)
  el('editDetail').innerHTML='<div class="grid"><div class="panel"><small>同一条实测历史，相比初始 P03</small><strong>改动 '+x.vs_base_auto+' 次自动出手</strong><p>改对 '+x.vs_base_help+' 次，改错 '+x.vs_base_hurt+' 次。</p></div><div class="panel"><small>各自接着打 '+x.n+' 手，相比上个版本</small><strong>净分差 '+sign(x.delta)+'</strong><p>旧版 '+sign(x.old)+' 分，新版 '+sign(x.new)+' 分。</p></div></div>'
  if(x.operation==='reset'){el('editDetail').insertAdjacentHTML('beforeend','<p>该手撤销了之前的修订，下一手开始使用 P03。</p>')}
  else{
   const detail=document.createElement('details')
   const s=document.createElement('summary');s.textContent='查看模型当场写的函数（只读文本）'
   const p=document.createElement('p');p.className='note';p.textContent='h 的每行依次为本方动作、对手动作和本方得分。p 是初始程序给出的概率。函数预测对手下一手选 1 的概率。'
   const pre=document.createElement('pre');pre.textContent=x.patch;detail.append(s,p,pre);el('editDetail').append(detail)
  }
 })
}
sel.onchange=()=>showCase(sel.value)
sel.value='rhs_s03_hider_ToM2';sel.onchange()
picker('window',[['common','首次再交还前'],['2','2 手'],['4','4 手'],['6','6 手'],['8','8 手'],['available','最多 8 手']],'common',k=>{
 const u=d.windows.find(x=>String(x.k)===k)
 el('effect').innerHTML='共 <strong>'+u.n+'</strong> 个可比较窗口。新版得分提高 <strong>'+u.better+'</strong> 次，持平 '+u.equal+' 次，降低 '+u.worse+' 次。平均每个窗口 '+signed(u.impact)+' 分。'
})
let noise='all',measure='mse'
function fixed(){
 el('fixed').replaceChildren()
 for(const key of ['stable','switch']){
  const t=d.fixed.filter(x=>x.group===key&&String(x.noise)===noise)
  const u=t.find(x=>x.age==='all'),z=t.filter(x=>x.age!=='all')
  const values=a=>z.map(x=>x[a+'_'+measure])
  const b=u['B_'+measure],c=u['C_'+measure]
  const box=document.createElement('div');box.className='chart panel'
  box.innerHTML='<h3>'+(key==='stable'?'规律保持':'规律反转')+' · '+u.cases+' 条前史</h3><div><strong class="b">B '+f(b,4)+'</strong>　<strong class="c">C '+f(c,4)+'</strong></div>'+plot(values('B'),values('C'),[2,4,6,8],'error')+'<div class="summary">'+(c<b?'C 误差降低 ':c>b?'C 误差增加 ':'差值 ')+f(Math.abs(c-b),4)+'。'+(measure==='mse'?'按前史看，'+u.better+' 条改善、'+u.equal+' 条不变、'+u.worse+' 条变差。':'')+'</div>'
  el('fixed').append(box)
 }
 el('metricInfo').textContent=(measure==='mse'?'MSE 衡量预测概率与对手真实概率之间的平方误差。':'Brier 衡量预测概率与实际揭晓的 0 或 1 之间的平方误差。')+'数值越低越好。上方为四时点均值，图中实线为 B，虚线为 C。各图纵轴按数据范围显示。'
}
picker('levels',[['all','两档合并'],['0.1','10% 噪声'],['0.3','30% 噪声']],'all',k=>{noise=k;fixed()})
picker('measure',[['mse','真实概率 MSE'],['brier','实际结果 Brier']],'mse',k=>{measure=k;fixed()})
for(const k of ['fixedIntro','fixedComment','audit'])el(k).textContent=d[k]
el('example').textContent=d.example
el('failure').innerHTML=d.points.map(z=>tr([z.t,...[z.q,z.base_p,z.B_p,z.C_program_p,z.C_p].map(x=>f(x*100,1)+'%'),z.C_automatic?'自动':'模型'])).join('')
