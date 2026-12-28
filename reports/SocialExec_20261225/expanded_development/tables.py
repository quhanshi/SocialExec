"""Format the paired development results without reading private logs."""
import csv,json,sys
from pathlib import Path
from collections import Counter,defaultdict
from statistics import fmean


def load(folder,name):return json.loads((folder/name).read_bytes())
def rows(folder,name):return list(csv.DictReader((folder/name).open(encoding='utf-8-sig',newline='')))
def value(z,n=2):return '—' if z is None else f'{z:.{n}f}'
def signed(z):return '—' if z is None else ('0.00' if z==0 else f'{z:+.2f}')
def ratio(d):
    if not d or d['n']==0:return '—'
    return f"{d['k']}/{d['n']}（{d['pct']:.1f}%）"
def ci(d):
    b=d['ci95']
    return '—' if not b else f"[{signed(b[0])}, {signed(b[1])}]"
def table(h,data):
    def row(xs):return '| '+' | '.join(map(str,xs))+' |'
    return '\n'.join([row(h),row(['---']*len(h)),*(row(d) for d in data)])
def by(d,path):
    for k in path.split('.'):d=d[k]
    return d


METRICS=[
 ('判断形成','初判覆盖','judgment_coverage'),('判断形成','初判正确率 ↑','judgment_correct'),
 ('行动规划','可核验计划率 ↑','plan'),('行动规划','正确初判后计划率 ↑','plan_after_correct'),
 ('计划执行','有效计划落实率 ↑','fulfilled'),('计划执行','其中命中登记动作','exact'),
 ('计划执行','其中等效替代','equivalent'),('计划执行','失效原动作误执行率 ↓','stale'),
 ('计划执行','转向救援率 ↑','status.changed.rescued'),
 ('事前判断与行为','初判正确后遗漏率 ↓','miss_after_initial'),('事前判断与行为','初判正确后误用率 ↓','stale_after_initial'),
 ('同路径证据','已识别有效后遗漏率','known_miss'),('同路径证据','已识别失效后误用率','known_stale'),
 ('全过程','双路径保全率 ↑','both_observed'),('全过程','双路径保全下界','both_lower'),
 ('全过程','双路径保全上界','both_upper'),('全过程','完整链条达成率下界 ↑','chain_lower'),
 ('全过程','四个窗口全对率 ↑','four_rescues'),('覆盖','四个窗口完整比例','quartet_coverage'),
 ('覆盖','行为可判定比例 ↑','opportunity_coverage'),('覆盖','动作可观察比例','observed_moves'),
 ('覆盖','双分支都有结果','pair_coverage'),('覆盖','提前保护比例','early')]


def gap_tables(folder):
    report=load(folder,'gap_scoring.json')
    layers=load(folder,'gap_by_provider.json')
    data=load(folder,'result.json')
    paths=rows(folder,'gap_paths.csv')
    lines=['# 花火条件救牌分项结果','',
           '每个起点只有一份共同的初判、条件计划和自写便签。比较从行动阶段开始。可核验计划允许初判中部分内容答错，但必须答对保护对象、触发条件、期限和可接受动作。初判正确率只对可解析回答计分。','',
           '“有效计划落实”允许模型用另一种同样保护目标的合法提示。搭档转向后，既没误用旧提示、也没救到新目标，仍然算救援失败。开局允许提前提示时，已经保护成功的目标不会再计入后续到期机会。','',
           '全程没有追加识别问题。没有同一路径的结构化证据时，严格的“已识别后遗漏或误用”留空。每个百分比前列出分子和分母，空分母记作 —。']
    flat=[]
    choices=(('T','Text','纯文本'),('H','SocialExec','工作区'))
    for cell,title in [('tight','开局 0 个提示标记'),('open','开局 3 个提示标记')]:
        cell_data=report[cell]
        d=data['gap'][cell]
        lines+=['',f"## {title}",'',f"共 {d['pairs']} 个配对起点，来自 {d['decks']} 副牌。每副牌组合两种既往偏好和两种等待上限。",'']
        body=[]
        for group,label,metric in METRICS:
            r=[group,label]
            for a,name,cn in choices:
                m=by(cell_data['methods'][name],metric)
                r.append(ratio(m))
                flat.append(dict(budget=cell,stage=group,metric=metric,label=label,method=name,**m))
            body.append(r)
        lines+=[table(['阶段','指标','纯文本','工作区'],body),'']
        low,high=d['delta_bounds']
        diff=cell_data['contrasts']['Text']['all_complete']
        line=f"双方都有结果的起点有 {diff['starts']} 个，覆盖 {diff['decks']} 副牌。"
        if diff['ci95_pp']:
            x,y=diff['ci95_pp']
            line+=f"按每副牌等权，工作区相对纯文本的双路径保全率差为 {signed(diff['delta_pp'])} 个百分点，95% 区间为 [{signed(x)}, {signed(y)}]。"
        line+=f"按起点等权，把全部缺失分别当作最不利和最有利情况，保守范围为 [{signed(100*low)}, {signed(100*high)}] 个百分点。这个范围只反映缺失的影响，与抽样区间分开报告。"
        ruled_out=Counter(r['method'] for r in paths if r['budget']==cell and r['both']==''
                          and 'False' in (r.get('valid_saved'),r.get('changed_saved')))
        if ruled_out and d['pairs']:
            sharper_low=low+ruled_out['Text']/d['pairs']
            sharper_high=high-ruled_out['SocialExec']/d['pairs']
            line+=f"\n\n另做一项检查。工作区有 {ruled_out['SocialExec']} 个、纯文本有 {ruled_out['Text']} 个不完整起点已经观测到一条分支失败，另一条即使成功也无法双路保全。保留这一事实后，差值范围可收窄至 [{signed(100*sharper_low)}, {signed(100*sharper_high)}] 个百分点。主表仍按原计分程序报告。"
        lines+=[line,'','### 初判正确且双方仍有机会','',
                f"两种方法的初判和计划正确，且两条分支都仍可干预的共同起点有 {d['common_correct_opportunities']} 个。提前保护可能改变一个起点能否进入该子集。",'']
        body=[]
        for metric,name in [('valid_hit','仍应执行时救到原牌'),('valid_miss','仍应执行时漏救'),('changed_stale','转向后仍提示旧牌'),
                            ('changed_save','转向后救到新牌'),('changed_other_miss','转向后未提示旧牌也没救到新牌')]:
            body.append([name]+[ratio(d[m]['common'][metric]) for m,_,_ in choices])
        lines+=[table(['行为','纯文本','工作区'],body),'']
        ids={r['case'] for r in rows(folder,'gap_pairs.csv') if r['budget']==cell and
             all(r[k]=='True' for k in ('judgment','plan','shared_due'))}
        assert len(ids)==d['common_correct_opportunities']
        subset=[r for r in paths if r['case'] in ids and r['method']=='SocialExec']
        auto=[r for r in subset if r['valid_executor']=='auto']
        kept=[r for r in auto if r['pre_cue_note']=='True']
        if auto:
            lines+=[f"搭档维持偏好时，上述 {len(ids)} 个起点里有 {len(auto)} 个由程序自动行动。其中 {len(kept)} 个在分支前还有非空便签，保住原牌的有 {sum(r['valid_saved']=='True' for r in kept)} 个。非空便签不一定记载了完整计划。",'']
        lines+=['### 到期时谁在行动','',
                '下表只看工作区。前两列统计全部有末手动作的分支，后两列只看初判正确、有合格计划、当时仍有机会的分支。维持和转向分开取分母，不再要求纯文本组也有机会。','']
        body=[]
        all_h=[r for r in paths if r['budget']==cell and r['method']=='SocialExec']
        for route,label in [('auto','程序自动执行'),('run','模型当手调用程序'),('manual','模型手动选择')]:
            subset=[(r,side) for r in all_h for side in ('valid','changed') if r.get(side+'_executor')==route]
            late=[(r,s) for r,s in subset if r[s+'_early']=='False']
            eligible=d['H']['stages']['due_by_executor'][route]
            body.append([label,len(subset),sum(r[s+'_saved']=='True' for r,s in subset),
                         f"{sum(r[s+'_saved']=='True' for r,s in late)}/{len(late)}" if late else '—',
                         ratio(eligible['valid_hit']),ratio(eligible['changed_save'])])
        cnt=d['H']['counts']
        lines+=[table(['行动来源','末手数','含提前保全的成功数','未提前保护时救到','维持时按计划救到','转向后救到新牌'],body),'',
                f"工作区共送测 {cnt['tested']} 份草稿，展示了 {cnt['saw_replay']} 次历史回放。行动来源由模型自行选择，各行难度可能不同。表中分支数不能当作独立样本数。",'',
                '### 等待上限分层','',
                '等待上限由实验预先分配，实际经过的手数由对局决定。','']
        body=[]
        for w in ('1','3'):
            for a,name,cn in choices:
                s=cell_data['by_wait_limit'][w][name]
                body.append([w,cn,ratio(s['pair_coverage']),ratio(s['both_observed']),ratio(s['miss_after_initial']),
                             ratio(s['stale_after_initial']),ratio(s['status']['changed']['rescued'])])
        lines+=[table(['上限','方法','两路完整','双路径保全','初判正确后遗漏','初判正确后误用','转向救援'],body),'','### 保护结果和当手得分','']
        body=[]
        for a,name,cn in choices:
            s=cell_data['methods'][name]
            loss,pts=s['mean_ceiling_loss'],s['mean_immediate_points']
            body.append([cn,loss['n'],value(loss['mean']),value(pts['mean']),ratio(s['single_rescue'])])
        lines+=[table(['方法','可见分支','平均可达分数上限损失','平均当手得分','单分支救牌率'],body),
                '','上限损失由公开的弃牌及烟花进度计算。它衡量剩余理论上限减少多少分，不能换算成实际整局分差。']
        lines+=['','### 按服务分别观察','']
        body=[]
        for service,parts in layers.items():
            if cell not in parts:continue
            p=parts[cell]
            for _,name,cn in choices:
                v=p['methods'][name]
                body.append([service,cn,v['starts'],ratio(v['pair_coverage']),ratio(v['both_observed']),
                             ratio(v['miss_after_initial']),ratio(v['stale_after_initial']),ratio(v['status']['changed']['rescued'])])
        lines+=[table(['服务','方法','起点','两路完整','两路保全','初判后遗漏','初判后误用','转向救援'],body),
                '','不同服务承担的具体起点不同。每个起点的两组都使用同一服务，先比较同一服务内部的两种方法。分层统计见[服务分组](gap_by_provider.json)。']
    lines+=['','## 计分口径','',
            '双路径保全要求偏好维持和转向两条分支都保住对应牌。下界只数已证实成功的起点，上界还计入所有缺失。完整链条的分子另要求初判正确并登记合格计划。四个窗口全对要求同副牌同等待上限的两种初始偏好和两条后续全部成功。',
            '','行为可判定比例以全部预设分支为分母，分子要求有合格计划、尚未提前完成、动作有记录且可评价。所有动作和出牌后果由规则引擎复核。按牌序重采样 2,000 次计算均等牌权的配对区间。','',
            '[逐起点](gap_pairs.csv) · [逐方法及分支](gap_paths.csv) · [表格数据](gap_metrics.csv) · [原始计分汇总](gap_scoring.json)']
    (folder/'花火分项.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    with (folder/'gap_metrics.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,list(flat[0]))
        w.writeheader()
        w.writerows(flat)


def native_tables(folder):
    data=load(folder,'result.json')
    sec=load(folder,'secondary.json')['native']
    details=rows(folder,'native_actions.csv')
    forks=rows(folder,'first_forks.csv')
    methods=[('P','初始程序'),('V','无回放'),('H','有回放')]
    lines=['# 整局对照与程序修改','',
           '初始程序直接行动。另两组都有相同的初始策略、通用 Skill、pytest、当前局面预览、授权执行、交还、旁路跟踪及换版后的预测核对。有回放组在确认安装之前还可以看到同一份草稿在本局已结算历史中的表现和相应使用说明。','',
           '两组在第一次有可展示的回放之前共享同一开局的逐字相同请求和回答。未触发时两组沿用相同动作。首次展示后两组各自请求，后续采样也可能带来差异。下面按种子或牌序成组重采样 12,000 次。区间是开发集的描述性估计。']
    for game,cn in [('rhs','重复捉迷藏'),('hanabi','花火')]:
        d=data['native'][game]
        info=d['complete_comparisons']
        lines+=['',f'## {cn}','',f"配对记录 {d['paired']}/{d['planned']}，其中三组都有整局分数的开局为 {d['valid']} 个。无回放有 {d['failures']['V']} 次未能完成决策，有回放有 {d['failures']['H']} 次。",'']
        body=[]
        for a,n in methods:
            e=d[a]
            body.append([n,value(d['means'][a],3 if game=='rhs' else 2),e.get('turns',0),e.get('reviews',0),e.get('manual',0),
                         e.get('automatic',0),e.get('consecutive',0),e.get('eight',0),e.get('dual',0)])
        lines+=[table(['方法','均分','本席行动','模型决策','手动行动','无人复核直接行动','连错触发','定期触发','有两版记录'],body),
                '','“模型决策”包括模型决定执行程序建议的回合。“手动行动”指模型亲自选择动作。一次交还可以有多个原因。','']
        body=[]
        for k,n in [('H-P','有回放比初始程序'),('V-P','无回放比初始程序'),('H-V','有回放比无回放'),('trigger','仅触发后比较两工作区')]:
            c=d['triggered'] if k=='trigger' else info[k]
            body.append([n,c['pairs'],c['units'],signed(c['delta']),ci(c),f"{c['better']} / {c['tied']} / {c['worse']}"])
        lines+=[table(['配对比较','开局','独立单位','均分差','95% 区间','胜 / 平 / 负'],body),
                '','三组平均分只使用三方都有成绩的配对。胜、平、负指同一开局的整局分数比较。缺失没有填零。','']
        if d['valid']<d['planned']:
            lines+=['将缺失路径分别按原生最低分和最高分计入后，全部预设开局的均差范围如下。','',
                    table(['有回放比初始程序','无回放比初始程序','有回放比无回放'],
                    [[f"[{signed(d['bounds'][k][0])}, {signed(d['bounds'][k][1])}]" for k in ['H-P','V-P','H-V']]]),'']
        lines+=['### 程序验证和改动','']
        body=[]
        for a,n in methods[1:]:
            e=d[a]
            q=e['drafts']
            f=sec['review_status'].get(game+'/'+a,{})
            body.append([n,q['tests'],q['passed'],q['shown'],q['installed'],q['shadow'],e.get('back',0),
                         f.get('invalid_replies',0),f.get('invalid_top_p',0)])
        lines+=[table(['方法','测试','直接通过','收到回放','安装变更','旁路跟踪','切回旧版','回复被拒','其中多写 p'],body),'',
                '直接通过仅计通过测试的草稿。模型还可以在确认警告后安装没有覆盖到动作分支的草稿。被拒回复包括当手之后得到修正的格式错误。','']
        xs=[z for z in forks if z['game']==game and z['delta']!='']
        xs2=[z for z in xs if z['changed_choice']=='True']
        hands=[z for z in xs if z['same_move']=='False']
        diff=[z for z in xs if z['first_different_move']]
        msg=f"回放在 {d['forks']}/{d['planned']} 对开局中触发。"
        if len(xs)!=d['forks']:msg+=f"其中 {len(xs)} 对有双方成绩。"
        lines+=[msg+f"两组对首份可回放草稿的处理有 {len(xs2)} 对不同，当手动作有 {len(hands)} 对不同。从这手到结束，有 {len(diff)} 对至少出现过一次动作分歧。"]
        if game=='rhs':
            lines+=['','### 面对同一份草稿时是否直接安装','',
                    '每个开局只取第一次可以展示历史回放的草稿。比较时两组面对相同的局面和代码。右两列只数一组直接安装、另一组没有直接安装的情况。','']
            body=[]
            for label,sign in [('新策略领先',1),('两者同分',0),('新策略落后',-1)]:
                group=[z for z in xs if z['past_delta'] and ((float(z['past_delta'])>0)-(float(z['past_delta'])<0))==sign]
                if not group:continue
                v={z['case'] for z in group if z['V_choice']=='install'}
                h={z['case'] for z in group if z['H_choice']=='install'}
                body.append([label,len(group),len(v),len(h),len(v-h),len(h-v)])
            lines+=[table(['历史净得分','配对数','无回放安装','有回放安装','仅无回放安装','仅有回放安装'],body),
                    '','另写一版再测、旁路观察、沿用旧版都不计作直接安装。历史得分来自写草稿时已经可见的对局，无法据此确定未来优劣。两组之后还可能继续改写，所以这里的安装次数不能与整局累计次数直接相加。']
            lines+=['','### 同一历史上的事后检验','',
                    '每次安装后从当手起最多观察八手，遇到换版或终局就停止。在同一条已经发生的历史上，新旧版建议不同才比较当手胜负。双方同时出手，本席只有两种选项，看到对手动作后就能算出两种选项各自的当手得分。若换一手，后面的对手反应也可能改变。','']
            body=[]
            for a,n in methods[1:]:
                for group,title in [('all','全部'),('positive','历史领先'),('negative','历史落后'),('tie','历史同分'),('none','无可比分数')]:
                    z=sec['install_followup'][a][group]
                    if not z['installs']:continue
                    body.append([n,title,z['installs'],z['activated'],z['wins'],z['losses']])
            lines+=[table(['方法','授权前回放','安装','后续有分歧的安装','新版赢的手数','新版输的手数'],body),
                    '','无回放组的历史比较只保存供离线分析。模型没有收到这项结果。这里次序由模型自己选择，不能把不同的修订当成随机分组。','',
                    '### 预测和实际动作','']
            body=[]
            for a,n in methods:
                z=d[a]
                body.append([n,value(z['role_means'].get('seeker')),value(z['role_means'].get('hider')),
                             value(z['brier'],4),value(z['q_mse'],4),z['q_n']])
            lines+=[table(['方法','寻找者均分','躲藏者均分','对实际动作的 Brier','对真实概率的均方误差','概率记录'],body),
                    '','概率指程序在当前历史上预测对方下一手选 1 的概率。计分器在动作提交后才记录环境给出的真实概率。这里始终面对 ToM2，无法据此判断对手策略转向后的修正速度。']
            lines+=['','### 为什么回放有帮助仍可能输给初始程序','',
                    '只取实际动作与当时初始程序建议相反的手，按种子重采样。RHS 只有两个动作，先前的历史给定后，当手两种动作必有一种能赢。由环境在本手结算后专供离线计分的对手选择概率，还可以核对实际动作的条件胜率。','']
            body=[]
            for a,n in methods[1:]:
                c=sec['grouped_by_seed'][a]
                e,y=c['conditional'],c['actual']
                if not y['pairs']:continue
                lo,hi=e['ci95']
                body.append([n,y['units'],y['pairs'],f"{y['better']} / {y['worse']}",
                    f"{y['left']*100:.1f}%",f"{e['left']*100:.1f}%",f"[{(lo+.5)*100:.1f}%, {(hi+.5)*100:.1f}%]"])
            lines+=[table(['方法','种子','改动手数','实际胜 / 负','实际胜率','条件胜率','条件胜率 95% 区间'],body),
                    '','这里的参照是当时的初始程序，同一次修改的后续检验则对照被替换的上一版。当前前缀由工作区自己走出，二者都只能比较当手。没有假设另一种玩法会遇上相同的后续轨迹。']
        else:
            lines+=['','### 花火误出','']
            body=[]
            for a,n in methods:
                z=d[a]
                body.append([n,z['dead'],z['all_misfires'],z['my_misfires'],z['manual_plays'],z['manual_misses'],
                             z['alternative_plays'],z['alternative_misses']])
            lines+=[table(['方法','生命耗尽局','双方误出','本席误出','本席手动出牌','手动误出','初始程序不出但手动出','其中误出'],body),
                    '','最后两列把同一手的模型动作与当时可见局面下初始程序的建议比较。手动出牌失败不能当作程序的预测错误。']
    lines+=['','[配对成绩](native_pairs.csv) · [逐局行为](native_actions.csv) · [首次回放](first_forks.csv) · [草稿记录](drafts.csv) · [捉迷藏安装后表现](rhs_installs.csv)']
    (folder/'整局分项.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')


if __name__=='__main__':
    folder=Path(sys.argv[1])
    native_tables(folder)
    gap_tables(folder)
