"""Derive an initial workspace from public information. Candidate programs remain inert here."""
import ast
import json
from concurrent.futures import ThreadPoolExecutor, as_completed
from textwrap import dedent, indent

from socialrsi.workspace.policy_file import PolicyFile, decode
from .budget import ROOT, requests
from .native import AFTER_MOVE, DOCS, FILES, OUT, TASKS, dump, read, require, save, sha, prompt

LABELS = ("prior", "A", "B", "C", "D", "E", "F")
TABLE = """你为信息不完全的多轮交互任务设计可复用策略。只使用给定的公开规则、接口和本方可见输入，不猜测测试对象的身份。自行推导策略。逐层给出任务目标、可选行动及其后果、要形成哪些判断、需要计算什么并如何用反馈修正。关注判断如何改变行动。样例只说明接口，不能把样例值当作常量。
仅返回 JSON 对象，键为 goal, actions, judgments, computations，每项是简短的中文文本。"""
API = """编写可跨局复用的确定性 Python 策略。仅用公开规则与当前席位可见信息，自行决定行为假设、计算、权衡与证据不足时的取舍。不得针对样例、顺序或对手身份拟合。策略会在每个决策时点依据观察重新计算。
rules.py 只定义 class Rules(Program)，tests.py 只定义 def selftest(policy):，用模拟输入和 assert 检查行为和边界。允许普通实例方法、内置函数、math、Counter、deepcopy。无需且禁止 import、装饰器、外部访问、动态执行、随机数、打印。自测可在函数内 class C: pass 构造输入，不依赖实际对局。不要在程序里修改输入。
c 是对象。c.view 为当前状态字典，c.space 为合法动作元组或候选生成所需信息，c.step 为本席决策序号。c.history 是按时间排序的可见事件元组序列。可选 seed(self,opening) 以首个 view 创建记忆，update(self,memory,event_id,visible) 每次可见事件更新并返回记忆。c.memory 每手从头重建。若接口要求 propose(self,c,limit)，自行生成候选。每个 row 恰有 action 一个字段，嵌套的完整动作对象不可丢失。
实现 suggest(self,c,rows) 返回一个 row['action']。实现 fallback(self,c,rows) 在未选出首选时从给定非空子集中返回一个 row['action']，通过 choose_fallback(self.fallback,c,remaining_rows) 调用。
必须实现 forecast(self,c,move) 对 schema.json 的 event 预测发生概率，考虑给定的本方 move，可返回 0..1 或不适用时 None。必须实现 check_candidate(self,view,move)，只在能指出动作与可见事实之间的确定冲突时返回简短证据字符串，否则返回 None。view 是状态字典。不能把低置信度、偏离建议或偏好当作冲突。两者必须能检查任意合法动作。可选 review(self,view,move) 返回 bool，确有必要时才请求人工复查。只返回 JSON 对象。"""
DRAFT = """按自己的任务分析编写策略，尽量实现影响实际选择的关键计算。保证时间可控。仅输出两份完整文件，格式 {"rules.py":"...","tests.py":"..."}，合计不超过 19,000 UTF-8 字节。"""
EXTEND = """这是一个已有工作区。保留原有策略和自测，补齐缺少的 forecast 或 check_candidate 方法。可以直接调用原有计算。只返回 JSON {"methods":"..."}，值为需要追加到类内的方法源码，不要重写、覆盖已有方法。"""
REPAIR = """根据可见输入与运行反馈局部修复程序，保留原定决策目标。只返回 JSON {"rules.py":[{"old_string":"原文唯一片段","new_string":"替代文本"}],"tests.py":[]}，每项为顺序执行的精确替换数组。没有修改的文件填空数组。不要削弱自测。"""


def messages(system, user):
    prompt.public_only(user)
    return [dict(role="system", content=system), dict(role="user", content=dump(user))]


def docs(game):
    return read(OUT/"materials"/game, DOCS)


def policy_api(game):
    if AFTER_MOVE[game]:
        return API
    return API.replace("考虑给定的本方 move",
                       "该事件与本方同步发生，接口传入 move=None，只能用作出选择前已经可见的信息")


BRANCH_AUTHOR = """Add exactly one deterministic Python method value_branches(self, c, move) to the supplied Rules class. It describes the conditional return of any legal native move on the current observation. Use the task rules, visible evidence and your own existing policy. Do not select an action, change a method or add a task policy outside the class. The same method will be applied to all alternatives separately.
Return a compact JSON-serializable dict with keys branches (1 to 6 mutually exclusive and collectively exhaustive cases) and assumptions (a short English string naming the uncertain assumptions). Each case must have exactly:
condition: distinct short English outcome label
p: probability between 0 and 1 conditional on this action, unconditional over outcomes. All p must sum to 1.
gain: immediate objective change before costs
cost: immediate cost in those same units
terminal: boolean, whether this outcome ends play
continuation: expected additional net return after this outcome from following the policy. Zero when terminal. Count each cost and gain only once, with a common baseline across actions. Never count past costs.
Distinguish outcomes with different remaining opportunities. Reuse available calculations (including evaluate_action when available) for visible quantities, checking rule edge cases. If the stated event applies, place it first and preserve its original forecast. For a simultaneous event forecast receives None. For an action with a known immediate final result use one branch with p=1. Subdivide remaining probability using your own explicit, fallible estimates from public evidence. State the basis. Do not use the observed result of any future interaction or hidden information. A probability or value can be [lower,upper] when only bounds are defensible, or None when unknown. Do not silently set missing value to zero. No rounding that breaks unit probability.
The framework computes probability-weighted gain - cost + continuation, bounds and break-even probabilities. The guest exposes expected_value(branches) and compare_values(list_of_branch_lists) for other policy methods. Do not compute the aggregate here. No imports, decorators, hidden state, hard-coded sample answers, printing or external access. Use builtins, math, Counter, deepcopy and existing methods. The returned report must fit 2400 UTF-8 bytes per action. Return JSON only, with a single key "method" containing the Python source."""


def value_workspace(game, files, ask, *, attempt=0, feedback=None):
    """Optional initial-workspace stage. Keep policy and tests byte-for-byte."""
    from .action_comparison import extend
    remaining = min(24000-len(files["rules.py"].encode()),25000-sum(len(t.encode()) for t in files.values()))-16
    require(remaining>0,"no space for value_branches")
    payload = {**docs(game),"rules.py":files["rules.py"],"remaining_bytes":remaining,
               "forecast_receives_move":AFTER_MOVE[game]}
    if feedback:
        payload["validation_feedback"] = feedback
    request = messages(BRANCH_AUTHOR+" Keep the appended method under remaining_bytes, including indentation.",payload)
    raw = ask("valuation/"+game,attempt,request)
    return extend(files,raw,method_name="value_branches")


def program(tag, raw, original=None):
    data = decode(raw)
    if original is None:
        require(set(data) == set(FILES), "expected rules.py and tests.py")
        return data
    if tag == "extend":
        new = indent(dedent(data["methods"].strip("\n")), "    ")
        only = ast.parse("class Added:\n" + new)
        require(len(only.body) == 1 and all(isinstance(m, ast.FunctionDef) and
                m.name in ("forecast", "check_candidate") for m in only.body[0].body), "unexpected addition")
        return {**original, "rules.py": original["rules.py"].rstrip()+"\n\n"+new+"\n"}
    updated = {}
    for f in FILES:
        p = PolicyFile(original[f], name=f, limit=24000)
        p.apply({"tool": "Edit", "file": f, "edits": data[f]})
        updated[f] = p.source
    return updated


def initial(item, ask):
    game, label = item
    key = f"author/{game}/{label}"
    base = docs(game)
    folder = ROOT/key
    if (folder/"complete.json").exists():
        return
    previous = None
    if label == "prior":
        previous = read(OUT/"prior"/game)
        request = messages(policy_api(game) + "\n" + EXTEND, {**base, **previous})
    else:
        for attempt in range(2):
            table = ask(key+"/table", attempt, messages(TABLE, base))
            try:
                obj = decode(table)
                require(all(obj.get(k) for k in ("goal","actions","judgments","computations")), "task table")
                break
            except (ValueError, RuntimeError):
                if attempt:
                    raise
        save(folder/"table.json", obj)
        brief = "建议简洁实现，优先完成最影响选择的计算。" if label in "ACE" else ""
        request = messages(policy_api(game)+"\n"+DRAFT+brief, {**base,"analysis": obj})
    errors = []
    for attempt in range(2):
        raw = ask(key+"/program", attempt, request)
        try:
            result = program("extend", raw, previous)
            from .policy import validate
            validate(result)
            for f in FILES:
                save(folder/f, result[f].replace("\r\n","\n"))
            save(folder/"complete.json", dict(valid=True, digest=sha(raw), errors=errors))
            return
        except (ValueError, RuntimeError, KeyError, TypeError, AttributeError, SyntaxError, RecursionError) as exc:
            errors.append(type(exc).__name__ + " " + str(exc)[:132])
    save(folder/"complete.json", dict(valid=False, errors=errors))


def author(route, workers):
    with requests(route) as (ask, store, meter), ThreadPoolExecutor(workers) as pool:
        jobs = {pool.submit(initial, (g, k), ask): g+"/"+k for k in LABELS for g in TASKS}
        for j in as_completed(jobs):
            j.result()
            info = json.loads((ROOT/"author"/jobs[j]/"complete.json").read_bytes())
            store("author/"+jobs[j], "author", info)
            print(jobs[j], "valid" if info["valid"] else "excluded", flush=True)
