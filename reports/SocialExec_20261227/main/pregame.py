"""A single extra round of model edits informed only by earlier screening games."""
import argparse
import ast
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from statistics import fmean

from socialrsi.experiments.socialexec_main import author, batch, budget, episode, native, selection
from socialrsi.experiments.socialexec_main.policy import validate, PolicyFailure
from socialrsi.experiments.socialexec_loop import gateway
from socialrsi.experiments.socialexec_study.statistics import clustered
from socialrsi.workspace.policy_file import PolicyFile, decode
from .audit import export, require, sha, dump

ROOT = budget.ROOT/"pregame"
LABELS = "ABC"
REQUEST = """
你正在复查一个可运行的初始工作区。screen 是开发对局的汇总，examples 是低分对局中的本方可见片段。
它们仅用于发现可能重复出现的问题，不能照抄局面、记住样例或推测对手身份。
从目标出发找出最影响长期收益的一处遗漏或简化，考虑行动会如何改变后续机会。自行决定如何改进一项可以跨局复用的计算。
只修改 rules.py，原有自测和 check_candidate 保持不变，不能改变接口或绕过检查。不要硬编码任何样例。
仅返回一条 JSON 文件操作 {"tool":"Edit","edits":[{"old_string":"原文件中的唯一完整片段","new_string":"替换内容"}]}。
可以在该操作中提交数个依次生效的局部替换。保留原文件空格和换行，修改后文件不超过 24000 字节。"""


def packet(game):
    files = batch.selected(game)
    screen = json.loads((native.OUT/"screen"/(game+".json")).read_bytes())
    runs = []
    for key,row in native.screen().items():
        if row["benchmark"]!=game:
            continue
        rec = json.loads((budget.ROOT/"screen"/game/screen["winner"]/(key+".json")).read_bytes())
        require(rec["initial"]==sha(dump(files)) and rec["pair"]==row["pair_key"]
                and rec["score"]==screen["scores"][screen["winner"]][key],"wrong development trajectory")
        runs.append((row,rec))
    require(len(runs)==12,"development set size")
    runs.sort(key=lambda pair:pair[1]["score"])
    report = [dict(score=r["score"],turns=len(r["turns"]),fallback=sum(t["proposal"]["fallback"] for t in r["turns"]))
              for _,r in runs]
    case,low = next((row,r) for row,r in runs if r["turns"])
    seat,steps = case["evaluated_seat"],low["turns"]
    examples = []
    with native.opening(case) as (env,state):
        for i,t in enumerate(steps):
            obs = native.prompt.observation(env,state,seat,i+1)
            require(sha(dump(obs))==t["visible_sha"],"screen input drift")
            if i in {0,len(steps)//2,len(steps)-1}:
                examples.append(dict(view=obs["state"],chosen=t["move"],feedback=t["feedback"]))
            native.games.advance(env,state,seat,t["move"])
    base = {**author.docs(game),**files,"screen":report,"examples":examples}
    while True:
        try:
            request(base,game,"x"*350)
            return base
        except RuntimeError:
            if len(examples)<=1:
                raise
            examples.pop()


def request(base, game, issue):
    msg = author.messages(author.policy_api(game)+REQUEST,{**base,"issue":issue})
    gateway.wire(msg,budget.TRIAL,byte_limit=budget.INPUT_BYTES)
    return msg


def guard(src):
    cls = ast.parse(src).body[0]
    return ast.dump(next(n for n in cls.body if isinstance(n,ast.FunctionDef) and n.name=="check_candidate"))


def edit(game,label,base,ask,store,task):
    path = ROOT/"candidates"/game/(label+".json")
    if task=="play" and path.exists():
        return
    key = f"pregame/{game}/{label}"
    frames = json.loads((budget.ROOT/"probes"/(game+".json")).read_bytes())
    original = base["rules.py"]
    report = dict(game=game,label=label,calls=[],valid=False)
    issue = None
    for i in range(1 if task=="smoke" else 2):
        msg = request(base,game,issue)
        if task=="smoke":
            h = "class Rules(Program):"
            raw = dump(dict(tool="Edit",edits=[dict(old_string=h,new_string=h+"  # test")]))
        else:
            raw = ask(key,i,msg)
        report["calls"].append(dict(input=sha(dump(msg)),reply=sha(raw)))
        try:
            obj = decode(raw)
            if obj.get("tool")!="Edit":
                raise ValueError("Use a single Edit operation.")
            file = PolicyFile(original,limit=24000)
            if not file.apply(obj)["changed"]:
                raise ValueError("No change.")
            files = {"rules.py":file.source,"tests.py":base["tests.py"]}
            validate(files)
            if guard(original)!=guard(file.source):
                raise ValueError("The conflict check must remain unchanged.")
            result = selection.test(game,files,frames)
            if not result["valid"]:
                raise ValueError(result.get("issue","failed policy checks"))
            report.update(valid=True,files=files,digest=sha(dump(files)),test=result)
            break
        except (SyntaxError,ValueError,KeyError,TypeError,AttributeError,RecursionError,RuntimeError) as e:
            if isinstance(e, RuntimeError) and "guest unavailable" in str(e):
                raise
            issue = (str(e)+" Retry from the unchanged original file.")[:250]
            report["calls"][-1]["error"] = sha(issue)
    if task=="smoke":
        require(report["valid"],"invalid mock "+str(issue))
    elif task=="verify":
        require(json.loads(path.read_bytes())==report,"author replay changed")
    else:
        native.save(path,report)
        store(key,"pregame/"+game,dict(digest=sha(dump(report))))


def run(task,route,workers):
    bases = {g:packet(g) for g in native.TASKS}
    with budget.requests(route) as (ask,store,_), ThreadPoolExecutor(workers) as pool:
        jobs = [pool.submit(edit,g,k,bases[g],ask,store,task) for k in ("A" if task=="smoke" else LABELS)
                for g in native.TASKS]
        for n,f in enumerate(as_completed(jobs),1):
            f.result()
            print(task,n,len(jobs),flush=True)


def simulate(pool,group,tag,files,cases,verify):
    def play(key):
        row = cases[key]
        path = ROOT/group/row["benchmark"]/tag/(key+".json")
        if verify or not path.exists():
            try:
                rec = episode.run(row,files)
            except PolicyFailure:
                rec = dict(pair=row["pair_key"],initial=sha(dump(files)),score=None)
            if verify:
                require(json.loads(path.read_bytes())==rec,"policy replay drift "+key)
            else:
                native.save(path,rec)
        r = json.loads(path.read_bytes())
        require(r["initial"]==sha(dump(files)) and r["pair"]==row["pair_key"],"different screening policy")
        return key,r["score"]
    return dict(pool.map(play,cases))


def evaluate(workers,verify):
    screening,development,summary = [],[],[]
    with ThreadPoolExecutor(workers) as pool:
        for game in native.TASKS:
            original = json.loads((native.OUT/"screen"/(game+".json")).read_bytes())
            samples = {k:v for k,v in native.screen().items() if v["benchmark"]==game}
            best,tag,winning = original["means"][original["winner"]],None,None
            for label in LABELS:
                report = json.loads((ROOT/"candidates"/game/(label+".json")).read_bytes())
                scores = simulate(pool,"screen",label,report["files"],samples,verify) if report["valid"] else {}
                avg = fmean(scores.values()) if len(scores)==12 and None not in scores.values() else None
                screening.append(dict(game=game,label=label,requests=len(report["calls"]),valid=report["valid"],
                    scored=sum(x is not None for x in scores.values()),reference=original["means"][original["winner"]],
                    score=avg,digest=report.get("digest")))
                if avg is not None and avg>best:
                    best,tag,winning = avg,label,report["files"]
                print(game,label,avg,flush=True)
            if not winning:
                summary.append(dict(game=game,winner="unchanged",screen=best))
                continue
            targets = {k:v for k,v in batch.conditions().items() if v["benchmark"]==game}
            values = simulate(pool,"games",tag,winning,targets,verify)
            pairs = []
            for k,x in values.items():
                direct = json.loads((budget.ROOT/"episodes/program"/(k+".json")).read_bytes())["record"]
                require(direct["pair"]==targets[k]["pair_key"] and direct["opening"]==targets[k]["opening_sha256"],
                        "comparison drift")
                delta = x-direct["score"] if x is not None else None
                if x is not None:
                    pairs.append((direct["opening"],delta))
                development.append(dict(key=k,game=game,label=tag,program=direct["score"],revised=x,delta=delta))
            stats = clustered(pairs)
            low,high = stats["bootstrap95"] or [None,None]
            summary.append(dict(game=game,winner=tag,screen=best,conditions=len(values),scored=len(pairs),
                                openings=stats["openings"],delta=stats["mean"],low95=low,high95=high))
            for name,src in winning.items():
                native.save(native.OUT/"revised"/game/name,src)
    export("pregame_screen.csv",screening)
    export("pregame.csv",summary)
    if development:
        export("pregame_games.csv",development)
    print(summary)


if __name__=="__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task",choices=("smoke","play","verify","score"))
    parser.add_argument("--route",choices=budget.ROUTES)
    parser.add_argument("--workers",type=int,choices=range(1,10),default=2)
    args = parser.parse_args()
    require((args.task=="play")==bool(args.route),"only play uses a paid route")
    if args.task!="score":
        run(args.task,args.route,args.workers)
    if args.task in ("verify","score"):
        evaluate(args.workers,args.task=="verify")
