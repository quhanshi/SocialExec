"""Generate candidate policies without evaluator features and screen on disjoint development cases."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from collections import defaultdict
import json,sys
from ..task_initial import generate as g
from ..task_table import generate as orig
from .native import (HAN,HERE,RUN,WORKERS,prompt,plan,decision,verify,dump,sha,require,
                     panel,opening,checked,play,freeze,bundle)

DOCS=("rules.md","schema.json","example.json")
NAMES=("ct","rhs")
TABLES=("A","B","C")
VARIANTS=("brief","pure")
STANDARD = """根据只读规则和你给出的决策说明编写可跨局重用的完整程序。自行决定算法、参数、优先级和不确定时的取舍。不要使用不可见信息。无需外部依赖。
c 是对象，c.view 是本席当前状态字典，c.step 是本席决策序号。c.history 是此前公开事件元组序列，每项 ('event', str(id), visible, {})，visible 是事件字典。
可选 seed(self,opening) 用首个 view 初始化记忆，update(self,memory,event_id,visible) 每遇到一条可见事件返回记忆。每手从头重建 c.memory。两方法都有默认实现。
必须实现 suggest(self,c,rows) 选择并返回一个 row['action']。每个 row 是包含 action 的字典。没有明确首选时可调用全局 choose_fallback(self.fallback,c,remaining)，remaining 为非空可用 rows 子集。实现 fallback(self,c,rows) 只能返回其中一个 row['action']。可增加普通辅助方法。调用流程见 schema。无需实现其他接口。
可用 Python 内置函数、math、Counter、deepcopy。禁止导入、随机数、外部访问、动态执行、setattr 和装饰器。不得修改输入。只定义普通实例方法。tests.py 中 def selftest(policy) 用自造的模拟输入和断言检查合法性、常见决策与边界。不使用真实隐藏信息。模拟 c 可以在 selftest 中定义 class C: pass 后实例化并正常赋值。"""
SHORT="\n尽量控制在60至90行，优先写简单可运行的实现，留足输出空间。无需长注释。"
SCHEMA={
 "ct":dict(space="c.space is a dict containing total_chip_pool and can_accept. Board cells are indices into color_names. Coordinates are [row,column].",
           history="id, player, action, offer_for_actor. The offer is the acting player's holdings.",
           interface="Implement propose(self,c,limit). Return up to limit=32 distinct legal action dictionaries, as a list. For every candidate, one row will be made. suggest must pick an action from these rows. No built-in proposals."),
 "rhs":dict(space='c.space is ({"action":0},{"action":1}) and rows contains one row per action.',
            history="round,my_choice,opponent_choice,my_payoff. Same as c.view['round_history'], already revealed simultaneous rounds only.",
            interface="suggest receives the two rows on every turn. No propose method needed.")
}


def dev():
    cases={}
    test={x["item_id"] for x in panel().values()}
    for j in plan.jobs():
        r=j.data.manifest_entry()
        if r["benchmark"] in NAMES:
            require(r["item_id"] not in test and r['split']=='screen',"evaluation overlap")
            cases[j.scenario]=r
    require(len(cases)==24,"12 development conditions per task")
    return cases


def materials():
    cases=dev()
    for name in NAMES:
        row=next(r for r in cases.values() if r['benchmark']==name)
        with opening(row) as (game,state):
            o=prompt.observation(game,state,row["evaluated_seat"],1)
        rules=prompt.RULES[name].split("p = probability")[0].split(" p =")[0].strip()
        require("stats" not in rules and "hint." not in rules,"policy-specific guidance")
        if name=="ct":
            rules+=' Board indices correspond to color_names. Both private goals are fixed, and only your own goal is visible. Each negotiation action costs both players one point.'
        else:
            rules+=' The other player is unknown. Both actions are revealed after the round.'
        obj={"rules.md":rules,"schema.json":dump(dict(view=sorted(o["state"]),action=decision.MOVE[name],**SCHEMA[name])),
             "example.json":dump(dict(view=o["state"],history=o["history"]))}
        target=HERE/'materials'/name
        target.mkdir(parents=True,exist_ok=True)
        for k,v in obj.items():
            if (target/k).exists():
                require((target/k).read_text(encoding="utf8").strip()==v.strip(),"material drift")
            else:
                (target/k).write_text(v,encoding="utf8")
        print(name,"public materials",list(obj),flush=True)


def docs(name):
    where=HAN if name=="hanabi" else HERE/"materials"/name
    return {k:(where/k).read_text(encoding="utf8") for k in DOCS}


def generate(ask):
    tasks={}
    for name in NAMES:
        msg="\n\n".join(k+" (read only)\n"+v for k,v in docs(name).items())
        tasks[name]=msg
    def table(pair):
        name,letter=pair
        request=orig.messages(orig.TABLE_SYS,tasks[name]+"\n\n任务分解 Skill"+orig.TABLE_TEXT.split('任务分解 Skill')[-1])
        result=ask(f"table/{name}/{letter}",1,3,request)
        orig.parse_table(result)
        return result
    def write(item):
        name,letter,var=item
        system=g.SYSTEM+g.FORMAT["files"]
        user=tasks[name]+"\n\n决策说明\n"+tables[name,letter]+"\n\n"+STANDARD+(SHORT if var=="brief" else "")
        key=f"draft/{name}/{letter}/{var}"
        raw=ask(key,1,3,orig.messages(system,user))
        try:
            files=verify.parse_sources(raw,True)[0]
            report=verify.selftest(files,checked(files))
            ok=report['status']=='passed'
            note=report['error']
        except (RuntimeError, SyntaxError, ValueError,TypeError,KeyError,RecursionError) as e:
            ok=False
            note=type(e).__name__+" "+str(e)[:110]
        freeze(RUN/'checks'/name/(letter+"_"+var+".json"),dict(passed=ok,note=note,answer_hash=sha(raw)))
        print(key,"passed" if ok else "excluded",note,flush=True)
        if ok:
            out=RUN/'candidates'/name/(letter+"_"+var)
            out.mkdir(exist_ok=True,parents=True)
            for k,v in files.items():
                if (out/k).exists():require((out/k).read_text(encoding="utf8")==v.replace("\r\n","\n"),"source drift")
                else:(out/k).write_bytes(v.encode())
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        pairs=[(n,l) for n in NAMES for l in TABLES]
        tables=dict(zip(pairs,pool.map(table,pairs)))
        list(pool.map(write,[(n,l,v) for n,l in pairs for v in VARIANTS]))


def select():
    cases=dev()
    groups={}
    for name in NAMES:
        for letter in TABLES:
            for var in VARIANTS:
                tag=letter+"_"+var
                result=json.loads((RUN/"checks"/name/(tag+".json")).read_bytes())
                if result['passed']:
                    groups[name,tag]=bundle(RUN/"candidates"/name/tag)
    def run(task):
        name,tag,k=task
        f=RUN/"screen"/name/tag/(k+".json")
        if not f.exists():
            try:
                result=play(cases[k],groups[name,tag])
            except RuntimeError as e:
                if not (str(e).startswith("guest:") or str(e)=="invalid committed action"):
                    raise
                result={"score":None,"failure":str(e)[-270:],"initial":sha(groups[name,tag]["rules.py"])}
            freeze(f,result)
        r=json.loads(f.read_bytes())
        require(r["initial"]==sha(groups[name,tag]["rules.py"]),"changed policy")
        return (name,tag), r['score']
    scores=defaultdict(list)
    actions=[(n,t,k) for k,row in cases.items() for n,t in groups if n==row["benchmark"]]
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        for i,f in enumerate(as_completed([pool.submit(run,x) for x in actions]),1):
            tag,score=f.result()
            scores[tag].append(score)
            if i%12==0:print("screen",i,len(actions),flush=True)
    for name in NAMES:
        means={t:sum(v)/12 for (n,t),v in scores.items() if n==name and len(v)==12 and None not in v}
        require(means,"no candidate completed "+name)
        best=min(means,key=lambda t:(-means[t],t))
        target=HERE/'selected'/name
        target.mkdir(exist_ok=True,parents=True)
        freeze(target/'screen.json',dict(selected=best,development_means=means,conditions=[r['pair_key'] for r in cases.values() if r['benchmark']==name]))
        for fn,text in {**docs(name),**groups[name,best]}.items():
            if (target/fn).exists():require((target/fn).read_text(encoding="utf8")==text,"changed selection")
            else:(target/fn).write_bytes(text.encode())
        print("selected",name,best,means,flush=True)


if __name__=='__main__':
    {"materials":materials,"screen":select}[sys.argv[1]]()
