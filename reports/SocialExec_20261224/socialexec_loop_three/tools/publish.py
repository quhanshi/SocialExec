"""Build the read-only report from validated native rollouts. No API key, raw prompts or model text."""
import argparse, csv
import json
from pathlib import Path

from audit import avg,build,dump,ensure,sha


def stories(m,rows,ts):
    c,h,r=[m["by_game"][b] for b in ("ct","hanabi","rhs")]
    added,wrong=h["plays"]["manual_added_play"]
    back=[t for t in ts if t["op"]=="back"]
    better=sum(t["reviewed_previous"]<t["reviewed_active"] for t in back if t["preference_n"])
    return {
        "ct":f"成交从 {c['deals'][0]} 局增至 {c['deals'][1]} 局。D03 和 D25 两局合计多得 1,099 分。全组没有中途交还或模型修订程序，差异来自手动谈判决定。",
        "hanabi":f"模型将初始建议的非出牌动作改为出牌 {added} 次，其中 {wrong} 次误出。D06 在最后一次误出后从已点亮 16 分变为终局 0 分。不同控制方式面对的局面有差别，这些次数不能直接估计接管的因果效果。",
        "rhs":f"模型在 {r['installed_games']} 局安装过修订，共 {len(back)} 次切回上一版，切换前上一版在可比记录上表现更好的有 {better} 次。对手每轮的真实概率仅用于赛后核对。"
    }


def make_view(out,m,rows,ts,stories):
    raw=Path(__file__).with_name("viewer.html").read_text("utf-8")
    data=dump(dict(m=m,pairs=rows,events=ts,stories=stories)).replace("<","\\u003c")
    (out/"index.html").write_text(raw.replace("__PANEL__",data),encoding="utf8")


def sign(x):
    return f"{x:+.2f}"


def render(root,out):
    m,rows,ts=build(root,out/"data")
    stories_by_game=stories(m,rows,ts)
    make_view(out,m,rows,ts,stories_by_game)
    c,h,r=[m["by_game"][b] for b in ("ct","hanabi","rhs")]
    titles={"ct":"彩色路径谈判","hanabi":"花火","rhs":"重复捉迷藏"}
    order=("ct","rhs","hanabi")
    scores=[]
    controls=[]
    reviews=[]
    billing=[]
    for b in order:
        k=m["by_game"][b]
        scores.append(f"| {titles[b]} | {k['base']:.2f} | {k['loop']:.2f} | {sign(k['delta'])} | {k['win']} / {k['tie']} / {k['loss']} | {k['median_delta']:g} |")
        controls.append(f"| {titles[b]} | {k['pilot_start']}/12 | {k['auto']} / {k['turns']} | {k['unsupervised']} | {k['adopted']} | {k['rule_changes']} | {k['dual']} / {k['paired']} |")
        u=k["reasons"]
        reviews.append(f"| {titles[b]} | {k['handoffs']} | {u.get('two_misses',0)} | {u.get('eight_auto',0)} | {u.get('two_misses+eight_auto',0)} | {u.get('manual',0)} | {k['changes']} |")
        billing.append(f"| {titles[b]} | {k['review']} | {k['calls']} | {k['extra']} | {k['truncations']} | {float(k['quoted']):.6f} |")
    backs=[t for t in ts if t["op"]=="back" and t["preference_n"]]
    trace=[f"| {t['case']} | {t['turn']} | {t['preference_n']} | {t['reviewed_active']:.4f} | {t['reviewed_previous']:.4f} |" for t in backs]
    d10=next(x for x in rows if x["case"]=="D10")
    rhs_wo=[p for p in rows if p["game"]=="rhs" and p["case"]!="D10"]
    rhs_wo_best=[p for p in rows if p['game']=='rhs' and p['case']!='D41']
    hana_wo=[p for p in rows if p["game"]=="hanabi" and p["case"]!="D06"]
    ct_wo=[p for p in rows if p["game"]=="ct" and p["case"] not in ("D03","D25")]
    shared=sum(t["manual_override"] for t in ts)
    errors=[t for t in ts if t["misfire"] and t["manual_override"]]
    planned=h["plays"]["manual_added_play"]
    touched=[t for t in ts if t["game"]=="rhs" and t["reviewed_active"] is not None]
    better=[t for t in touched if t["reviewed_previous"] < t["reviewed_active"]]
    worse=[t for t in touched if t["reviewed_previous"] > t["reviewed_active"]]
    tie=len(touched)-len(better)-len(worse)
    swaps=lambda items: sum(t["op"]=="back" for t in items)
    # Switches and action differences are counted separately from program invocations.
    install=r["versions"].get("install",0)
    nreset=r["versions"].get("reset",0)
    missed=[t for t in ts if t["program"] and t["misfire"]]

    hanabi_total=sum(int(t["own_play"]) for t in ts if t["program"] and t["game"]=="hanabi")
    diffs=lambda vals:avg(x["delta"] for x in vals)
    logrows=[]
    for x in rows:
        logrows.append(f"| {x['case']} | {titles[x['game']]} | {x['unit']} | {x['seat']} | {x['partner']} | {x['base']:g} | {x['loop']:g} | {x['delta']:+g} | {x['first_change'] or '—'} |")
    lines=lambda xs:"\n".join(xs)
    repairs="、".join(f"{z['scenario']} 第 {z['turn']} 手" for z in m["repairs"])
    qbase,qnew=r["truth_mse"]
    tom=r["split"]["ToM2"]
    ws=r["split"]["WSLS"]
    report=f"""# SocialExec 自主授权循环 · 三项原生整局开发实验

2026-12-24　[查看交互结果和逐手动作](index.html)　[36 组配对得分](data/pairs.csv)　[逐手核验](data/turns.csv)　[计费回执](data/invoices.csv)　[复算说明](REPRODUCE.md)

**完整机制在重复捉迷藏中自然跑通。谈判的主要收益来自模型手动改价，花火的手动出牌出现多次误出。**

每项 12 个开发开局，各运行一次冻结初始程序和一次自主授权版本。没有启动正式全量对照、机制专用合成任务或 §7.2 消融。研究提纲和默认方法未改。

## 一　配对成绩

| 任务 | 初始程序 | 自主授权版 | 平均变化 | 提高 / 持平 / 降低 | 差值中位数 |
|---|---:|---:|---:|---:|---:|
{lines(scores)}

三项分别使用本席最终净收益、50 轮净分和花火团队得分。开局、席位、互动对象与随机种子逐一绑定。谈判和花火各含 6 个底局，捉迷藏含 3 个底局。每项的 12 局有重复底局，样本小且开发集已用于选型，判断以描述性比较为限。不对异尺度得分求平均，也不将相同底局的不同席位当作独立重复。

### 彩色路径谈判

{stories_by_game['ct']} D03 的手动报价使本席从 −3 变为 597。D25 在第二手选择继续报价，得分从 47 变为 546。去掉这两局，其余十局平均差为 {sign(diffs(ct_wo))}。这是看完结果后的敏感性检查，全部 12 局保留在主表。

### 重复捉迷藏

新旧程序同局跟踪和回滚都自然触发了。对 WSLS 的平均净分为 {ws[0]:.2f} → {ws[1]:.2f}，存在明显上限。对 ToM2 为 {tom[0]:.2f} → {tom[1]:.2f}。以每条路径的对手行动 1 真实概率为赛后参照，初始与新版本均方误差分别为 {qbase:.4f} 和 {qnew:.4f}。两组实际走出的历史可以不同。不能从原生局净分推断模型对规律转向反应更快。

D41 从 −14 提高到 4，本局没有安装新函数。去掉这局后，其余 11 局平均差为 {sign(diffs(rhs_wo_best))}。因此整组多得的分数不能归功于修订或回滚。

### 花火

D06 前 32 手与对照完全相同，第 33 手因满八手交还，模型改变弃牌位置并保留手动控制。第 34 手，初始程序在当时局面建议弃牌，模型改为出牌并丢掉最后一条命，原本已点亮的 16 分被清零。对照局终分 18，不能把两局的 18 分差额全部归给某一手。

程序自动选择出牌共 {hanabi_total} 次，其中 {len(missed)} 次本席误出。模型手动选择与当前程序不同的出牌动作共 {h['plays']['manual_other'][0]} 次，误出 {len(errors)} 次，其中从非出牌改为出牌 {planned[0]} 次，误出 {planned[1]} 次。两种控制方式遇到的局面不同，不能将两类误出率之差解释为交还的因果效应。剔除 D06 后其余 11 局平均差仍为 {sign(diffs(hana_wo))}。本表没有询问模型对关键牌或搭档偏好的独立判断，不能将误出直接标成知行脱节。

## 二　程序如何实际被使用

| 任务 | 首手用程序 | 程序出手 / 总手数 | 没有询问模型的手数 | 手动改动当前建议 | 修订程序改变初始动作 | 有旧版 / 可配对 |
|---|---:|---:|---:|---:|---:|---:|
{lines(controls)}

程序出手包含模型在复核当手明确执行程序。手动改动按实际动作与本手当前策略建议不同计数，自动改动以该局面冻结初始程序建议为参照。前者共 {shared} 手。旧版只用来跟踪预测，不决定动作和交还。整批中自动动作和程序提交结果不一致的次数为 0。

| 任务 | 中途交还总数 | 仅连错两次 | 仅满八手 | 同时满足 | 继续手动 | 版本变更 |
|---|---:|---:|---:|---:|---:|---:|
{lines(reviews)}

工作区在模型首次授权后自动运行。每次交还或手动续走时，模型独立决定本手谁出手、下手是否继续自动、是否安装新函数、切回上一版或恢复初始版。修订先在断网工作区检验，只对有效改版保留前一版本。交还重置自动段计数，改版重置双版本比较窗口。每手先预测，真实动作公开后核对。仅比较与实际动作条件一致的预测，预测概率为 0.5、结果不可观察或预测不适用会打断连错，终局无需再交还。

## 三　旧版跟踪有没有被用到

捉迷藏有 {r['installed_games']} 局自然安装新函数，共安装 {install} 次、切回上一版 {len(backs)} 次、恢复初始版 {nreset} 次。修订程序执行了 {r['rule_auto']} 手，其中 {r['rule_changes']} 手实际改变了该局面初始程序的动作。捉迷藏两版共有 {r['paired']} 个可比预测，当前版的 Brier 误差为 {r['paired_brier_active']:.4f}，上一版为 {r['paired_brier_previous']:.4f}。数值越低越好。回滚会交换两个位置，所以“当前版”并不总是新写的函数。

共有 {len(touched)} 次复核能看到两版成绩。上一版误差较低时，模型切回了 {swaps(better)}/{len(better)} 次。当前版较低时切回了 {swaps(worse)}/{len(worse)} 次。还有 {tie} 次两版相同。各次复核可共享一部分观察记录，不能视为独立样本。看得到成绩且行为一致，仍不足以证明展示成绩导致了回滚。

| 开局 | 本席手数 | 已有可比样本 | 切换前的当前版误差 | 上一版误差 |
|---|---:|---:|---:|---:|
{lines(trace)}

每行记录一次实际回滚。比较基于同一条实际历史。未运行第二个环境来模拟原程序本来能获得多少回报。

## 四　可见信息与实验边界

- 捉迷藏预测对手本轮选 1，花火预测搭档下一手是否出牌，谈判预测对手是否立刻接受这份实际报价。花火与谈判的平台只给出公开反馈，动作不一致或对方没有回应时跳过。
- 捉迷藏向模型提供初始程序估计、按本方上手动作分组的统计和允许一次未知变化的证据。花火按本方动作类型、谈判按已发报价记录公开事件，概率做 Beta(1,1) 平滑。这些事件预测不等于完整任务效用。
- 牌组、隐藏牌面、谈判对手目标、互动对象身份、种子和真实概率均未作为模型输入。模型写的本局修订函数可以在下次复核时再次读取。对手目标的程序猜测仅由可见材料计算。
- 自主授权是独立候选版本。花火和谈判的真实调用都未安装修订。两项只验证了自动与手动控制，不能据此评价程序修订的收益。断网强制走通分支不算模型自主选择。与初始程序比较混合了手动判断、授权、预测提示与改版的作用，无法归因给某一组件。

## 五　费用和完整性

| 任务 | 模型决策点 | 计费请求 | 其中额外重试 | 触及长度上限 | 报价（美元） |
|---|---:|---:|---:|---:|---:|
{lines(billing)}

所有请求指定 GalaxyWaveAI 的 deepseek-v4.1-flash-1214。{m["model_counts"]["deepseek-v4.1-flash-1214"]} 张回执使用请求名，{m["model_counts"]["deepseek-v4-1-flash-261214"]} 张返回 deepseek-v4-1-flash-261214。按预先允许的两种返回名记账，没有主动切换路由。服务端内部权重是否完全相同无法独立验证。峰值并发 {m['peak']}，共 {m['calls']} 张回执，含重试和空回复。报价合计 ${float(m['fees']):.8f}，以余额核对实扣 **${m['change']} / $5.00**。请求保护额度的历史峰值为 ${m['guard']:.6f}，包含在途预留。429 共 {m['states'].get('limit',0)} 次，未结算请求为 0。完成 {m['turns']} 手新版行动，36 组共 72 局均从初始状态断网重放，动作、回执、版本和原生得分完全一致。另有 12 个与旧试跑相同的初始程序对照逐手匹配。

格式处理涉及 {repairs}。第三份回复多了一项 type=json_object，原始解析失败。保留原文与费用，仅移除此字段，原动作、授权、策略函数和便签均不变。D10 的配对成绩为 {d10['base']:g} → {d10['loop']:g}。排除这局后，捉迷藏其余 11 局平均差为 {sign(diffs(rhs_wo))}。没有替模型决定动作。

## 六　每个开局

“首次不同”指两条实际路径第一次选择不同动作的本席手数。后续可能面对不同的状态。

| 编号 | 任务 | 底局 | 席位 | 互动对象 | 初始 | 新版 | 差值 | 首次不同 |
|---|---|---|---|---|---:|---:|---:|---:|
{lines(logrows)}
"""
    (out/"README.md").write_text(report,encoding="utf-8")
    print(dump(dict(cases=len(rows),actions=len(ts),amount=m["change"])))


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("root",type=Path)
    p.add_argument("out",type=Path)
    a=p.parse_args()
    render(a.root,a.out)
