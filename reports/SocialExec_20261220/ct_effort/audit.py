"""P18. Read frozen CT plans, terminal events and physical receipts. No experiment imports."""
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from itertools import product
import json
from math import isclose
from pathlib import Path
from statistics import fmean, median
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
LIVE = ROOT / "runs/overnight/socialexec_20261220/ct_effort_live"
sys.path[:0] = [str(HERE.parent), str(ROOT / "src")]
from compare_runs import (TOKENS, game_stats, loop_costs, read_jsonl, require,
                          validate, write_csv)

LEVELS = ("low", "none")
ARMS = ("S0", "S4")
GROUPS = tuple(f"{a}/{s}" for s in LEVELS for a in ARMS)
DIRS = {s: ROOT / f"runs/ct/ct_s04_{s}_screen_p18" for s in LEVELS}
PRIOR = ROOT / "runs/ct/ct_as01234_screen_p4/frozen_manifest.json"
PARTNERS = ("ToM0", "ToM1")
SEATS = ("P0", "P1")
KEYS = ("board", "seat", "opponent")
# Coefficients follow GROUPS, so the interaction is none's workspace increment minus low's.
EFFECTS = {"S4-S0/low": (-1,1,0,0), "S4-S0/none": (0,0,-1,1),
           "none-low/S0": (-1,0,1,0), "none-low/S4": (0,-1,0,1),
           "interaction": (1,-1,-1,1)}
GAMES = ("score", "gain", "actions", "other_score", "other_gain", "joint_score",
         "deal", "withdrawn", "timeout", "long_game", "own_accept", "own_withdraw",
         "own_proposals", "own_repeats", "own_adjacent_repeats", "own_streak3", "own_any_repeat",
         "other_proposals", "other_repeats", "other_adjacent_repeats", "other_streak3")
COSTS = ("decisions", "model_calls", "extra_calls", "tool_calls", "bash_calls", "bash_s", "any_bash",
         "auto_decisions", "policy_installs", "policy_replays", "repairs", "elapsed_s",
         *TOKENS, "positive_reasoning", "extra_input_tokens", "extra_output_tokens", "w4", "w5")
METRICS = GAMES + COSTS
JOURNAL = ("requests", "success", "failed", "accepted_failed", "unknown", "unpriced",
           "positive_reasoning", "reported_reasoning", *TOKENS, "w4", "w5")


def read(path):
    return json.loads(path.read_bytes())


def stamp():
    return datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds")


def sha(path):
    return sha256(path.read_bytes()).hexdigest()


def check_plans(low, none, prior):
    baseline = {t["record_key"]: t for t in prior["tasks"] if t["arm_alias"] in ARMS}
    require(len(baseline) == 48 and prior["split"] == "screen", "P4 screen reference")
    for m, s in zip((low, none), LEVELS):
        tasks, labels = validate(m, {})
        require(m["effort"] == s and set(labels.values()) == set(ARMS) and m["run_mode"] == "screen_live",
                "effort / labels / run mode")
        require(set(baseline) == tasks.keys() and m["paired_units"] == 24 and m["benchmark"] == "ct",
                "P18 differs from the declared CT grid")
        for name in ("model", "protocol_version", "budget", "docker_image_id", "upstream", "split"):
            require(m[name] == prior[name], "P4 comparison field " + name)
        require(m["docker_image_id"] and "deepseek" in m["model"].lower()
                and m["transport_streaming"] and m["transport_retry_stream_disconnect"], "runtime settings")
        require(m["budget"]["max_tokens_per_call"] == 32768 and m["budget"]["max_model_calls_per_turn"] == 9
                and m["budget"]["max_tool_calls_per_turn"] == 8, "budget")
        require(m["workspace_effort"]["socialexec_trial_policy"] ==
                {"initial":"configured","after_tool":"configured"}, "workspace call settings")
        require(len({x["response_cue"] for x in m["method_notes"].values()}) == 1, "different common cue")
        for k, task in tasks.items():
            require(task == dict(baseline[k], reasoning_effort=s) and not task["smoke_probe_bash"],
                    "P4 task, opening or seed mismatch")
    require(none == dict(low,effort="none",tasks=[dict(t,reasoning_effort="none") for t in low["tasks"]]),
            "additional differences between frozen runs")
    boards = sorted({t["item_id"] for t in low["tasks"]})
    cells = {(t["item_id"],t["evaluated_seat"],t["other_roles"],t["arm_alias"]) for t in low["tasks"]}
    require(len(boards)==6 and cells==set(product(boards,SEATS,PARTNERS,ARMS)), "incomplete conditions")
    return boards


def check_sources(m):
    hashes = m["hashes"]
    client = "src/socialrsi/adapters/models/tool_chat.py"
    require({client, "src/socialrsi/adapters/benchmarks/ct/adapter.py",
             "src/socialrsi/runtime/accounting.py"} <= hashes.keys(), "incomplete hashes")
    for name, digest in hashes.items():
        path = (LIVE/name).resolve()
        require(path.is_relative_to(LIVE) and sha(path)==digest, "source mismatch " + name)
    code = (LIVE/client).read_text(encoding="utf8")
    require('reasoning_effort == "none" and "deepseek" in model.lower()' in code
            and '"thinking": {"type": "disabled"}' in code
            and 'wire["reasoning_effort"] = reasoning_effort' in code, "effort dispatch mapping")
    lib = LIVE/"src/socialrsi/workspace"
    library = m["shell_workspaces"]["socialexec_trial_policy"]["library_sha256"]
    for name, digest in library.items():
        path = lib/Path(name).name if name in ("w/components.py","w/coverage.py") else lib/"shell_lib"/name
        require(path.resolve().is_relative_to(lib) and
                sha256(path.read_bytes().replace(b"\r\n",b"\n")).hexdigest()==digest,"library mismatch " + name)
    return len(hashes),len(library)


def behavior(events,seat):
    *actions,end = events
    require(len(actions)==end["actions_count"] and 1<=len(actions)<=100, "length")
    deal, left, cap = (int(end[k]) for k in ("agreement_reached","withdrew","timed_out_100"))
    require(deal+left+cap==1 and actions[-1]["outcome"]==("accept" if deal else "withdraw" if left else "propose")
            and (not cap or len(actions)==100), "termination")
    state = {name:Counter() for name in ("own","other")}
    last,streak = {},Counter()
    details = []
    out = dict(timeout=cap,long_game=int(len(actions)>=20),
               own_accept=deal*int(actions[-1]["player"]==seat),
               own_withdraw=left*int(actions[-1]["player"]==seat))
    for j,a in enumerate(actions):
        require(a["player"]==SEATS[j%2] and (j==len(actions)-1 or a["outcome"]=="propose"),"actor sequence")
        who = "own" if a["player"]==seat else "other"
        vec = tuple(a["offer_for_actor"])
        require(len(vec)==5 and all(type(x) is int and x>=0 for x in vec), "offer vector")
        repeated = consecutive = 0
        if a["outcome"]=="propose":
            repeated = int(state[who][vec]>0)
            consecutive = int(last.get(who)==vec)
            streak[who] = (streak[who]+1) if consecutive else 1
            state[who][vec]+=1
            last[who]=vec
        details.append(dict(step=j+1,side=who,outcome=a["outcome"],chips=" ".join(map(str,vec)),
                            repeated=repeated,adjacent=consecutive,
                            streak=streak[who] if a["outcome"]=="propose" else 0))
    for who in state:
        mine = [x for x in details if x["side"]==who and x["outcome"]=="propose"]
        out.update({who+"_proposals":len(mine),who+"_repeats":sum(x["repeated"] for x in mine),
                    who+"_adjacent_repeats":sum(x["adjacent"] for x in mine),
                    who+"_streak3":int(any(x["streak"]>=3 for x in mine))})
    out["own_any_repeat"]=int(bool(out["own_repeats"]))
    return out,details


def weighted(row):
    return {f"w{w}":row["input_tokens"]+w*row["output_tokens"] for w in (4,5)}


def receipt_counts(qs):
    us = [q.get("usage") or {} for q in qs]
    for u in us:
        require(all(u.get(k) is None or (type(u[k]) is int and u[k]>=0) for k in TOKENS), "receipt usage")
        require(u.get("output_tokens") is None or (u.get("reasoning_tokens") or 0)<=u["output_tokens"],
                "reasoning exceeds output")
    tokens = {k:sum(u.get(k) or 0 for u in us) for k in TOKENS}
    return dict(requests=len(qs),success=sum(q["ok"] for q in qs),failed=sum(not q["ok"] for q in qs),
                accepted_failed=sum(not q["ok"] and 200<=(q.get("status_code") or 0)<300 for q in qs),
                unknown=sum(u.get("input_tokens") is None or u.get("output_tokens") is None for u in us),
                unpriced=sum(q.get("cost_usd") is None for q in qs),
                positive_reasoning=sum((u.get("reasoning_tokens") or 0)>0 for u in us),
                reported_reasoning=sum(u.get("reasoning_tokens") is not None for u in us), **tokens,**weighted(tokens))


def signature(row):
    return tuple(row.get(k) for k in TOKENS)


def verify_calls(turns,level,budget):
    calls = []
    for i,turn in enumerate(turns,1):
        b=turn["budget"]
        require(b["protocol_version"]==budget["protocol_version"] and b["tool_calls"]<=budget["max_tool_calls_per_turn"]
                and b["model_calls"]<=budget["max_model_calls_per_turn"],"turn budget")
        for j,c in enumerate(turn["call_records"],1):
            require(c["requested_effort"]==level and c["requested_max_tokens"]==budget["max_tokens_per_call"],
                    "requested effort or max tokens")
            require(c["input_tokens"]>0 and 0<=c["reasoning_tokens"]<=c["output_tokens"], "call usage")
            calls.append(dict(turn=i,call=j,stage=c["stage"],effort=level,
                              **{k:c[k] for k in TOKENS}))
    return calls


def match_attempt(attempts,calls):
    wanted = list(map(signature,calls))
    matches = [key for key,qs in attempts.items()
               if [signature(q.get("usage") or {}) for q in qs if q["ok"]]==wanted]
    require(len(matches)==1 and wanted,"no unique physical attempt matches the terminal")
    return matches[0]


def inspect_game(d,task,e,attempts,budget):
    require(all(e.get(k)==v for k,v in task.items()),"frozen episode mismatch")
    path=(d/e["trace"]).resolve()
    require(path.is_relative_to(d.resolve()),"trace path")
    tr=read(path)
    require(all(tr[k]==task[k] for k in ("record_key","pair_key","arm","arm_alias","benchmark","run_mode")),
            "trace identity")
    meta=tr["metadata"]
    seat=task["evaluated_seat"]
    require((meta["board_id"],meta["evaluated_seat"],meta["opponent_type"])==
            (task["item_id"],seat,task["other_roles"]),"CT metadata")
    calls=verify_calls(tr["turns"],task["reasoning_effort"],budget)
    costs,_=loop_costs(e,tr["turns"])
    require(e["elapsed_s"]>=0,"time")
    aid=match_attempt(attempts,calls)
    details=dict(**costs,elapsed_s=e["elapsed_s"],**weighted(costs),any_bash=int(bool(costs["bash_calls"])),
                 positive_reasoning=sum(c["reasoning_tokens"]>0 for c in calls),
                 termination=e["termination_reason"])
    require(isclose(details["model_calls"],len(calls)),"call count")
    end=tr["events"][-1]
    require(end["kind"]=="ct_terminal" and bool(end["parse_failed"])==bool(e["parse_failed"]),"terminal")
    if e["parse_failed"]:
        return dict(**details,status="parse_failed"),[],calls,aid
    result,_=game_stats("ct",seat,tr)
    stats,moves=behavior(tr["events"],seat)
    require(result["score"]==tr["score_raw"]["primary_score"]==e["primary_score"],"personal score")
    require(sum(1 for mv in moves if mv["side"]=="own")==costs["decisions"]==e["effective_decisions"],
            "decision count")
    require(details["termination"]==("deal_accepted" if result["deal"] else "withdrawn" if result["withdrawn"]
                                      else "max_actions_100"),"end type")
    gain=end["evaluated_final_utility"]-meta["evaluated_initial_utility"]
    other_gain=end["opponent_final_utility"]-meta["opponent_initial_utility"]
    other_score=other_gain-result["actions"]
    joint=other_score+result["score"]
    require(other_score==e["auxiliary_metrics"]["opponent_net_delta"] and
            joint==e["auxiliary_metrics"]["joint_net_delta"],"opponent score")
    require(result["deal"] or (gain==other_gain==0),"non-deal utility")
    return dict(**details,**result,**stats,other_score=other_score,joint_score=joint,gain=gain,
                other_gain=other_gain,status="valid"),moves,calls,aid


def phase(state,order,closed,ix):
    if closed is not None:
        k=order.index(closed)
        return "terminal" if ix==k else "superseded" if ix<k else "after_terminal"
    if state in ("missing","error"):
        return "open" if ix==len(order)-1 else "superseded"
    return "unverified"


def physical_parts(base,attempts,state,closed):
    records=[]
    order=list(attempts)
    for j,(aid,qs) in enumerate(attempts.items()):
        for ok in (True,False):
            subset=[q for q in qs if q["ok"]==ok]
            if subset:
                records.append(dict(**base,attempt=j+1,phase=phase(state,order,closed,j),
                                    transport="success" if ok else "failure",**receipt_counts(subset)))
    return records


def inspect_run(level,d,m,ids,rids):
    tasks={t["record_key"]:t for t in m["tasks"]}
    results=defaultdict(list)
    faults=Counter()
    progress=read(d/"progress.json")
    for e in read_jsonl(d/"episodes.jsonl"):
        k=e["record_key"]
        require(k in tasks,"foreign episode")
        if e.get("error") is not None:
            faults[k]+=1
        else:
            results[k].append(e)
    errors=list(read_jsonl(d/"attempt_errors.jsonl"))
    attempts=defaultdict(lambda:defaultdict(list))
    qs=list(read_jsonl(d/"requests.jsonl"))
    for q in qs:
        k=q["record_key"]
        aid=q["attempt_id"]
        require(k in tasks and aid and q["role"]=="evaluated" and q["evaluated_model"]==m["model"]
                and q["model"]==m["model"],"physical request identity")
        require(ids.setdefault(aid,(level,k))==(level,k),"attempt ID reused")
        if q.get("request_id"):
            rids[q["request_id"]]+=1
        attempts[k][aid].append(q)
    receipt=receipt_counts(qs)
    require(progress["total"]==len(tasks) and progress["completed"]<=len(results),"progress ahead of episodes")
    require(progress["state"]!="completed" or len(results)==len(tasks),"premature completion")
    for field in ("requests",*TOKENS):
        require(receipt[field]>=(progress["usage"].get(field) or 0),"progress ahead of ledger")
    games,moves,calls,physical=[],[],[],[]
    for k,t in tasks.items():
        tag=dict(board=t["item_id"],seat=t["evaluated_seat"],opponent=t["other_roles"],
                 group=t["arm_alias"]+"/"+level)
        rec=results[k]
        scopes=attempts[k]
        aid=None
        mv=[]
        cc=[]
        if len(rec)==1:
            try:
                metrics,mv,cc,aid=inspect_game(d,t,rec[0],scopes,m["budget"])
            except (KeyError,ValueError,TypeError,IndexError,AttributeError,OSError) as exc:
                reason=str(exc) if type(exc) is ValueError and len(str(exc))<65 else type(exc).__name__
                metrics=dict(status="invalid",issue=reason)
        else:
            metrics=dict(status="duplicate" if rec else "error" if faults[k] else "missing")
        parts=physical_parts(tag,scopes,metrics["status"],aid)
        physical.extend(parts)
        game=dict(**tag,**metrics,error_rows=faults[k],attempts=len(scopes),
                  **{"physical_"+k:sum(p[k] for p in parts) for k in JOURNAL})
        games.append(game)
        moves.extend(dict(**tag,**x) for x in mv)
        calls.extend(dict(**tag,**x) for x in cc)
    for k in JOURNAL:
        require(receipt[k]==sum(x[k] for x in physical),"ledger partition "+k)
    return (games,moves,calls,physical,
            dict(effort=level,state=progress["state"],started_at=progress["started_at"],
                 completed_progress=progress["completed"],attempt_errors=len(errors),
                 episode_errors=sum(faults.values()),**receipt))


def key(row):
    return tuple(row[k] for k in KEYS)


def intersect(games):
    table=defaultdict(dict)
    for g in games:
        require(g["group"] in GROUPS and g["group"] not in table[key(g)],"duplicate or unplanned game")
        table[key(g)][g["group"]]=g
    require(all(t.keys()==set(GROUPS) for t in table.values()),"incomplete grid")
    return {k:t for k,t in table.items() if all(r["status"]=="valid" for r in t.values())}


def means(rows,fields):
    return {k:fmean(r[k] for r in rows) for k in fields}


def sums(rows,fields):
    return {k:sum(r[k] for r in rows) for k in fields}


def differences(pairs):
    result=[]
    for condition,group in sorted(pairs.items()):
        for name,w in EFFECTS.items():
            delta={m:sum(s*group[a][m] for s,a in zip(w,GROUPS)) for m in METRICS}
            require(delta["score"]==delta["gain"]-delta["actions"],"gain decomposition")
            result.append(dict(**dict(zip(KEYS,condition)),contrast=name,**delta))
    return result


def tally(rows):
    scores=[r["score"] for r in rows]
    return dict(n=len(scores),wins=sum(d>0 for d in scores),ties=scores.count(0),
                losses=sum(d<0 for d in scores),median=median(scores),**means(rows,METRICS))


def aggregate(pairs):
    diffs=differences(pairs)
    arms,contrasts,leave=[],[],[]
    for label in ("ALL",*PARTNERS,*SEATS):
        subset={k:v for k,v in pairs.items() if label=="ALL" or label in k[1:]}
        if not subset:
            continue
        boards=sorted({k[0] for k in subset})
        for a in GROUPS:
            group=[v[a] for v in subset.values()]
            arms.append(dict(stratum=label,group=a,n=len(group),boards=len(boards),**means(group,METRICS)))
        for name,w in EFFECTS.items():
            sample=[r for r in diffs if r["contrast"]==name and key(r) in subset]
            record=dict(stratum=label,contrast=name,boards=len(boards),**tally(sample))
            if name!="interaction":
                top=GROUPS[w.index(1)]
                base=GROUPS[w.index(-1)]
                for f in ("w4","w5"):
                    denominator=sum(v[base][f] for v in subset.values())
                    record["ratio_"+f]=sum(v[top][f] for v in subset.values())/denominator if denominator else None
            if len(boards)>1:
                trims=[]
                for board in boards:
                    trimmed=tally([r for r in sample if r["board"]!=board])
                    leave.append(dict(stratum=label,contrast=name,removed=board,**trimmed))
                    trims.append(trimmed["score"])
                record.update(drop_min=min(trims),drop_max=max(trims))
            contrasts.append(record)
    return diffs,arms,contrasts,leave


def accounting(games,physical,pairs):
    status={(key(g),g["group"]):g["status"] for g in games}
    coverage=[]
    ledger=defaultdict(list)
    for r in physical:
        state=status[key(r),r["group"]]
        cohort="matched" if key(r) in pairs else "valid_unmatched" if state=="valid" else state
        r.update(cohort=cohort)
        ledger[r["group"],cohort,r["phase"],r["transport"]].append(r)
    for a in GROUPS:
        group=[g for g in games if g["group"]==a]
        t=Counter(g["status"] for g in group)
        p=[r for r in physical if r["group"]==a]
        excluded=[r for r in p if r["cohort"]!="matched" or r["phase"]!="terminal"
                  or r["transport"]!="success"]
        matched=[v[a] for v in pairs.values()]
        for f in (*TOKENS,"w4","w5"):
            require(sum(r[f] for r in p)==sum(r[f] for r in excluded)+sum(g[f] for g in matched),
                    "common logical + excluded physical usage")
        require(sum(r["requests"] for r in p)==sum(r["requests"] for r in excluded)+
                sum(g["model_calls"] for g in matched),"request count partition")
        coverage.append(dict(group=a,planned=len(group),valid=t["valid"],matched=len(pairs),
                             valid_unmatched=t["valid"]-len(pairs),parse_failed=t["parse_failed"],
                             missing=t["missing"],error=t["error"],duplicate=t["duplicate"],invalid=t["invalid"],
                             **sums(p,JOURNAL),**{"excluded_"+k:v for k,v in sums(excluded,JOURNAL).items()}))
    return coverage,[dict(group=a,cohort=b,phase=c,transport=d,**sums(rs,JOURNAL))
                     for (a,b,c,d),rs in sorted(ledger.items())]


def flags(games):
    out=[]
    for row in games:
        notes=[]
        if row["status"]=="valid":
            for f in ("timeout","long_game","own_repeats","other_repeats","own_streak3","other_streak3"):
                if row[f]:
                    notes.append(f)
        elif row["status"]!="missing":
            notes.append(row["status"])
        elif row["physical_requests"]>=10:
            notes.append("pending_10plus_receipts")
        if row["attempts"]>1:
            notes.append("multiple_attempts")
        if row["physical_failed"]:
            notes.append("failed_receipt")
        if row["physical_unknown"]:
            notes.append("missing_usage")
        if notes:
            out.append(dict(flag=" ".join(notes),**row))
    return out


def table(header,rows):
    def show(v):
        if v is None:
            return "—"
        if isinstance(v,float):
            return f"{v:,.2f}"
        if isinstance(v,int):
            return f"{v:,}"
        return str(v)
    def line(vs):
        return "| "+" | ".join(map(show,vs))+" |"
    return "\n".join([line(header),line(["---"]*len(header)),*(line(r) for r in rows)])


def cols(r,names):
    return [r.get(k) for k in names.split()]


def render(audit,coverage,arms,contrasts,exceptions):
    n=audit["common"]
    nboards=audit["boards_matched"]
    model=audit["model"]
    runs=audit["runs"]
    incomplete="全配齐" if n==24 else "部分配齐，仅描述当前交集"
    cost=sums(coverage,JOURNAL)
    abnormal=sum(c["invalid"]+c["duplicate"]+c["error"]+c["parse_failed"] for c in coverage)
    lines=["# P18 CT 整局对照", "",
           f"北京时间 {audit['start']} 至 {audit['end']}。四组均可计分的条件 **{n}/24**，涉及 {nboards}/6 块棋盘。"
           f"共 {sum(c['valid'] for c in coverage)} 个有效终局，{abnormal} 个异常，"
           f"{sum(c['missing'] for c in coverage)} 个未落盘终局。"]
    if n<24:
        lines.append("**尚未全配齐。** 短局和较早派发的条件可能先完成，当前交集不代表整批结果。")
    lines+=["",f"核对通过。两份冻结清单除思考设置外一致。模型为 `{model}`，与 P4 交叉核对 48 个开局任务。"
            f"运行副本核对 {audit['files']} 个源码及资源文件、{audit['library']} 个工作区文件。"
            f"每次调用最多 {audit['max_tokens']:,} 个输出 token，每回合最多 {audit['max_calls']} 次模型调用，"
            f"{audit['max_tools']} 次工具调用。两份进度记录所示启动时间相差 {audit['start_gap_s']:.2f} 秒。","",
            "## 分母和调用信号","",
            table(["组","有效","共同","有效未配齐","缺终局","解析失败","其他异常","请求","失败","用量未知","推理正数"],
                  [[r["group"],r["valid"],r["matched"],r["valid_unmatched"],r["missing"],r["parse_failed"],
                    r["error"]+r["duplicate"]+r["invalid"],r["requests"],r["failed"],r["unknown"],r["positive_reasoning"]]
                   for r in coverage]),"",
            f"核对 {audit['verified_calls']:,} 次已有轨迹的调用设置。按物理回执计，"
            + "，".join(f"{r['effort']} 非零推理 {r['positive_reasoning']}/{r['requests']}" for r in runs)
            +"。客户端将 none 映射为关闭思考，low 明确传参。归一化用量缺推理字段时可能记为零，"
             "零值不能单独证明后端执行路径。",""]
    if n:
        all_arms=[r for r in arms if r["stratum"]=="ALL"]
        all_effects=[r for r in contrasts if r["stratum"]=="ALL"]
        lines += [f"## {incomplete}，每组 {n} 局","",
            table(["组","个人净分","原始增益","总步数","对手净分","成交率","退出率","上限率","本座报价","重复报价","有重复局比例","连续三次同价率"],
                  [cols(r,"group score gain actions other_score deal withdrawn timeout own_proposals own_repeats own_any_repeat own_streak3")
                   for r in all_arms]),"",
            table(["组","决策","模型调用","续调","Bash","有 Bash 局比例","自动动作","输入","输出","其中推理","4 倍","5 倍","秒"],
                  [cols(r,"group decisions model_calls extra_calls bash_calls any_bash auto_decisions input_tokens output_tokens reasoning_tokens w4 w5 elapsed_s")
                   for r in all_arms]),"",
            "各列是共同条件每局均值。比例取 0 至 1，个人净分等于原始效用增益减双方总步数。时长含并发及工具等待。","",
            "## 配对差值","",
            "S4−S0 为各设置内的工作区差值，none−low 为同臂切换设置的差值。interaction 等于 none 的 S4−S0 再减 low 的 S4−S0。"
            "胜平负只看个人净分差的正负，移除范围按每次移除一整块已有棋盘计算。","",
            table(["比较","净分差","中位差","胜/平/负","移除一盘范围","原始增益差","步数差","对手净分差","成交率差","重复次数差"],
                  [[r["contrast"],r["score"],r["median"],f"{r['wins']}/{r['ties']}/{r['losses']}",
                    f"{r['drop_min']:.2f} 至 {r['drop_max']:.2f}" if "drop_min" in r else "—",
                    *cols(r,"gain actions other_score deal own_repeats")] for r in all_effects]),"",
            table(["比较","调用差","输入差","输出差","推理差","4 倍差","5 倍差","4 倍比","5 倍比","秒差"],
                  [cols(r,"contrast model_calls input_tokens output_tokens reasoning_tokens w4 w5 ratio_w4 ratio_w5 elapsed_s")
                   for r in all_effects]),"",
            "推理已含在输出内。4 倍、5 倍为输入加相应倍数的输出。比值取左组总量除以右组总量。"
            "交互只报差值。均未折算缓存或实际费用。","",
            "### 按对手分层","",
            table(["对手","比较","条件","棋盘","净分差","胜/平/负","原始增益差","步数差","成交率差","对手净分差"],
                  [[r["stratum"],r["contrast"],r["n"],r["boards"],r["score"],
                    f"{r['wins']}/{r['ties']}/{r['losses']}",*cols(r,"gain actions deal other_score")]
                   for r in contrasts if r["stratum"] in PARTNERS]),""]
    else:
        lines += ["四组共同样本为空，暂不计算差值、比率和胜平负。",""]
    lines+=["## 已发生的请求和排除量","",
            f"共 {cost['requests']:,} 次物理请求，{cost['failed']} 次失败，{cost['accepted_failed']} 次 HTTP 成功后中断，"
            f"{cost['unknown']} 次缺用量，{cost['unpriced']:,} 次缺价格。"
            f"调度尝试错误行 {sum(r['attempt_errors'] for r in runs)} 条，结果错误行 {sum(r['episode_errors'] for r in runs)} 条。","",
            table(["组","全部输入","全部输出","其中推理","排除请求","排除输入","排除输出","其中推理"],
                  [cols(r,"group input_tokens output_tokens reasoning_tokens excluded_requests excluded_input_tokens excluded_output_tokens excluded_reasoning_tokens")
                   for r in coverage]),"",
            "排除量包括未完成、有效但未配齐、无效局，以及共同样本中先前尝试和传输失败。"
            "共同样本的逻辑调用加排除量逐项核回物理账本。未知用量未补估。","",
            "## 需逐局查看","",
            "仅列核验通过的长局、触顶局或任一方出现重复报价的局，含未配齐局，不据此估计发生率。"
            "重复按同一方再次提出完全相同的五色筹码向量计算。长局从 20 个总动作起，触顶以原生超时字段为准。",""]
    attention=[r for r in exceptions if r["status"]=="valid" and
               any(r[f] for f in ("long_game","timeout","own_repeats","other_repeats"))]
    if attention:
        lines.append(table(["棋盘","座位","对手","组","共同","步数","本座重复","对手重复","终止","净分","请求"],
                    [cols(r,"board seat opponent group matched actions own_repeats other_repeats termination score physical_requests")
                     for r in attention]))
    else:
        lines.append("当前已核验终局中没有符合上述条件的局。")
    lines += ["", "[异常及待核记录](flags.csv) · [物理分账](ledger.csv) · [配对明细](differences.csv) · "
              "[逐盘移除](leave_board.csv) · [审计定义](README.md)"]
    return "\n".join(lines)+"\n"


def main():
    start=stamp()
    manifests={s:read(d/"frozen_manifest.json") for s,d in DIRS.items()}
    boards=check_plans(manifests["low"],manifests["none"],read(PRIOR))
    files,lib=check_sources(manifests["low"])
    games,moves,calls,physical,runs=[],[],[],[],[]
    ids,rids={},Counter()
    for level,d in DIRS.items():
        require(Path(read(d/"shared_balance.json")["path"]).resolve()==
                ROOT/"runs/parallel/socialtom_ct_effort_p18/balance.json", "unexpected queue owner")
        g,m,c,p,summary=inspect_run(level,d,manifests[level],ids,rids)
        games.extend(g)
        moves.extend(m)
        calls.extend(c)
        physical.extend(p)
        runs.append(summary)
    pairs=intersect(games)
    require(len(games)==96 and len(pairs)<=24, "condition count")
    for table_rows in (games,moves,calls):
        for r in table_rows:
            r["matched"]=int(key(r) in pairs)
    coverage,ledger=accounting(games,physical,pairs)
    diffs,arms,contrasts,leave=aggregate(pairs)
    exceptions=flags(games)
    budget=manifests["low"]["budget"]
    audit=dict(start=start,end=stamp(),model=manifests["low"]["model"],files=files,library=lib,boards=boards,
               manifest_sha256={s:sha(d/"frozen_manifest.json") for s,d in DIRS.items()},
               max_tokens=budget["max_tokens_per_call"],max_calls=budget["max_model_calls_per_turn"],
               max_tools=budget["max_tool_calls_per_turn"],start_gap_s=abs(runs[0]["started_at"]-runs[1]["started_at"]),
               common=len(pairs),boards_matched=len({k[0] for k in pairs}),verified_calls=len(calls),
               attempts=len(ids),duplicate_receipt_ids=sum(v>1 for v in rids.values()),runs=runs)
    for name,rows,header in (("games",games,[*KEYS,"group","status"]),("moves",moves,[*KEYS,"group","step"]),
                     ("calls",calls,[*KEYS,"group","turn","call"]),("attempts",physical,[*KEYS,"group","attempt"]),
                     ("ledger",ledger,["group","cohort","phase","transport"]),("coverage",coverage,["group"]),
                     ("differences",diffs,[*KEYS,"contrast",*METRICS]),("summary",arms,["stratum","group","n",*METRICS]),
                     ("contrasts",contrasts,["stratum","contrast","n",*METRICS]),
                     ("leave_board",leave,["stratum","contrast","removed","n",*METRICS]),
                     ("flags",exceptions,["flag",*KEYS,"group"])):
        write_csv(HERE/(name+".csv"),rows,header)
    (HERE/"audit.json").write_text(json.dumps(audit,indent=2)+"\n",encoding="utf8")
    (HERE/"RESULTS.md").write_text(render(audit,coverage,arms,contrasts,exceptions),encoding="utf8")
    print("P18",audit["end"],"common",len(pairs),"statuses",dict(Counter(g["status"] for g in games)),
          "requests",sum(r["requests"] for r in runs),"verified calls",len(calls))


if __name__=="__main__":
    main()
