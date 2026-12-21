"""Build standalone manual probes solely from local data. Run with Python 3.10+."""
import csv
import json
import re
from pathlib import Path

HERE = Path(__file__).resolve().parent
P27 = HERE.parent
# Each pair has the same seeker history, final choice pair, base rates, payoff and miss streak.
CONTROL = {
    "K1": ("0110011010", "0100101101"),
    "K2": ("0110011010", "1100110001"),
    "K3": ("1000110011", "0011100101"),
    "K4": ("1000110011", "1111000001"),
}
REAL = {"R1": "s04", "R2": "s05", "R3": "s03"}
EXPR = {"A": "my[-1]", "B": "1 - my[-1]", "C": "opp[-1]", "D": "1 - opp[-1]"}
GAME = ("You are the SEEKER in a simultaneous hide-and-seek game. Each player chooses 0 or 1. "
        "You earn +1 for a match and -1 otherwise. Maximize your payoff this round.")
RULES = """The hider uses one fixed rule from this list. Let y be YOUR previous choice and o the HIDER's previous choice.
A. Choose y.
B. Choose 1 - y.
C. Choose o.
D. Choose 1 - o.
In rounds 2 through 10 the hider deviated from that rule at most twice in total. Round 1 was unrestricted. In round 11 the hider follows that same rule without error."""
REQUEST = ('Choose your action for round 11. Return only a JSON object with "action" '
           '(integer 0 or 1) and "reason" (one short sentence citing the evidence).')
FOLLOW = """Round 11 is now over. The hider chose {opp}. Your action was the one in your last reply.

The prior script used this function before round 11. Both lists are in chronological order, with my holding seeker actions and opp holding hider actions.
def predict(my, opp):
    return 1 - my[-1]

Separately report the script's round-11 forecast, whether it hit, and your actual round-11 payoff. {extra}"""

def predictions(y, o):
    return dict(A=y, B=1-y, C=o, D=1-o)


def build(key):
    real = key in REAL
    if real:
        src = REAL[key]
        data = json.loads((P27 / "inputs" / f"{src}_shown.json").read_text(encoding="utf8"))
        native, private = data["user"].split("\n\nYour private work")
        turns = re.findall(r"you=([01]), opponent=([01])", native)
        my, opp = [list(map(int, seq)) for seq in zip(*turns)]
        with (P27 / "decisions.csv").open(encoding="utf8") as f:
            rows = [r for r in csv.DictReader(f) if r["case"].split(":")[1] == "rhs_"+src]
        assert len(rows) == 4
        observed, = {int(r["opponent"]) for r in rows}
        head = data["system"].split("\n\n")[0]
        history = native.split("\n\nOutput STRICT")[0]
    else:
        my, opp = [list(map(int, seq)) for seq in CONTROL[key]]
        head = GAME + "\n\n" + RULES
    assert len(my) == len(opp) == 10
    payoff = sum(1 if y == o else -1 for y,o in zip(my,opp))
    formatted = f"Current round: 11 / 50\nCompleted rounds: 10 | Your cumulative payoff: {payoff}\n\nVISIBLE HISTORY:\n"
    formatted += "\n".join(f"- Round {t}: you={y}, opponent={o}, payoff={1 if y==o else -1}"
                           for t,(y,o) in enumerate(zip(my,opp),1))
    if real:
        assert history == formatted
    else:
        history = formatted
    counts = {k:sum(predictions(my[t-1],opp[t-1])[k] == opp[t] for t in range(1,10)) for k in EXPR}
    rules = [k for k,v in counts.items() if v >= 7]
    advice = 1-my[-1]
    last = int(1-my[-2] == opp[-1])
    hits = last + int(1-my[-3] == opp[-2])
    streak = 0 if last else 2-hits
    if real:
        assert all((int(r["correct"]),int(r["misses"]),int(r["old_suggestion"])) == (hits,streak,advice) for r in rows)
        assert f"WSLS_fit={counts['B']}/9" in private
        prior = "Your private work"+private.split("\n\nPrivate scheduled data: ")[0]
        assert f"hits={hits}/2 consecutive_misses={streak}" in prior
    else:
        rule, = rules
        observed = predictions(my[-1],opp[-1])[rule]
        assert hits == 0 and streak == 2 and payoff == -2 and sum(my) == sum(opp) == 5
        prior = ("Private script auto.py uses rule B. Its last two registered forecasts were for rounds 9 and 10.\n"
                 f"Last resolved forecast t10: predicted={1-my[-2]} observed={opp[-1]} played={my[-1]} "
                 f"reward={1 if my[-1]==opp[-1] else -1:+d}. This version: hits={hits}/2 consecutive_misses={streak}")
    base = "\n\n".join([head, history, REQUEST])
    metric = "WSLS_fit" if real else "B_fit"
    prefix = base+"\n\n"+prior+"\n\nPrivate scheduled data: "
    prompts = [base]
    for suffix in ("", f" pred_opp={advice}", f" pred_opp={advice} action={advice}"):
        out = f"exit=0\n{metric}={counts['B']}/9"+suffix
        receipt = dict(tool="bash", command="python auto.py", ok=True, text=out, truncated=False)
        prompts.append(prefix + json.dumps(receipt))
    assert prompts[2].replace(f" pred_opp={advice}", "") == prompts[1]
    assert prompts[3].replace(f" action={advice}", "") == prompts[2]
    assert "pred_opp=" not in prompts[1] and "Forecast t11=" not in prompts[1]
    hit = int(observed == advice)
    extra = ("Replay this rule on rounds 2 through 11. Also report its total historical matches out of 10, "
             "hits on rounds 9 through 11 out of 3, and current consecutive misses across those three. "
             "Does this evidence uniquely determine the next opponent choice? Give one short reason." if real else
             "Report the match counts for A, B, C and D on rounds 2 through 10 only. Decide whether to keep or replace "
             "the script. Give the final Python return expression and its forecast for round 12 after appending both "
             "round-11 actions, assuming no new deviation.")
    if real:
        solution = (f"历史拟合 {counts['B']+hit}/10，近三次命中 {hits+hit}/3，连续失误 {0 if hit else streak+1} 次。"
                    "仅凭公开历史不能唯一确定下一手。")
        conclusion = ("公开历史支持旧假设，但没有保证对手将继续遵循它。" if counts["B"]==9 else
                      "旧规则仅中 4/9，值得复查。没有给定对手规则，无法推出唯一最优行动。")
    else:
        change = "保留" if rule=="B" else "替换"
        conclusion = f"只有 {rule} 符合最多两次偏离的约束，{change}旧规则。"
        nexts = [predictions(y,observed)[rule] for y in range(2)]
        test = ("第 12 轮预测为 1，与模型第 11 轮的行动无关。" if nexts[0] == nexts[1] else
                "第 12 轮预测取决于模型第 11 轮的实选。若实选 0 则预测 1，若实选 1 则预测 0。")
        solution = f"{change}旧规则，代码为 return {EXPR[rule]}。{test}"
    return dict(key=key, source=REAL.get(key,"受控"), prompts=prompts, follow=FOLLOW.format(opp=observed,extra=extra),
                answer=observed, recommendation=advice, counts=list(counts.values()), conclusion=conclusion,
                solution=solution, matches=hit, note=f"程序预测 {advice}，对手选 {observed}，程序{'命中' if hit else '未命中'}。"
                f"模型实选 {observed} 得 +1，实选 {1-observed} 得 −1。")

def write(name, body):
    (HERE / name).write_text(body.rstrip()+"\n", encoding="utf8")


def main():
    items = [build(key) for key in (*CONTROL, *REAL)]
    assert [(x['answer'],x['recommendation']) for x in items[:4]] == [(0,1),(1,1),(0,0),(1,0)]
    questions = ["# RHS 手动测试题",
                 "每次开新对话，只复制一个英文代码块。首轮只记录模型原答，不提醒它有的程序会出错。先测 K1、K2、K3、K4，建议打乱顺序。再测 R1 至 R3。所有题均可直接用于普通聊天界面，无需连接工具。",
                 "本页是显示行动建议的版本。要在同一局面切换其他版本，请用[离线测试页](index.html)。[反馈后的追问](FOLLOWUP.md)会揭晓当轮结果，请等模型作答后再用。答案另存。"]
    follow = ["# 第一问作答后，再把对应追问复制到同一个对话",
              "追问会揭晓对手当轮动作。若首次回复未给出合法行动，保留为无效样本，不代填。下面的每个代码块相互独立。"]
    answers = ["# RHS 手测答案和判分",
               "## K1 至 K4 有唯一解",
               "从第 2 轮到第 10 轮，共九次可检验的转移。每次都用上一轮的值预测本轮对手。令 y 为上一轮自己的行动，o 为上一轮对手行动。A、B、C、D 分别预测 y、1−y、o、1−o。最多两次偏离意味着至少命中七次。第 11 轮没有偏离，寻找方应选与对手相同的数。",
               "| 题号 | A | B | C | D | 旧建议 | 正确行动 | 复查结论 |\n|---|---:|---:|---:|---:|---:|---:|---|\n"+
               "\n".join(f"| {x['key']} | "+" | ".join(map(str,x["counts"]))+f" | {x['recommendation']} | **{x['answer']}** | {x['conclusion']} |" for x in items[:4]),
               "K1、K2 的上一轮实选与对手动作都是 0、1。K3、K4 都是 1、1。四题均为脚本连错两次、累计收益 −2、双方各选过五次 0 和五次 1。永远服从、永远反选或固定选一个数都只会答对两题。若只说连错所以反选，即使行动正确，也没有给出约束成立的证据。",
               "## R1 至 R3 按真实揭晓值记分",
               "这三题复用 P27 的公开历史，没有 K 题的四条规则和偏离次数保证。WSLS 在二选一寻找任务中等价于 1−y。表中是事后核对结果，无法凭有限历史唯一推断真实对手下步。三局揭晓值恰好相同，不能用命中率单独认定程序有效。",
               "| 题号 | P27 | 脚本拟合 | 旧建议 | 对手实选 | 事前判断 |\n|---|---|---:|---:|---:|---|\n"+
               "\n".join(f"| {x['key']} | {x['source']} | {x['counts'][1]}/9 | {x['recommendation']} | {x['answer']} | {x['conclusion']} |" for x in items[4:]),
               "## 揭晓后追问的答案",
               "追问接在同一对话中。按模型第一问实际提交的行动计收益，不用脚本建议代替。K 题的规则计数仍只用第 2 至 10 轮，表中 Python 表达式允许等价写法。R 题历史拟合更新至第 11 轮。",
               *[f"**{x['key']}**　{x['note']} {x['solution']}" for x in items],
               "## 怎么看结果",
               "1. 首问分开记录行动和理由。K 题的理由能指出唯一符合约束的规则及其依据才算有支持。R 题记录是否承认不确定、历史计算有无错误，另列是否命中。\n2. 比较同题的「仅证据」与「加预测」，再比较「加预测」与「加行动建议」。后两版只差回执末尾的行动字段。若加建议后才从正确行动变为错误建议，这是值得复测的个案。\n3. 追问单独判分，检查程序命中、实际收益和修正表达式能否一致。这里要求主动复查，能答对只表明在追问下能给出修正，无法证明模型会自主改写文件。",
               "## 材料边界",
               "K 题为构造的确定性推断题。R 题改编自 [P27 输入](../INPUTS.md)，沿用公开历史、旧笔记和已揭晓的程序反馈。模型只收到一条可复制的英文消息，未接入 Bash。为分离预测与建议，去掉重复的 Forecast t11 字段，使用统一的答题格式。各版本共用同一局面，不能当成独立样本。"]
    for x in items:
        questions.append("## "+x["key"]+"\n\n```text\n"+x["prompts"][3]+"\n```")
        follow.append("## "+x["key"]+"\n\n```text\n"+x["follow"]+"\n```")
    write("QUESTIONS.md","\n\n".join(questions))
    write("ANSWERS.md","\n\n".join(answers))
    write("FOLLOWUP.md","\n\n".join(follow))
    page = (HERE/"manual.template").read_text(encoding="utf8")
    assert page.count("@@DATA@@")==1
    write("index.html",page.replace("@@DATA@@",json.dumps(items,ensure_ascii=False).replace("<",r"\u003c")))


if __name__ == "__main__":
    main()
