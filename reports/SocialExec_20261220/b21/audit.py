"""P20. Offline fixed-board audit. Never import the launchers or a model client."""
from collections import Counter, defaultdict
from hashlib import sha256
from importlib.util import spec_from_file_location, module_from_spec
from itertools import product
import json
from pathlib import Path
from statistics import fmean, median, pstdev
import sys

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[2]
RUN=ROOT/"runs/ct/ct_b21_low_screen_p20"
P18=ROOT/"runs/ct/ct_s04_low_screen_p18"


def module(name,path):
    spec=spec_from_file_location(name,path)
    mod=module_from_spec(spec)
    old=sys.dont_write_bytecode
    try:
        sys.dont_write_bytecode=True
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode=old
    return mod


ct=module("ct_effort_offline",HERE.parent/"ct_effort/audit.py")
read,require,write,table=ct.read,ct.require,ct.write_csv,ct.table
UP=ct.LIVE/"external/Theory-of-Mind-in-LLMs"
ARMS=("A","S0","S4")
OPP=("ToM0","ToM1")
CONTRASTS=(("S4","S0"),("S4","A"),("S0","A"))
METRICS=("score","gain","other_score","joint_score","actions","deal","withdrawn","timeout",
         "own_proposals","own_repeats","any_bash","bash_calls","auto_decisions","model_calls","extra_calls",
         "elapsed_s",*ct.TOKENS,"w4","w5")
GAME_HASH="cc7e64c52c08edd77cde343f9471506a6cf9ef4ec1072c1f01594afda149166b"
OPP_HASH="06258d8d485dc9a6c264d278df796ddb6924500d315c8ea57af6ba8b53b05392"


def board():
    """Only the frozen, pure utility table. No opponent or model execution."""
    file=UP/"game/colored_trails.py"
    require(ct.sha(file)==GAME_HASH and ct.sha(UP/"agents/tom_agent.py")==OPP_HASH,"CT native files changed")
    b=read(UP/"boards_50.json")["boards"][21]
    spec={k:b[k] for k in ("board","chips1","chips2","location1","location2")}
    payload=dict(board_id="ct_b21",board_index=21,**spec)
    key=sha256(json.dumps(payload,sort_keys=True).encode()).hexdigest()
    g=module("ct_b21_utility",file).Game_ct()
    g.load_setting(**spec)
    pool=tuple(b["bin_max"])
    pay={}
    for vec in product(*(range(v+1) for v in pool)):
        code=type(g).convert_chips(vec,g.bin_max)
        pay[vec]=(g.utility_function[g.locations[0]][code],g.utility_function[g.locations[1]][g.flip_array[code]])
    initial=tuple(b["chips1"])
    require(pay[initial]==(300,350) and tuple(pool[i]-initial[i] for i in range(5))==tuple(b["chips2"]),
            "board or utility initialization")
    return dict(opening=key,pay=pay,pool=pool,initial=initial)


def fmtvec(v):
    return " ".join(map(str,v))


def resolve(moves,b):
    """Reconstruct allocations in the P0 frame, including native withdraw-before-accept precedence."""
    previous=None
    info={}
    final=b["initial"]
    first=None
    for j,move in enumerate(moves):
        v=tuple(map(int,move["chips"].split()))
        require(v in b["pay"] and move["step"]==j+1 and move["side"]==("own" if j%2==0 else "other"),
                "invalid move vector or actor")
        hold=tuple(x-y for x,y in zip(b["pool"],v)) if j%2 else v
        action="withdraw" if hold==b["initial"] else "accept" if hold==previous else "propose"
        require(action==move["outcome"] and (action=="propose" or j==len(moves)-1),"native outcome")
        if j==0:
            first=hold
            info.update(first_action=action,first_hold=fmtvec(first),
                        first_gain=b["pay"][first][0]-300,first_other_gain=b["pay"][first][1]-350)
        if j==1:
            info.update(first_reply=action,reply_hold=fmtvec(hold))
        if action=="accept":
            final=hold
        previous=hold
    require(moves and (action!="propose" or len(moves)==100),"incomplete negotiation")
    gain,other=b["pay"][final]
    return dict(**info,final_hold=fmtvec(final),score=gain-300-len(moves),other_score=other-350-len(moves))


def history_groups(records):
    """Only the same opponent AND identical full public histories are comparable."""
    buckets=defaultdict(list)
    for game,moves in records:
        prefix=[]
        for m in moves:
            token=(m["outcome"],m["chips"])
            if m["side"]=="other":
                buckets[game["opponent"],tuple(prefix)].append((game["arm"],game["repeat"],token))
            prefix.append(token)
    rows=[]
    for (opp,prefix),answers in sorted(buckets.items()):
        response=Counter(a[2] for a in answers)
        n=len(answers)
        pairs=n*(n-1)//2
        equal=sum(x*(x-1)//2 for x in response.values())
        rows.append(dict(opponent=opp,prefix_steps=len(prefix),
                         prefix="|".join(f"{a} {v}" for a,v in prefix),n=n,arms=len({a[0] for a in answers}),
                         repeats=len({a[1] for a in answers}),distinct_responses=len(response),
                         pairs=pairs,agreements=equal,conflicts=pairs-equal,
                         replies=" | ".join(f"{a} {v} ×{count}" for (a,v),count in sorted(response.items()))))
    return rows


def pair_rows(rows):
    indexed=defaultdict(dict)
    for r in rows:
        if r["status"]!="valid":
            continue
        d=indexed[r["opponent"],r["arm"]]
        require(r["repeat"] not in d,"duplicate draw")
        d[r["repeat"]]=r
    contrasts=[]
    details=[]
    for opp in OPP:
        for a,c in CONTRASTS:
            left,right=indexed[opp,a],indexed[opp,c]
            pairs=[]
            for i,x in sorted(left.items()):
                for j,y in sorted(right.items()):
                    row=dict(opponent=opp,contrast=a+"-"+c,left=i,right=j,same_index=int(i==j),
                             left_score=x["score"],right_score=y["score"],
                             **{k:x[k]-y[k] for k in METRICS})
                    require(row["score"]==row["gain"]-row["actions"],"score decomposition")
                    pairs.append(row)
                    details.append(row)
            same=[r for r in pairs if r["same_index"]]
            off=[r for r in pairs if not r["same_index"]]
            require(len(pairs)==len(left)*len(right) and len(same)==len(left.keys()&right.keys()),"pair count")
            for scope,sample in (("all",pairs),("different_index",off),("same_index",same)):
                n=len(sample)
                rec=dict(opponent=opp,contrast=a+"-"+c,scope=scope,left_valid=len(left),right_valid=len(right),
                         n=n,planned={"all":100,"different_index":90,"same_index":10}[scope])
                if n:
                    delta=[row["score"] for row in sample]
                    wins=sum(d>0 for d in delta)
                    ties=delta.count(0)
                    losses=n-wins-ties
                    rec.update(wins=wins,ties=ties,losses=losses,p_win=wins/n,p_tie=ties/n,p_loss=losses/n,
                               median=median(delta),**ct.means(sample,METRICS))
                    for f in ("w4","w5"):
                        denom=sum(right[r["right"]][f] for r in sample)
                        rec["ratio_"+f]=sum(left[r["left"]][f] for r in sample)/denom if denom else None
                contrasts.append(rec)
    return contrasts,details


def collect(m,b):
    tasks={t["record_key"]:t for t in m["tasks"]}
    completed=defaultdict(list)
    failures=Counter()
    physical=defaultdict(lambda:defaultdict(list))
    progress=read(RUN/"progress.json")
    for e in ct.read_jsonl(RUN/"episodes.jsonl"):
        k=e["record_key"]
        require(k in tasks,"foreign episode key")
        if e.get("error") is not None:
            failures[k]+=1
        else:
            completed[k].append(e)
    ids={}
    rids=Counter()
    qs=list(ct.read_jsonl(RUN/"requests.jsonl"))
    for q in qs:
        k=q["record_key"]
        a=q["attempt_id"]
        require(k in tasks and a and ids.setdefault(a,k)==k,"invalid attempt")
        require(q["role"]=="evaluated" and q["model"]==q["evaluated_model"]==m["model"],"request model")
        if q.get("request_id"):
            rids[q["request_id"]]+=1
        physical[k][a].append(q)
    total=ct.receipt_counts(qs)
    require(progress["total"]==60 and progress["completed"]<=len(completed),"progress mismatch")
    require(progress["state"]!="completed" or len(completed)==60,"early completion")
    for field in ("requests",*ct.TOKENS):
        require(total[field]>=(progress["usage"].get(field) or 0),"usage behind checkpoint")
    games,records,parts,offers=[],[],[],[]
    for k,t in tasks.items():
        tag=dict(opponent=t["other_roles"],arm=t["arm_alias"],repeat=t["repeat"])
        ep=completed[k]
        scopes=physical[k]
        winner=None
        status="duplicate" if len(ep)>1 else "error" if failures[k] else "missing"
        g=dict(**tag,status=status,attempts=len(scopes),episode_errors=failures[k])
        if len(ep)==1:
            try:
                stats,moves,calls,winning=ct.inspect_game(RUN,t,ep[0],scopes,m["budget"])
                if stats["status"]=="valid":
                    result=resolve(moves,b)
                    require(all(result[x]==stats[x] for x in ("score","other_score")),"native utility mismatch")
                    if len(moves)>=3:
                        result["next_action"]=moves[2]["outcome"]
                        result["next_hold"]=moves[2]["chips"]
                    result["p4_allocation"]=int(result["final_hold"]=="1 0 0 1 2")
                    g.update(result,first_input=calls[0]["input_tokens"])
                    for move in moves:
                        vec=tuple(map(int,move["chips"].split()))
                        hold=vec if move["side"]=="own" else tuple(x-y for x,y in zip(b["pool"],vec))
                        x,y=b["pay"][hold]
                        offers.append(dict(**tag,**move,p0_hold=fmtvec(hold),p0_gain=x-300,p1_gain=y-350))
                    records.append((g,moves))
                g.update(stats)
                winner=winning
            except (ValueError,TypeError,AttributeError,IndexError,KeyError,OSError) as exc:
                g.update(status="invalid",issue=str(exc) if type(exc) is ValueError and len(str(exc))<60
                         else type(exc).__name__)
        segments=ct.physical_parts(tag,scopes,g["status"],winner)
        for p in segments:
            p["status"]=g["status"]
            p["in_score"]=int(g["status"]=="valid" and p["phase"]=="terminal" and p["transport"]=="success")
        parts.extend(segments)
        for key in ct.JOURNAL:
            g["physical_"+key]=sum(x[key] for x in segments)
        games.append(g)
    require(total==ct.sums(parts,ct.JOURNAL),"physical partition")
    diagnostics=dict(attempts=len(ids),duplicate_request_ids=sum(n>1 for n in rids.values()),
                     episode_errors=sum(failures.values()),worker_errors=len(list(ct.read_jsonl(RUN/"attempt_errors.jsonl"))),
                     state=progress["state"],**total)
    return games,offers,parts,history_groups(records),response_table(records),diagnostics


def distribution(rows):
    summaries,frequencies,sequences=[],[],[]
    for opp,arm in product(OPP,ARMS):
        group=[r for r in rows if r["opponent"]==opp and r["arm"]==arm and r["status"]=="valid"]
        if not group:
            continue
        rec=dict(opponent=opp,arm=arm,n=len(group),planned=10)
        scores=[r["score"] for r in group]
        rec.update(**ct.means(group,METRICS),min_score=min(scores),max_score=max(scores),
                   sd=pstdev(scores),median=median(scores),p4_count=sum(r["p4_allocation"] for r in group),
                   first_proposals=sum(r["first_action"]=="propose" for r in group))
        summaries.append(rec)
        for label in ("score","first_hold","final_hold"):
            for value,count in sorted(Counter(g[label] for g in group).items()):
                frequencies.append(dict(opponent=opp,arm=arm,variable=label,value=value,count=count,
                                        n=len(group),fraction=count/len(group)))
        paths=defaultdict(list)
        for r in group:
            fields=("first_action","first_hold","first_gain","first_other_gain","first_reply","reply_hold",
                    "next_action","next_hold","final_hold","termination")
            paths[tuple(r.get(k,"") for k in fields)].append(r)
        for path,sample in sorted(paths.items()):
            sequences.append(dict(opponent=opp,arm=arm,**dict(zip(fields,path)),count=len(sample),n=len(group),
                                  fraction=len(sample)/len(group),**ct.means(sample,("actions","score","other_score"))))
    return summaries,frequencies,sequences


def costs(games,parts):
    totals=[]
    for opp,arm in product(OPP,ARMS):
        match=lambda r:r["opponent"]==opp and r["arm"]==arm
        group=[g for g in games if match(g)]
        valid=[g for g in group if g["status"]=="valid"]
        receipts=[p for p in parts if match(p)]
        excluded=[p for p in receipts if not p["in_score"]]
        all_counts=ct.sums(receipts,ct.JOURNAL)
        lost=ct.sums(excluded,ct.JOURNAL)
        for k in (*ct.TOKENS,"w4","w5","requests"):
            field="model_calls" if k=="requests" else k
            require(all_counts[k]==lost[k]+sum(g[field] for g in valid),"logical + excluded accounting")
        states=Counter(g["status"] for g in group)
        totals.append(dict(opponent=opp,arm=arm,planned=len(group),
                           **{x:states[x] for x in ("valid","missing","error","parse_failed","invalid","duplicate")},
                           **all_counts,**{"excluded_"+k:v for k,v in lost.items()}))
    return totals


def pct(x):
    return f"{x:.1%}" if x is not None else "—"


def hist(freq,r,field):
    data=[x for x in freq if x["opponent"]==r["opponent"] and x["arm"]==r["arm"] and x["variable"]==field]
    return "、".join(f"{q['value']} ×{q['count']}" for q in data)


def report(info,summary,frequencies,openings,contrasts,coverage,histories):
    n=info["valid"]
    repeated=[r for r in histories if r["n"]>1]
    across=[r for r in repeated if r["arms"]>1]
    inconsistent=sum(r["conflicts"]>0 for r in repeated)
    missing=sum(g["missing"] for g in coverage)
    count=info["requests"]
    result=["# P20 固定开局重复取样","",
            f"北京时间 {info['start']} 至 {info['end']}。同一块 ct_b21，固定 P0、环境种子 21、low。"
            f"可核验终局 **{n}/60**，缺终局 {missing} 局，其他异常 {60-n-missing} 局。"
            "以下只用 P20 新记录，两个原生对手分开计算。"]
    if n<60:
        result+=["","**未全齐。** 派发次序和局长会改变已完成样本构成。当前差值和频率只作进度描述。"]
    result+=["","## 得分和报价分布",""]
    if summary:
        result += [table(["对手","组","有效","平均净分","中位数","标准差","原始增益","总步数","对手净分","成交率","P4 分配次数","净分 × 次数"],
                         [[r["opponent"],r["arm"],r["n"],r["score"],r["median"],r["sd"],r["gain"],
                           r["actions"],r["other_score"],pct(r["deal"]),r["p4_count"],hist(frequencies,r,"score")]
                          for r in summary]),"",
                   table(["对手","组","首手留给 P0 的向量 × 次数","最终分配给 P0 的向量 × 次数"],
                         [[r["opponent"],r["arm"],hist(frequencies,r,"first_hold"),hist(frequencies,r,"final_hold")]
                          for r in summary]),"",
                   "P4 分配指最终 P0 获得 [1 0 0 1 2]，两方原始增益为 +600、+550。"
                   "此历史参照只标识分配，得分另减双方总步数。退出首手记初始持有，具体动作见[路径](paths.csv)。"]
    else:
        result.append("尚无可核验终局。")
    if openings:
        result+=["","## 预先指定的两种报价","",
                 table(["对手","组","有效","首报 10012","被直接接受","收到 00112","接受","退出","还价","其中还 10012","未回应"],
                       [ct.cols(r,"opponent arm n opened_10012 accepted_10012 got_00112 accept withdraw propose counter_10012 no_reply")
                        for r in openings]),"",
                 "数字均为报价方持有量。收到 00112 表示 P1 提出自行保留该向量，若同意 P0 获得 10021。"
                 "每局只计首次收到该报价后的行动。接受、退出、还价与未回应以收到该报价的局数为分母。","",
                 "以下再限定前两手依次为 P0 报 00121、P1 报 00112。仅对照已走到这段历史的样本，"
                 "无法由此分离方法对首报选择的影响。","",
                 table(["对手","组","同前两手","P0 接受","P0 还 10012","其余"],
                       [[r["opponent"],r["arm"],r["same_prefix"],r["same_accept"],r["same_counter_10012"],
                         r["same_prefix"]-r["same_accept"]-r["same_counter_10012"]] for r in openings])]
    result+=["","## 同一对手下的比较","",
            "左组减右组。全组合含同序号，异序号与同序号的胜平负次数相加得到全组合次数。"
             "概率是当前样本中的胜平负频率，组合之间复用局，不能当作独立开局。",""]
    available=[c for c in contrasts if c["n"]]
    if available:
        labels={"all":"全组合","different_index":"异序号","same_index":"同序号"}
        result += [table(["对手","比较","配法","组合数 / 计划","净分差","胜/平/负","胜率","平率","负率","4 倍比","5 倍比"],
                   [[c["opponent"],c["contrast"],labels[c["scope"]],f"{c['n']}/{c['planned']}",c["score"],
                     f"{c['wins']}/{c['ties']}/{c['losses']}",pct(c["p_win"]),pct(c["p_tie"]),pct(c["p_loss"]),
                     c["ratio_w4"],c["ratio_w5"]] for c in available])]
    else:
        result.append("尚无可比较组合。")
    result+=["","## 对手与公开历史","",
             "运行副本每局重新构造原生对手。原生代码在近似并列时取列表第一项，不能把重复序号视为共同模型随机种子。"
             f"在相同对手类型和完全相同公开行动前缀下，观察到 {len(repeated)} 个至少出现两次的前缀，"
             f"其中 {len(across)} 个跨方法，{inconsistent} 个出现不一致回复。"
             "计数以不同前缀为单位，不能推出未出现过的历史会得到何种回复。","",
             "每局使用相同的初始对手类型可比较不同模型输出面对同一原生规则的表现。"
             "两个对手不合并成更多独立棋盘。原生适配器在 P0 首轮提示中不提供对手类型。"
             "首调用输入长度仅作辅助核对，长度相同不能证明内容完全相同。","",
             "有效局按方法和对手的首调用输入 token 数为 "+info.get("lengths","暂缺")+"。","",
             "## 用量",""]
    if summary:
        result += [table(["对手","组","有效","模型调用","Bash","有 Bash 局比例","输入","输出","其中推理","4 倍","5 倍","秒"],
                         [[r["opponent"],r["arm"],r["n"],r["model_calls"],r["bash_calls"],pct(r["any_bash"]),
                           *[r[k] for k in (*ct.TOKENS,"w4","w5","elapsed_s")]] for r in summary]),"",
                   "以上按各组有效局求均值。4 倍、5 倍将输入加上对应倍数的输出，均非实际价格。推理已包含在输出内。",""]
    result += [f"全部已落盘物理请求 {count:,} 次，失败 {info['failed']} 次，用量未知 {info['unknown']} 次，"
               f"缺价格 {info['unpriced']} 次。{info['positive_reasoning']} 次回执有非零推理用量。","",
               table(["对手","组","有效","缺终局","解析失败","其他异常","请求","失败","输入","输出","排除输入","排除输出"],
                     [[c["opponent"],c["arm"],c["valid"],c["missing"],c["parse_failed"],
                       c["invalid"]+c["error"]+c["duplicate"],c["requests"],c["failed"],c["input_tokens"],
                       c["output_tokens"],c["excluded_input_tokens"],c["excluded_output_tokens"]] for c in coverage]),"",
               "[审计定义](README.md) · [逐局](games.csv) · [逐步报价](moves.csv) · [对手一致性](histories.csv) · "
               "[逐组合](pairs.csv) · [分母与用量](coverage.csv)"]
    return "\n".join(result)+"\n"


def verify_plan(m,b):
    ref=read(P18/"frozen_manifest.json")
    prior=read(ct.PRIOR)
    target={(t["arm_alias"],t["other_roles"]):t for t in prior["tasks"]
            if t["item_id"]=="ct_b21" and t["evaluated_seat"]=="P0"}
    for field in ("model","budget","hashes","upstream","effort","docker_image_id","protocol_version",
                  "workspace_effort","shell_workspaces","split","run_mode","transport_streaming",
                  "transport_retry_stream_disconnect"):
        require(m[field]==ref[field],"P18 setting differs: "+field)
    require(m["effort"]=="low" and m["run_mode"]=="screen_live" and m["extra"]["fixed_environment_seed"]==21,
            "not fixed low")
    require(m["extra"]["protocol_sources"]=={f:ct.sha(HERE/f) for f in ("PLAN.md","launch.py")},
            "protocol source mismatch")
    tasks,labels=ct.validate(m,{})
    require(all(note==prior["method_notes"][name] for name,note in m["method_notes"].items())
            and all(m["method_notes"][name]==note for name,note in ref["method_notes"].items()),
            "method definitions")
    keys={(r["arm_alias"],r["other_roles"],r["repeat"]) for r in tasks.values()}
    require(len(tasks)==60 and m["paired_units"]==20 and set(labels.values())==set(ARMS)
            and keys==set(product(ARMS,OPP,range(10))),"P20 design")
    for r in tasks.values():
        old=target[r["arm_alias"],r["other_roles"]]
        require(r["pair_key"]==old["pair_key"].rsplit("::",1)[0]+"::r"+str(r["repeat"]),
                "pair identity or environment seed")
        require(r["env_seed"]==21 and r["opening_sha256"]==b["opening"],"b21 opening or seed")
        require(all(r[k]==old[k] for k in ("item_id","evaluated_seat","arm","smoke_probe_bash",
                 "env_seed","reasoning_effort","protocol_version","model")),"P4 setup mismatch")
    return ct.check_sources(m)


def response_table(records):
    events=[]
    for game,moves in records:
        seen=False
        for j,m in enumerate(moves):
            if not (m["side"]=="other" and m["outcome"]=="propose" and m["chips"]=="0 0 1 1 2"):
                continue
            next_mv=moves[j+1] if j+1<len(moves) else None
            events.append(dict(opponent=game["opponent"],arm=game["arm"],repeat=game["repeat"],
                               first=int(not seen),step=m["step"],prior_hold=moves[j-1]["chips"],
                               answer=next_mv["outcome"] if next_mv else "no_reply",
                               hold=next_mv["chips"] if next_mv else "",score=game["score"]))
            seen=True
    return events


def opening_stats(summary,games,replies):
    rows=[]
    for s in summary:
        match=lambda x:(x["arm"],x["opponent"])==(s["arm"],s["opponent"])
        valid=[r for r in games if match(r) and r["status"]=="valid"]
        opening=[g for g in valid if g["first_hold"]=="1 0 0 1 2" and g["first_action"]=="propose"]
        seen=[r for r in replies if match(r) and r["first"]]
        outcomes=Counter(r["answer"] for r in seen)
        same=[r for r in seen if r["step"]==2 and r["prior_hold"]=="0 0 1 2 1"]
        rows.append(dict(opponent=s["opponent"],arm=s["arm"],n=len(valid),opened_10012=len(opening),
                         accepted_10012=sum(g.get("first_reply")=="accept" for g in opening),
                         got_00112=len(seen),accept=outcomes["accept"],withdraw=outcomes["withdraw"],
                         propose=outcomes["propose"],no_reply=outcomes["no_reply"],
                         counter_10012=sum(r["answer"]=="propose" and r["hold"]=="1 0 0 1 2" for r in seen),
                         same_prefix=len(same),same_accept=sum(r["answer"]=="accept" for r in same),
                         same_counter_10012=sum(r["answer"]=="propose" and r["hold"]=="1 0 0 1 2" for r in same)))
    return rows


def main():
    start=ct.stamp()
    b=board()
    manifest=read(RUN/"frozen_manifest.json")
    files,lib=verify_plan(manifest,b)
    require(Path(read(RUN/"shared_balance.json")["path"]).resolve()==
            ROOT/"runs/parallel/socialtom_b21_p20/balance.json","wrong owner")
    games,moves,parts,histories,replies,diagnostics=collect(manifest,b)
    require(len(games)==60,"grid")
    counts=Counter(r["status"] for r in games)
    summary,freq,paths=distribution(games)
    openings=opening_stats(summary,games,replies)
    comparisons,details=pair_rows(games)
    coverage=costs(games,parts)
    info=dict(start=start,end=ct.stamp(),model=manifest["model"],manifest_sha256=ct.sha(RUN/"frozen_manifest.json"),
              files=files,library=lib,statuses=dict(counts),valid=counts["valid"],**diagnostics)
    lengths=defaultdict(set)
    for g in games:
        if g["status"]=="valid":
            lengths[g["arm"],g["opponent"]].add(g["first_input"])
    info["lengths"]="，".join(f"{arm}/{opp} "+"/".join(map(str,sorted(values)))
                              for (arm,opp),values in sorted(lengths.items())) or "暂缺"
    key=["opponent","arm","repeat"]
    for name,data,header in (("games",games,key),("moves",moves,key+["step"]),("attempts",parts,key+["attempt"]),
                             ("coverage",coverage,key[:2]),("summary",summary,key[:2]+["n"]),
                             ("frequencies",freq,key[:2]+["variable","value"]),("paths",paths,key[:2]+["first_hold"]),
                             ("replies_00112",replies,key+["step","answer"]),("openings",openings,key[:2]+["n"]),
                             ("histories",histories,["opponent","prefix","n"]),
                             ("comparisons",comparisons,["opponent","contrast","scope"]),
                             ("pairs",details,["opponent","contrast","left","right"])):
        write(HERE/(name+".csv"),data,header)
    (HERE/"audit.json").write_text(json.dumps(info,indent=2)+"\n",encoding="utf8")
    (HERE/"RESULTS.md").write_text(report(info,summary,freq,openings,comparisons,coverage,histories),encoding="utf8")
    print("P20",info["end"],dict(counts),diagnostics["requests"],"requests")


if __name__=="__main__":
    main()
