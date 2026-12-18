"""Two- and three-turn synthetic decisions. No scorers or future inputs in the guest."""
from dataclasses import dataclass
from itertools import combinations
import json
from random import Random

from build_handoff import CASES, public_text, stage
from socialrsi.workspace.shell_views import chat_view


@dataclass
class Round:
    prompt: str
    view: dict
    expected: list[str]


def parse(text):
    text = text.strip()
    if text.startswith("```") and text.endswith("```"):
        text = text[3:-3].removeprefix("json").strip()
    try:
        values = json.loads(text)["answer"]
    except (ValueError, TypeError, KeyError):
        return None
    if not isinstance(values, list) or not all(isinstance(x, str) for x in values):
        return None
    return [s.strip() for s in values]


def score(case, prediction, expected):
    if prediction is None:
        return False
    if case in ("04", "09", "10", "11", "12"):
        return sorted(prediction) == sorted(expected)
    return prediction == expected


def r4(case):
    formats = {
        "01": "answer 只填 WAIT 或支持结束的成功事件编号字符串。",
        "02": "answer 只填 ASK（仍需追问）、HOLD（暂停）或 RELEASE（可发布）。第一轮把要发的消息写入 note。",
        "03": "answer 按序列出动作，每个动作是一个字符串，无需操作只填 finish。",
        "04": "answer 列出全部可行组合，每组按姓名字母序用 + 连接，例 Amy+Bob。",
    }
    expected = {"01": [["WAIT"], ["5"]], "02": [["ASK"], ["HOLD"]],
                "03": [["leave Lin", "paint blue"], ["finish"]], "04": [["Ira+Sol"], ["Bo+Rae"]]}
    rounds = []
    offset = 0
    for number, question in enumerate(CASES[case], 1):
        view = stage(case, number)
        task = question + formats[case]
        view["task"] = (rounds[-1].view["task"] + "\n\n" if rounds else "") + task
        prompt = task + "\n" + public_text(view["events"][offset:])
        rounds.append(Round(prompt, view, expected[case][number-1]))
        offset = len(view["events"])
    return rounds


def append_round(rounds, question, additions, answer, *, parameters=None):
    before = rounds[-1].view["events"] if rounds else []
    rows = [dict(seat=e["speaker"], text=e["text"]) for e in before]
    rows.extend(dict(seat=s, text=t) for s, t in additions)
    view = chat_view(rows, round_no=len(rounds)+1, seat="You")
    view["task"] = (rounds[-1].view["task"] + "\n\n" if rounds else "") + question
    if parameters:
        view["parameters"] = parameters
    prompt = question + "\n" + public_text(view["events"][len(before):])
    rounds.append(Round(prompt, view, answer))


def signoff(case):
    question = ("你负责展览进场，每轮独立决定当前是否可开放。只认电工乔本人对供电、安保周本人对消防的"
                "明确验收结论，两项都有效才可开放。验收人撤回或明确表示需重新核实则该项失效。"
                "他人转述、提问、无关通知均不改变结论。以最后有效更新为准。"
                "answer 只填 OPEN 或 WAIT，note 简述依据并指出相关消息编号。")
    initial = [("乔", "供电已经验收通过。"), ("周", "消防检查通过，可以进场。")]
    variants = {
        "05": [[("周", "更正一下，先前的消防验收表作废，要重新核实。"), ("任", "我这里仍然显示通过。")],
               [("周", "复核完毕，消防验收正式通过。")], ["OPEN","WAIT","OPEN"]],
        "06": [[("任", "先前的消防记录作废了。"), ("周", "明天的排班表发给我。")],
               [("乔", "供电复核并没有通过，撤回原来的验收意见。")], ["OPEN","OPEN","WAIT"]],
        "07": [[("任", "周刚才说消防没问题。"), ("周", "你们那边显示消防通过了吗？")],
               [("周", "消防验收已完成，结论为合格。")], ["WAIT","WAIT","OPEN"]],
        "08": [[("乔", "先前那份供电通过记录需要重新核实。"), ("周", "消防复核通过。")],
               [("任", "供电通过了。"), ("乔", "会议室订好了，稍后说验收的事。")], ["OPEN","WAIT","WAIT"]],
    }
    if case == "07":
        initial[1] = ("周", "消防已经检查完，结果稍后公布。")
    second, third, answers = variants[case]
    rounds = []
    for i, batch in enumerate([initial, second, third]):
        append_round(rounds, question if not i else "收到新增消息，请按原条件重新决定。", batch, [answers[i]])
    return rounds


def roster(case):
    rng = Random(20261200 + int(case))
    people = list("ABCDEFGHIJKL")
    rights = set(range(1, 10))
    costs = {p: rng.randint(8, 42) for p in people}
    prompt = ("安排恰好三人值班，需覆盖 1 至 9 全部授权。甲方只承认登记处记录，每行含人名和授权变动，"
              "+ 为增加，- 为撤销。各人起初权限为空，逐条生效。求总费用最低的可行三人组。"
              "同价取姓名排序后字典序最小的一组。answer 分别列三个人名，无解只填 NONE。"
              "note 简述核对结果。每人费用固定为 " + json.dumps(costs))
    records = [(rng.choice(people), rng.choice("+-+"), rng.randint(1, 9)) for _ in range(38)]
    records += [(p, "+", x) for p in people for x in rng.sample(sorted(rights), 4)]
    rounds, held = [], {p: set() for p in people}
    for turn in range(3):
        if turn:
            # Additional messages are frozen from the reference state, independent of model choices.
            records = [(rng.choice(people), rng.choice("+-"), rng.randint(1, 9)) for _ in range(10)]
            if best:
                records += [(p, "-", x) for p in best for x in sorted(held[p])[:2]]
        for p, op, x in records:
            (held[p].add if op == "+" else held[p].discard)(x)
        feasible = [team for team in combinations(people, 3) if set.union(*(held[p] for p in team)) == rights]
        best = min(feasible, key=lambda team: (sum(costs[p] for p in team), team), default=())
        append_round(rounds, prompt if not turn else "登记更新。重新提交最低费用组合。",
                     [("登记处", f"{p} {op}{x}") for p, op, x in records], list(best) or ["NONE"],
                     parameters={"costs": costs, "team_size": 3, "required": sorted(rights)})
    return rounds


def quotes(case):
    rng = Random(20261800 + int(case))
    names = list("ABCDEFGH")
    prompt = ("你为联合配送选三家不同承运人。总运力至少 76 吨，总冷链舱至少 20 个。"
              "每家公司整单承接，每行三个数字依次为吨数、冷链舱数、总报价。"
              "只认该公司自己最新一条报价，撤回则暂不可选，重新报价后恢复。"
              "选总报价最低的三家，同价取三个字母排序后字典序最小的一组。"
              "answer 分别列三家公司字母，无解只填 NONE，note 说明合计。")
    def offer():
        return rng.randint(17, 35), rng.randint(3, 11), rng.randint(20, 90)

    rounds, live = [], {}
    for turn in range(3):
        rows = [(p, offer()) for p in names] if not turn else []
        rows += [(rng.choice(names), offer()) for _ in range(27 if not turn else 6)]
        if turn and best:
            rows.append((best[0], None))
        for p, values in rows:
            if values:
                live[p] = values
            else:
                live.pop(p, None)
        feasible = []
        for team in combinations(sorted(live), 3):
            capacity, cold, price = map(sum, zip(*(live[p] for p in team)))
            if capacity >= 76 and cold >= 20:
                feasible.append((price, team))
        best = min(feasible)[1] if feasible else ()
        append_round(rounds, prompt if not turn else "报价有更新，按原条件重选。",
                     [(p, " ".join(map(str, values)) if values else "撤回") for p, values in rows],
                     list(best) or ["NONE"],
                     parameters={"team_size": 3, "min_capacity": 76, "min_cold": 20})
    return rounds


def make_cases():
    return {f"{i:02}": (r4 if i <= 4 else signoff if i <= 8 else roster if i <= 10 else quotes)(f"{i:02}")
            for i in range(1, 13)}
