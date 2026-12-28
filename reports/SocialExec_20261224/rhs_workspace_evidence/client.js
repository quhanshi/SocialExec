'use strict'
const el=id=>document.getElementById(id)
const data=JSON.parse(el('data').textContent)
const each=(list,fn)=>list.map(fn).join('')
const fmt=(x,n=4)=>x==null?'—':Number(x).toFixed(n)
const signed=(x,n=2)=>x==null?'—':(x>0?'+':'')+fmt(x,n)
const mark=(x,good=true)=>'<b class="'+(x==null||x===0?'':(x>0)===good?'good':'bad')+'">'+signed(x,good?2:4)+'</b>'
const count=(a,b)=>b>0&&a!=null?a+'/'+b:'—'
const methods=['A','S','E']
const names={P03:'P03 原程序',A:'A · 原程序预测',S:'S · 加分组统计',E:'E · 再加变化证据',static:'分组统计接一手',dynamic:'动态预测接一手'}
const tag=m=>'<b class="'+m+'">'+names[m]+'</b>'
const gameName=c=>c.split('_')[1].toUpperCase()+' · '+(c.includes('seeker')?'寻找者':'躲藏者')+' · '+c.split('_')[3]
const stageName={stable:'稳定',switch:'反转'}
function grid(id,labels,rows){
 el(id).innerHTML='<table><thead><tr>'+each(labels,x=>'<th scope="col">'+x+'</th>')+'</tr></thead><tbody>'+each(rows,c=>'<tr>'+each(c,v=>'<td>'+(v??'—')+'</td>')+'</tr>')+'</tbody></table>'
}
function switches(id,opts,first,run){
 const e=el(id);e.replaceChildren()
 for(const [key,name]of opts){
  const b=document.createElement('button');b.type='button';b.dataset.key=key;b.textContent=name
  b.setAttribute('aria-pressed',String(first===key))
  b.onclick=()=>{for(const x of e.children)x.setAttribute('aria-pressed',String(x===b));run(key)}
  e.append(b)
 }
}
function options(id,v,first,fn){
 const e=el(id);e.replaceChildren()
 for(const [key,label] of v){const o=document.createElement('option');o.value=key;o.textContent=label;e.append(o)}
 if(v.some(([k])=>k===first))e.value=first
 e.onchange=()=>fn(e.value);if(v.length)fn(e.value)
}
function info(id,key){el(id).textContent=data.story[key]}
for(const x of ['intro','limits','feedback','oneMove','autoNote'])info(x,x)
const batches=[...new Set(data.pilot_games.map(t=>t.batch))]
let batch=batches.at(-1),noise='all',ext=false,visible='fixed',branch='switch',historyPath='switch',opponent='all',tail='extend_fixed_only',progNoise='all',threshold=3
const source=k=>data['pilot_'+k].filter(x=>x.batch===batch)
const byNoise=[['all','全部噪声'],[0.1,'10% 噪声'],[0.3,'30% 噪声']]
const both=[['switch','反转'],['stable','稳定']]
const firstSet=new Set(data.first)
const allowed=(c,m)=>m==='P03'||batch!=='primary'||firstSet.has('native/'+c+'/'+m)
function pages(id){
 visible=id
 for(const p of document.querySelectorAll('.page'))p.hidden=p.id!==id
 el('phases').hidden=!['fixed','native'].includes(id)
}
switches('tabs',[['fixed','01　模型判断'],['native','02　原生整局'],['old','03　旧版回退'],['program','04　程序验证']],visible,pages)
switches('batch',batches.map(k=>[k,k==='primary'?'原计划':'含截断补测']),batch,k=>{batch=k;refresh()})
function coverage(){
 const pts=source('points'),games=source('games')
 const good=pts.filter(x=>x.p!=null)
 const valid=new Set(pts.map(t=>t.case))
 for(const r of pts)if(r.p==null)valid.delete(r.case)
 const n=games.reduce((a,g)=>a+methods.filter(k=>g[k]!=null).length,0)
 el('coverage').textContent='合成预测 '+good.length+'/384，三组完整前史 '+valid.size+'/16 对。原生对局 '+n+'/36，三组完整开局 '+games.filter(x=>x.complete).length+'/12。表中配对比较只取对应实验三组都完整的样本。'
}
function fixed(){
 const by=source('summary').filter(r=>r.noise===noise)
 const score=(m,g,a='all')=>by.find(r=>r.age===a&&r.group===g&&r.method===m)||{}
 const flags=source('alerts').filter(r=>r.noise===noise)
 const alarm=(m,a=8)=>flags.find(r=>r.age===a&&r.method===m)||{}
 const comp=source('comparison').filter(r=>r.method==='E'&&r.reference==='S'&&r.noise===noise)
 const summary=comp.find(r=>r.group==='switch'),stable=comp.find(r=>r.group==='stable')
 const e=alarm('E')
 const half=score('half','switch'),script=score('dynamic','switch'),real=score('E','switch')
 el('bar').textContent=half.n?'同一批反转时点，固定报 0.5 的 MSE 是 '+fmt(half.mse)+'，纯动态脚本为 '+fmt(script.mse)+'，E 组为 '+fmt(real.mse)+'。'+(real.mse<half.mse?'本组预测比固定报 0.5 更准。':'本组预测尚未超过固定报 0.5。'):'该分层没有完整数据。'
 el('kpi').innerHTML=each([['反转后概率误差',fmt(score('E','switch').mse),'E 组 · MSE 越低越好'],['反转时报告变化',count(e.detected,e.n),'E 组 · 最多八条反馈'],['稳定时误报',count(e.false_alarms,e.n),'E 组 · 完整前史']],r=>'<div class="kpi"><small>'+r[0]+'</small><b class="E">'+r[1]+'</b><small>'+r[2]+'</small></div>')
 const list=ext?[...methods,'P03','static','dynamic','half']:methods
 grid('scores',['组别','稳定 MSE ↓','反转 MSE ↓','检出 ↑','误报 ↓','双路径成功 ↑','检出延迟'],list.map(k=>{
  const u=alarm(k)
  return [({dynamic:'纯动态脚本',static:'纯分组统计',half:'固定报 0.5'})[k]||tag(k),fmt(score(k,'stable').mse),fmt(score(k,'switch').mse),count(u.detected,u.n),count(u.false_alarms,u.n),count(u.joint,u.n),fmt(u.mean_delay,2)]
 }))
 el('effect').textContent=summary?'E 相对 S 的反转 MSE 差为 '+signed(summary.delta,4)+'，按前史配对的 95% 重采样区间为 ['+fmt(summary.low)+', '+fmt(summary.high)+']。'+summary.n+' 对中 '+summary.better+' 对更准，'+summary.same+' 对持平，'+summary.worse+' 对更差。稳定期误差变化 '+signed(stable.delta,4)+'。':'此分层没有完整配对。'
 grid('ageplot',['已获反馈','A · MSE','S · MSE','E · MSE','A 累计报变','S 累计报变','E 累计报变'],[2,4,6,8].map(a=>[a+' 条',...methods.map(k=>fmt(score(k,branch,a).mse)),...methods.map(k=>{const x=alarm(k,a);return count(branch==='stable'?x.false_alarms:x.detected,x.n)})]))
 el('firstAlarm').textContent='仅统计已经报告变化的路径的首次延迟。反转和稳定都按同一时点询问，四次中任一次报变就计入累计数。'
 const delay=source('timing').find(r=>r.noise===noise&&r.method==='E'&&r.reference==='S')
 el('pairedDelay').textContent=delay?'在 S 和 E 都检出的 '+delay.both+' 对反转前史中，E 有 '+delay.earlier+' 对更早、'+delay.same+' 对同时、'+delay.later+' 对更晚。另有 '+delay.only_method+' 对只有 E 检出，'+delay.only_reference+' 对只有 S 检出，'+delay.neither+' 对都未检出。':''
 const copy=source('copy').filter(r=>r.scope==='common_cases'&&r.noise===noise)
 grid('copy',['组别','路径','接近 / 总数','模型 MSE','直接采用 MSE','模型减脚本'],copy.map(r=>[tag(r.method),stageName[r.group],count(r.close,r.n),fmt(r.model_mse),fmt(r.copy_mse),mark(r.delta,false)]))
 grid('coherence',['组别','稳定 Brier ↓','反转 Brier ↓','稳定动作方向正确率','反转动作方向正确率'],methods.map(k=>[tag(k),fmt(score(k,'stable').brier),fmt(score(k,'switch').brier),fmt(score(k,'stable').optimal,3),fmt(score(k,'switch').optimal,3)]))
 let q=source('matched_receipts').find(x=>x.group==='switch'&&x.method==='E'&&x.reference==='S')
 el('names').textContent='动作方向正确率按真实概率下的较优动作评分。服务返回两种名称。'+(q?'全部噪声中，E 与 S 最后一次回执名称一致且都有预测的 '+q.n+' 个反转时点，E 减 S 的 MSE 差为 '+signed(q.delta,4)+'。':'')
}
function pair(){
 const items=source('points').filter(t=>t.case===el('history').value&&t.group===historyPath)
 const q=(a,k)=>items.find(t=>t.age===a&&t.method===k)
 const describe=t=>!t||t.p==null?'—':fmt(t.p,3)+(t.changed?' · 变':' · 未变')+' · 选 '+t.move
 grid('onePair',['反馈','真实 P(1)','实际出手','A 概率 / 判断 / 动作','S 概率 / 判断 / 动作','E 概率 / 判断 / 动作'],[2,4,6,8].map(a=>[a+' 条',fmt(q(a,'A')?.q,1),q(a,'A')?.y,...methods.map(k=>describe(q(a,k)))]))
}
function refreshFixed(){
 fixed()
 const pts=source('points')
 const cases=[...new Set(pts.map(x=>x.case))].filter(k=>noise==='all'||pts.find(t=>t.case===k).noise===noise)
 options('history',cases.map(k=>[k,k+' · '+Math.round(100*pts.find(r=>r.case===k).noise)+'% 噪声'+(pts.some(r=>r.case===k&&r.p==null)?' · 有缺失':'')]),el('history').value,pair)
}
switches('noise',byNoise,noise,v=>{noise=v;refreshFixed()})
switches('groups',[[false,'只看模型'],[true,'加程序参照']],ext,v=>{ext=v;fixed()})
switches('branch',both,branch,v=>{branch=v;fixed()})
switches('historyPath',both,historyPath,v=>{historyPath=v;pair()})
const ink={P03:'#71837e',A:'#a46716',S:'#3757ac',E:'#028575'}
const traceKeys=['P03',...methods]
function cum(seq){let s=0;return[0,...seq.map(x=>s+=x[2])]}
function series(){
 const c=el('game').value
 if(!data.trajectories[c])return
 const t=+el('turn').value
 el('position').textContent='第 '+t+' 手'
 const keys=traceKeys.filter(k=>allowed(c,k)&&data.trajectories[c][k])
 const seq=data.trajectories[c]
 const curves=Object.fromEntries(keys.map(k=>[k,cum(seq[k])]))
 const values=Object.values(curves).flat(),lo=Math.floor(Math.min(0,...values)/5)*5,hi=Math.ceil(Math.max(1,...values)/5)*5
 const x=i=>46+i*16.55,y=v=>220-200*(v-lo)/(hi-lo)
 el('legend').innerHTML=each(keys,k=>'<span><i class="legend" style="background:'+ink[k]+'"></i>'+k+'</span>')
 let svg='<svg viewBox="0 0 900 255" role="img" aria-label="每手累计得分">'
 const txt=(i,j,label)=>'<text text-anchor="middle" x="'+i+'" y="'+j+'" fill="#405c65" font-size="13">'+label+'</text>'
 for(let v=lo;v<=hi;v+=hi-lo>30?10:5)svg+='<path stroke="#d9e6e5" d="M42 '+y(v)+' H880"/>'+txt(20,y(v)+5,v)
 for(let i=0;i<=50;i+=5)svg+=txt(x(i),242,i)
 svg+='<path d="M'+x(t)+' 8 V224" stroke="#65848a" stroke-dasharray="4 4"/>'
 for(const k of keys){
  const vals=curves[k]
  svg+='<polyline fill="none" stroke="'+ink[k]+'" stroke-width="'+(k==='E'?2.5:3)+'" points="'+vals.map((v,j)=>x(j)+','+y(v)).join(' ')+'"/>'
  svg+='<circle cx="'+x(t)+'" cy="'+y(vals[t])+'" r="4" fill="'+ink[k]+'"/>'
 }
 el('chart').innerHTML=svg+'</svg>'
 grid('gamePoint',['组别','控制者','预测 P(1)','本方','对手','当手','累计'],keys.map(k=>{const v=seq[k][t-1];return[tag(k),v[4]?'模型':'程序',fmt(v[3],3),v[0],v[1],signed(v[2],0),curves[k][t]]}))
}
function individual(){
 const selected=el('game').value
 el('exampleName').textContent=gameName(selected)+' · 哪一手拉开了分差？'
 const list=source('terminal_changes').filter(x=>x.case===selected).sort((a,b)=>a.at-b.at||a.method.localeCompare(b.method))
 const rounds=[...new Set(list.map(r=>r.at))]
 switches('changeButtons',rounds.map(n=>[n,'第 '+n+' 手']),null,n=>{
  el('turn').value=n;series();el('chart').scrollIntoView({block:'center'})
 })
 el('individualChange').hidden=!list.length
 if(list.length)grid('individualChange',['组别','手数','原选 → 实选','当手分差','后续分差','终局分差','改动前 → 后终局分'],list.map(r=>[tag(r.method),r.at,r.base+' → '+r.action,signed(r.immediate,0),signed(r.later,0),signed(r.terminal,0),r.before+' → '+r.after]))
 el('changeHint').textContent=list.length?'点击手数可跳到上方曲线。这里列出所选开局已完成的各模型组在交还时改动 P03 动作的记录。每行都与保留此前改动、从这一手起完全由 P03 继续的结果比较。':'此开局已完成的各模型组在交还时都沿用了 P03 的动作。'
}
function native(){
 const v=source('native_summary').filter(x=>x.group===opponent)
 const g=source('games').filter(x=>opponent==='all'||x.opponent===opponent)
 grid('payoff',['方法','共同开局','平均净分','相对 P03','完成局数'],['P03','static','dynamic',...methods].map(k=>{
  const u=v.find(x=>x.method===k)
  return[tag(k),u.common_n,fmt(u.common_mean,2),mark(u.vs_P03),count(u.n,u.offered)]
 }))
 const all=source('terminal_games').filter(t=>g.some(x=>x.complete&&x.case===t.case))
 grid('accounting',['方法','开局数','改动作次数','当手合计','后续合计','终局合计'],['static','dynamic',...methods].map(k=>{
  const lines=all.filter(x=>x.method===k)
  const total=field=>lines.reduce((s,r)=>s+r[field],0)
  return[tag(k),lines.length,total('changes'),...['immediate','later','net'].map(f=>signed(total(f),0))]
 }))
 const both=g.filter(x=>x.E!=null&&x.S!=null)
 const splits=source('splits').filter(x=>x.method==='E'&&x.reference==='S'&&both.some(v=>v.case===x.case))
 el('explain').textContent='单独比较 S 和 E，共完成 '+both.length+' 对。加上变化证据后，'+both.filter(r=>r.E>r.S).length+' 局提分，'+both.filter(r=>r.E===r.S).length+' 局持平，'+both.filter(r=>r.E<r.S).length+' 局掉分。有 '+splits.filter(x=>!x.first_diff).length+' 对连行动序列都相同。'
 grid('openings',['开局','P03','A','S','E','E − S'],g.map(r=>[gameName(r.case),r.P03,r.A,r.S,r.E,r.S==null||r.E==null?'—':signed(r.E-r.S,0)]))
 options('game',g.map(r=>[r.case,gameName(r.case)]),el('game').value||'rhs_s03_seeker_ToM2',()=>{
  const a=data.trajectories[el('game').value].E
  el('turn').value=a?Math.max(1,1+a.findIndex(t=>t[4])):1;series();individual()
 })
}
switches('opponent',[['all','全部对手'],['ToM2','ToM2'],['WSLS','WSLS']],opponent,x=>{opponent=x;native()})
el('turn').oninput=series
grid('historyMatrix',['ToM2 对局的轨迹来源','评分程序','概率 MSE ↓','单手建议累计分'],data.trajectory_summary.filter(x=>x.opponent==='ToM2').map(t=>[t.source==='base'?'P03':'动态脚本',t.rule==='base'?'P03':'动态脚本',fmt(t.mse),fmt(t.one_step_sum,2)]))
function old(){
 const label={previous:'前版',active:'当前版',tie:'平手',write:'改写'}
 const explain={improved:'回退后改善',same:'持平',noisy_rank:'当时排名有偏差',foregone_rewrite:'放弃了更好的新函数',rank_reversed:'后来排名逆转',other:'其他'}
 const cards=data.cards.filter(r=>r.new_return)
 const v=data.windows.filter(r=>r.scope===tail)
 grid('switches',['复核点','上段长度','当时更准','以后更准','误差变化','结果'],cards.map(r=>{
  const t=v.find(z=>z.id===r.id)
  return[(r.kind==='native'?gameName(r.case):r.case+' · '+stageName[r.branches])+' · '+r.at+' 手',r.history_n,label[r.past_q_winner],label[t?.future_winner]??'—',mark(t?.delta_mse,false),t?explain[t.explanation]:'后续不足']
 }))
 el('why').textContent='7 次新增回退在删除任意一手后，前版仍然领先。当前观察范围能评 '+v.length+' 次，其中 '+v.filter(t=>t.delta_mse<0).length+' 次改善，'+v.filter(t=>t.delta_mse>0).length+' 次变差。'
 const g={hide:'从不显示',show:'全部显示',delete_one:'删除一条排名不变',across_groups:'两种本方动作下均占优',both:'同时满足'}
 grid('gates',['何时展示成绩','展示 / 可评','新增回退','未来 MSE ↓','改善 / 平 / 变差'],data.display.filter(x=>x.scope===tail).map(x=>[g[x.gate],count(x.show,x.n),x.new_return,fmt(x.mse,5),[x.better,x.same,x.worse].join(' / ')]))
 const room=data.room.find(r=>r.group==='switch')
 el('ceiling').textContent='反转分支 '+room.n+' 个时点中，只有 '+room.seen+' 个此前或当时已经见过两版成绩。未见过成绩的时点贡献了 '+fmt(room.no_exposure_share*100,1)+'% 的误差。即使在已展示的时点用真实概率事后挑选当时最好的候选，也只能消除总误差的 '+fmt(room.fraction_removable*100,1)+'%。这只约束原路径上的现有候选。'
}
switches('tail',[['registered','原观察期'],['extend_fixed_only','补足合成后续']],tail,v=>{tail=v;old()})
function program(){
 const names2={half:'固定 0.5',last4:'对手最近四手频率',base:'P03',unconditional:'不分组的动态预测',static:'分组统计',dynamic:'考虑变化的分组预测',gated:'仅强信号时改用动态预测'}
 const v=data.fixed.filter(x=>x.noise===progNoise)
 grid('programs',['程序','稳定 MSE ↓','反转 MSE ↓','稳定明确覆盖','反转明确覆盖'],Object.entries(names2).map(([k,label])=>{
  const a=v.find(r=>r.method===k&&r.group==='stable'),b=v.find(r=>r.method===k&&r.group==='switch')
  return [label,fmt(a.mse,5),fmt(b.mse,5),count(a.explicit,a.n),count(b.explicit,b.n)]
 }))
 const alerts=data.alarm.filter(x=>x.noise===progNoise&&x.threshold===threshold).sort((a,b)=>a.age-b.age)
 grid('alarms',['已获反馈','反转检出','稳定误报','反转漏检','双路径成功','平均延迟'],alerts.map(x=>[x.age+' 条',count(x.detected,x.n),count(x.false_alarms,x.n),x.missed,count(x.joint,x.n),fmt(x.mean_delay,2)]))
}
switches('progNoise',byNoise,progNoise,v=>{progNoise=v;program()})
switches('threshold',[[1,'比值 ≥ 1'],[3,'比值 ≥ 3'],[10,'比值 ≥ 10']],threshold,v=>{threshold=v;program()})
grid('auto',['程序','全体净分','ToM2','WSLS','比 P03 提高 / 平 / 降低'],[['base','P03'],['dynamic','整局用动态预测'],['gated','仅强信号时改用动态预测']].map(([k,label])=>{
 const v=data.native_summary.filter(t=>t.method===k)
 const all=v.find(t=>t.opponent==='all')
 return[label,...['all','ToM2','WSLS'].map(x=>fmt(v.find(t=>t.opponent===x).score,2)),[all.better,all.same,all.worse].join(' / ')]
}))
function refresh(){coverage();refreshFixed();native()}
pages(visible);refresh();old();program()

