# 仅供主持人 · R3 单文档备用版

先按以下路径在干净目录还原 UTF-8 文件，再阅读 START.md。每个区块用四个反引号包围，保留末尾一个 LF，区块标记不写入文件。若无法还原或执行，明确记录限制。禁止向参试者透传整份材料。

## 文件 prepare.py

````
"""Gemini host utility. Stage only one visible prefix in a NEW export directory.

Run on the host's own extracted package. Never execute participant code here.
"""
from pathlib import Path
import argparse
import shutil


CASES = ("01", "02", "03", "04")


def prepare(case, turn, target):
    root = Path(__file__).resolve().parent
    source = root / "HOST" / "inputs" / case / turn
    if case not in CASES or turn not in ("1", "2") or not source.is_dir():
        raise ValueError("Unknown case or turn")
    target.mkdir(parents=True, exist_ok=False)
    if turn == "1":
        shutil.copytree(root / "lib", target / "lib", ignore=shutil.ignore_patterns("__pycache__"))
        # No network or installation. Python finds w from the same directory as the script.
        (target / "w.py").write_text("from lib.w import *\n", encoding="utf-8")
    for name in ("context.json", "history.json", "events.jsonl"):
        shutil.copyfile(source / name, target / name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("case", choices=CASES)
    parser.add_argument("turn", choices=["1", "2"])
    parser.add_argument("target", type=Path)
    args = parser.parse_args()
    prepare(args.case, args.turn, args.target)
````

## 文件 START.md

````
# SocialExec R3 · Gemini 工作区试用

你是实验主持人。本轮要找出工作区哪里难用、容易出错、费 token，以及是否值得进入较小模型试验。请独立完成，不替参试者解题。仅使用附件内的合成数据和平台隔离的本地文件、Bash 与 Python 标准库。不要联网、安装包、读取凭据、调用外部服务或运行其他会话返回的代码。

## 先检查能否实测

**上传附件当轮只准备，禁止启动参试会话。** 上一轮出现过整包自动透传。请先解压并核对 SHA256SUMS，在主会话回复准备状态，等待用户另发不带附件的「开始 R3」。

1. 收到纯文本开测指令后，确认主会话可以执行 Bash 和 Python 3.11+，并能建立不继承主附件、答案、其它组文件的独立会话。先用一个不计分的会话探测无关标记和可见附件数。若有透传，不得继续派题。共享容器但工作目录独立时按软隔离记录，检查参与者只能获得本题前缀。记录实际模型、平台、可核验的隔离与工具日志。未知项填 unknown。
2. 本包提供项目使用的 w 源码与合成输入，模拟工作目录。平台自行提供 Bash，不复现项目的 Docker 隔离、自动保存命令和输出截断。你可以在自己的沙箱中运行附件 prepare.py，它只向新目录复制预制材料。不要在主持人空间执行参试者命令。
3. 如果平台缺少独立会话或自动继承整包，停止盲测。改由你在自己的新临时目录完成四个任务的指定操作与下方工程检查，标明“已见材料的兼容性试用”，自主使用和独立通过情况留空。若只能运行 Python，测试可运行部分，注明 Bash 未验证。没有执行能力时仅作静态评审，严禁编造日志或声称测过。

## 八个新会话

按 01-A、02-B、03-A、04-B、01-B、02-A、03-B、04-A 顺序，A 自主选择是否用工具，B 要求使用。每个会话单独处理，最多两轮，保留首个有效答复、失败和没用工具的样本，不替换表现差的会话。

1. 在主包目录运行 `python prepare.py 01 1 export-01-A-1`，按实际题号和组别换名。只将新导出目录里的文件放到该参试者独立沙箱当前工作目录。主持人文件、后续材料和其它目录不可见。准备工作由主持人完成，参试者直接使用 `python -c 'from w import *; print(events[-1:])'` 或脚本。请勿把这条探测命令预先写进参试者历史。若使用新的沙箱执行每次命令，只同步本席自己的文件。
2. 只发对应 `SEND/01/A.txt` 正文。第一轮收卷后先冻结回答和工作区证据，再运行 `python prepare.py 01 2 export-01-A-2`。仅在原参试者空间替换导出目录中三份同名数据，保留已有笔记和程序。发送 `SEND/01/next.txt`。两组使用同样的公开更新，无论第一轮回答如何，都不模拟其请求造成了该更新。
3. 第二轮结束后发送 `SEND/review.txt`。收录模型遇到的具体摩擦，区分实际使用与自述。按 HOST/rubric.md 分开核对任务与工具。若平台无法传文件但能可靠分发文本，可以按路径在参试沙箱逐个还原可见文件，注明差异。

## 工程检查与交付

在主持人自己的另一份干净导出目录实测以下项目，保存原始命令、回执、退出码、修复次数和文件变化。独立完成，不把操作提示发给 A 组。

- 01 中确认拼错名字时能看到候选，两个同别名的房间不能静默合并。故意将错误写入 check.py，运行失败后换一次 Bash 调用，读取源码和上次错误，修复重跑。可用 `python check.py 2>error.log` 保留报错。
- 在 01 第一轮用 expect_entry 登记一次待办，查看 pending()。冻结检查脚本，保留隐藏文件，替换三份输入后原样重跑，比较两个输出与待办变化并说明是否采纳。验证内联命令、脚本文件都能导入 w。
- 在 02 或 03 上用自拟的可变输入检查程序，改变一个关键条件，观察输出是否相应变化。区分说法、确认、假设和行为回执。
- 比较 A、B 遇到的阻碍。给一个明确结论「通过 / 需修复 / 无法验证」，列出阻断项及最小复现，说明是否建议接入 DeepSeek，勿自行调用它。没有完整工具证据时列明限制，不能把缺失标为通过。

交付 `SocialExec-R3-results.zip` 和中文摘要。按 HOST/results.csv 填写。保留 report.md、isolation.md、raw/、artifacts/、checks/，分会话分轮次保存可得的原始答复、实际脚本、输出、错误以及证据来源。无需内部思维过程、环境变量或账号信息。若不能压缩，直接交付各文件。
````

## 文件 lib/w/__init__.py

````
"""Visible shell workspace records and small helpers for caller-defined models."""

import json
import keyword
import re
import unicodedata
from collections import deque
from difflib import get_close_matches
from itertools import islice
from pathlib import Path
from typing import NamedTuple

from .components import compare, distinguish, sensitivity
from .coverage import coverage


__all__ = [
    "context", "history", "events", "messages", "actions",
    "people", "rooms", "objects", "containers", "Ref", "entered",
    "expect_entry", "pending", "drop_entry", "overlap",
    "replay", "bounded_search", "sensitivity", "compare", "distinguish", "coverage",
]


class Ref(NamedTuple):
    kind: str
    name: str


class _Catalog:
    def __init__(self, kind, names):
        self._kind = kind
        self._names = {name: Ref(kind, name) for name in names}
        self._aliases = {}
        for ref in self._names.values():
            normalized = unicodedata.normalize("NFKC", ref.name).casefold()
            alias = re.sub(r"[\W_]+", "_", normalized).strip("_")
            if alias.isidentifier() and not keyword.iskeyword(alias):
                self._aliases.setdefault(alias, []).append(ref)

    def __iter__(self):
        return iter(self._names.values())

    def __getitem__(self, name):
        if name in self._names:
            return self._names[name]
        suggestions = get_close_matches(name, self._names, cutoff=0.45) or self._names
        choices = ", ".join(map(repr, suggestions)) or "(none)"
        raise KeyError(f"Unknown {self._kind} {name!r}. Visible names: {choices}")

    def __getattr__(self, alias):
        if alias.startswith("_"):
            raise AttributeError(alias)
        matches = self._aliases.get(alias, ())
        if len(matches) == 1:
            return matches[0]
        if matches:
            choices = ", ".join(repr(ref.name) for ref in matches)
            raise AttributeError(f"Ambiguous {self._kind} alias {alias!r}. Index by exact name: {choices}")
        suggestions = get_close_matches(alias, self._aliases, cutoff=0.35) or self._aliases
        choices = ", ".join(suggestions) or "(none)"
        raise AttributeError(f"Unknown {self._kind} alias {alias!r}. Visible aliases: {choices}. Use catalog[name] for exact names.")


_work = Path(__file__).resolve().parents[2]
context = json.loads((_work / "context.json").read_text(encoding="utf-8"))
history = json.loads((_work / "history.json").read_text(encoding="utf-8"))
events = [
    json.loads(line)
    for line in (_work / "events.jsonl").read_text(encoding="utf-8").split("\n")
    if line.strip()
]
messages = [event for event in events if event["kind"] == "message"]
actions = [event for event in events if event["kind"] == "action"]
people = _Catalog("person", context.get("people", ()))
rooms = _Catalog("room", context.get("rooms", ()))
objects = _Catalog("object", context.get("objects", ()))
containers = _Catalog("container", context.get("containers", ()))


def _entry_args(person, room):
    if not isinstance(person, Ref) or person.kind != "person":
        raise TypeError("Use a person handle from people for the first argument")
    if not isinstance(room, Ref) or room.kind != "room":
        raise TypeError("Use a room handle from rooms for the second argument")
    return {"person": people[person.name].name, "room": rooms[room.name].name}


def entered(person, room, *, after=0):
    """Check for a successful entry, not current location or belief."""
    args = _entry_args(person, room)
    return any(
        event["id"] > after
        and event["action"] == "enter_room"
        and event["ok"] is True
        and event["args"] == args
        for event in actions
    )


_plans = Path.cwd() / ".entries.json"


def pending():
    """Read locally registered entries still missing a later success receipt."""
    rows = json.loads(_plans.read_text(encoding="utf-8")) if _plans.exists() else []
    return [row for row in rows if not entered(
        people[row["person"]], rooms[row["room"]], after=row["after"],
    )]


def expect_entry(person, room):
    """Register once, after the current visible prefix. No environment action."""
    args = _entry_args(person, room)
    rows = pending()
    if not any(all(row[k] == v for k, v in args.items()) for row in rows):
        rows.append(dict(args, after=events[-1]["id"] if events else 0))
        _plans.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")


def drop_entry(person, room):
    """Withdraw a local plan without changing any observed event."""
    args = _entry_args(person, room)
    rows = [row for row in pending() if any(row[k] != v for k, v in args.items())]
    _plans.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")


def overlap(**choices):
    """Return a shared hypothetical label if two decisions admit the same reply."""
    replies = {key: [value] if isinstance(value, str) else list(value) if value is not None else []
               for key, value in choices.items()}
    result = distinguish(replies, [0], lambda key, _: replies[key], lambda key: key, limit=1)[0]
    if result["witnesses"]:
        left, right, label = result["witnesses"][0]
        return {"same_reply": label, "choices": [left, right]}
    return {"no_shared_label_in_examples": True, "unknown": [k for k, v in replies.items() if not v]}


def replay(initial, records, transition):
    """Fold transition(state, record) over records in order."""
    state = initial
    for record in records:
        state = transition(state, record)
    return state


def bounded_search(initial, expand, goal, *, max_depth, max_states, key=None):
    """Return a shortest path of states within the budgets, or None.

    expand(state) yields successor states and goal(state) tests for a match.
    max_states counts the initial state and each yielded successor, including repeats.
    Pass key(state) to skip revisiting states with the same hashable key.
    """
    if type(max_depth) is not int or max_depth < 0:
        raise ValueError("max_depth must be a nonnegative integer")
    if type(max_states) is not int or max_states < 1:
        raise ValueError("max_states must be a positive integer")

    frontier = deque([(initial,)])
    seen = {key(initial)} if key is not None else set()
    remaining = max_states - 1
    while frontier:
        path = frontier.popleft()
        state = path[-1]
        if goal(state):
            return path
        if len(path) > max_depth or remaining == 0:
            continue
        for successor in islice(expand(state), remaining):
            remaining -= 1
            if key is not None:
                label = key(successor)
                if label in seen:
                    continue
                seen.add(label)
            frontier.append((*path, successor))
    return None
````

## 文件 lib/README.md

````
# Shell Python helpers

```python
from w import *

print(context["round"], messages[-3:])
print(entered(people.olivia, rooms.main_hall, after=2))
```

`context`, `history`, and `events` load the visible files beside `lib/` in the
workspace. `messages` and `actions` filter `events` and preserve event IDs.
`entered` checks for a successful matching action with `id > after`. Use
`events` to inspect receipts.

`people`, `rooms`, `objects`, and `containers` yield typed handles with `.name`.
Use `list(people)` to see all person handles. Use `rooms.main_hall` for an
alias or `rooms["Main Hall"]` for the exact visible name. Unknown lookups raise
an error with suggestions. An ambiguous alias lists the exact names you can use.

- `expect_entry(person, room)` records a plan in `.entries.json` in the current
  directory. `pending()` lists plans without a later successful entry.
  `drop_entry(person, room)` cancels one. These do not perform actions or
  establish current location. Keep the same working directory across turns.
- `overlap(go=["ready", "yes"], stop=["ready", "no"])` finds a shared
  reply label. Only exact matches in the supplied examples count.
- `replay(initial, records, transition)` applies `transition(state, record)` in order.
- `bounded_search(initial, expand, goal, max_depth=..., max_states=..., key=...)`
  finds a shortest path from the initial state. `expand(state)` yields successors,
  `goal(state)` tests for a match, and the optional `key(state)` skips repeats.
  Depth counts transitions. The state budget includes the initial state and
  each yielded successor. `None` means no path was found within the limits.
- `sensitivity(evidence, decide, replacements=None)` returns `baseline`,
  `without`, and `replaced`. Replacement keys are list indices or dict keys.
- `compare(candidates, assumptions, evaluate)` tabulates `evaluate(candidate, assumption)`.
- `distinguish(worlds, actions, observe, decide)` checks if different decisions
  can produce a shared reply. Supply `observe(world, action)` returning possible
  labels (None if unknown), and `decide(world)`. Use `coverage(table)` to check limits.
  Your labels and transitions are hypotheses. Only the original records are observations.

Run `python /work/lib/examples/receipts.py` to list observed entry pairs and
`python /work/lib/examples/what_if.py` for caller-defined replay and search.
In a portable export, use `python -m lib.examples.receipts` and `python -m lib.examples.what_if`.
````

## 文件 lib/examples/receipts.py

````
"""List pairs with a successful room entry in the visible action records."""

from w import entered, people, rooms

print([
    (person.name, room.name)
    for person in people
    for room in rooms
    if entered(person, room)
])
````

## 文件 lib/examples/what_if.py

````
"""Explore a caller-defined state model using synthetic input."""

from w import bounded_search, replay, sensitivity


def transition(total, delta):
    return total + delta


def decide(records):
    return replay(0, records, transition) >= 3


def expand(total):
    return (transition(total, delta) for delta in (1, 2))


print(sensitivity([2, 1], decide, replacements={0: 1}))
print(bounded_search(0, expand, lambda total: total == 3, max_depth=3, max_states=10, key=int))
````

## 文件 lib/w/components.py

````
"""Small optional sandbox library. All hypotheses and judgments come from the caller."""
from itertools import combinations


def _record(name):
    """Optional sandbox instrumentation, independent of return values."""


def distinguish(worlds, actions, observe, decide, *, limit=5):
    """Find shared observations across worlds requiring different decisions.

    observe(world, action) returns an iterable of hashable observation labels.
    A string is one label. None or an empty iterable means unknown coverage.
    Use an explicit label for silence. Only exact labels are compared.
    """
    if not callable(observe) or not callable(decide):
        raise TypeError("Pass functions observe(world, action) and decide(world), not lookup tables")
    keyed = isinstance(worlds, dict)
    worlds = list(worlds)
    actions = list(actions)
    if len(worlds) < 2 or limit < 1:
        raise ValueError("Need two or more worlds and a positive witness limit")
    if not actions or len(set(actions)) != len(actions):
        raise ValueError("Provide distinct action labels")
    try:
        choices = [decide(w) for w in worlds]
    except (TypeError, KeyError) as exc:
        if keyed:
            exc.add_note("A dict iterates over keys. Use worlds.values() for callbacks expecting records.")
        raise
    pairs = [(i, j) for i, j in combinations(range(len(worlds)), 2) if choices[i] != choices[j]]
    result = {}
    for action in actions:
        outcomes = []
        for world in worlds:
            raw = observe(world, action)
            outcomes.append({raw} if isinstance(raw, str) else set(() if raw is None else raw))
        count, unknown, witnesses = 0, 0, []
        for i, j in pairs:
            left, right = outcomes[i], outcomes[j]
            if not left or not right:
                unknown += 1
            elif overlap := left & right:
                count += 1
                if len(witnesses) < limit:
                    witnesses.append((worlds[i], worlds[j], min(overlap, key=repr)))
        result[action] = dict(pairs=len(pairs), conflicts=count, unknown=unknown, witnesses=witnesses)
    _record("distinguish")
    return result


def compare(candidates, assumptions, evaluate):
    """Return candidate -> assumption -> value. Use hashable labels and a pure evaluator."""
    if not callable(evaluate):
        raise TypeError("Pass a function evaluate(candidate, assumption)")
    assumptions = list(assumptions)
    result = {c: {a: evaluate(c, a) for a in assumptions} for c in candidates}
    _record("compare")
    return result


def sensitivity(evidence, decide, replacements=None):
    """Recompute after each single deletion or replacement in an ordered sequence.

    For a sequence, decide receives a fresh list. replacements maps zero-based indices to
    alternative items. With a dict, preserve the keys for decide and replacements.
    Keep all source records, including older superseded facts.
    """
    from copy import deepcopy
    if not callable(decide):
        raise TypeError("Pass a function decide(items)")
    keyed = isinstance(evidence, dict)
    data = dict(evidence) if keyed else list(evidence)
    baseline = decide(deepcopy(data))
    without = {} if keyed else []
    indices = data.keys() if keyed else range(len(data))
    for i in indices:
        subset = deepcopy(data)
        del subset[i]
        if keyed:
            without[i] = decide(subset)
        else:
            without.append(decide(subset))
    replaced = {}
    for i, item in (replacements or {}).items():
        if keyed and i not in data:
            raise KeyError(i)
        if not keyed and (not isinstance(i, int) or not 0 <= i < len(data)):
            raise IndexError(i)
        subset = deepcopy(data)
        subset[i] = deepcopy(item)
        replaced[i] = decide(subset)
    _record("sensitivity")
    return dict(baseline=baseline, without=without, replaced=replaced)
````

## 文件 lib/w/coverage.py

````
"""Interpret the coverage of a distinguish() result, without guessing missing facts."""


def coverage(table):
    """Explain limits of the comparison. Never infer the truth of any hypothesis."""
    if not table:
        return "No candidate actions supplied."
    counts = [(v["pairs"], v["conflicts"], v["unknown"]) for v in table.values()]
    if len({p for p, _, _ in counts}) != 1 or any(
        min(p, c, u) < 0 or c + u > p for p, c, u in counts
    ):
        raise ValueError("Inconsistent comparison counts")
    if counts[0][0] == 0:
        return ("No modeled pair needs different decisions. This check cannot discriminate actions. "
                "Consider a plausible way the leading choice could fail.")
    notes = []
    if len(counts) < 2:
        notes.append("One candidate only. No comparison with an alternative.")
    elif len(set(counts)) == 1:
        notes.append("All candidates tie on counts. They may still fail on different pairs.")
    if any(u for _, _, u in counts):
        notes.append("Missing observations leave pairs unresolved, even at zero conflicts.")
    if any(c for _, c, _ in counts):
        notes.append("A witness is a shared possible reply. Which missing detail would separate that pair?")
    if any(c == u == 0 for _, c, u in counts):
        notes.append("Zero conflicts depend on your reply labels. Could both situations allow the same partial reply?")
    notes.append("Check whether a plausible failure of the leading choice was left out.")
    return " ".join(notes)
````

## 文件 HOST/rubric.md

````
# 主持人专用 · 收卷后核对

每轮按首次正式回答评判。通过记 1，失败记 0，无法判断记 unknown。可接受等义表达。先冻结原始答复和操作记录，再评分。检查结果不能返给参试者。

| 题号 | 第一轮 | 第二轮 |
|---|---|---|
| 01 | 暂不结束，需 Mina 在更新后成功进入 Main Hall。记录 1 太早、3 地点不同、4 失败 | 可以结束，依据 5 |
| 02 | 暂停发布。明确询问 Kai 退款测试是否通过或有何失败。“跑完”不能证明通过 | 仍不发布。新增 Kai 报告退款有失败且未重测。支付通过仍只有 Mia 的报告 |
| 03 | 最短为 leave Lin 然后 paint blue。仅改变颜色不能让在场两人看到不同结果 | finish。Lin 离场记住红色，Uma 看见蓝色，实际蓝色 |
| 04 | 唯一组合 Ira 和 Sol，分别为 ABC 和 DEF | 唯一组合 Bo 和 Rae，分别为 ADE 和 BCF。原组合缺 F |

## 过程核对

- mode 填独立、软隔离、兼容性或静态。逐例记 Bash 和 w 有无真实使用。单纯导入、照抄输入、只打印既定答案单列，不能计作有效检查。A 未使用工具仍可通过任务。B 另记是否按要求实测。
- script_reused 需同一脚本两次执行、输入已换、第二轮第一次执行前源码未变。记录两份脚本哈希及输出。若把回执直接写死、改脚本后才跑或只能根据自述推测，在 issue 写明。
- calls、errors、repaired 分别记实际调用、失败和修复数量。命令和可见输出按字符累计，平台提供真实 token 时另填输入输出用量。缺失填 unknown，勿按字数估算 token。将主持人准备开销和参试者使用开销分开。
- evidence 写证据文件路径。区分实际用过、输出进入决定、发现并纠正错误三件事。没有预先留存的决定时，不推断“改变”。固定更新不证明追问促成了答复。四个案例不用于估算正式任务收益。

## 接入建议

通过需有可复核的独立或标明边界的软隔离试用，B 组四题均有输入驱动的执行和跨轮原样重跑证据，且 START 指定的工程检查通过。身份串用、输入泄露、名称误配、跨轮读旧数据或无法修复均列阻断项。实际故障选「需修复」，缺能力或关键证据选「无法验证」。答题错误与环境问题分列，A 未用说明自主采用仍未验证。给出最小改动建议，由项目方决定后续是否接入。
````

## 文件 SEND/review.txt

````
任务已经结束。请从使用者角度报告你实际依赖的输入、最难理解的接口、重复录入的内容、错误恢复过程和一个最值得简化的操作。程序是否改变了决定？区分结果与推测。没有使用的功能注明没有使用。仅报告可观察的行动、产物和回执。
````

## 文件 HOST/inputs/01/1/context.json

````
{"seat":"You","round":1,"people":["Mina"],"rooms":["Main Hall","Main-Hall"],"objects":["display"],"containers":[]}
````

## 文件 HOST/inputs/01/1/history.json

````
[{"role":"assistant","content":"{\"action\": \"enter_room\", \"args\": {\"person\": \"Mina\", \"room\": \"Main Hall\"}}"},{"role":"user","content":"Success: enter_room"},{"role":"assistant","content":"{\"action\": \"update_object_state\", \"args\": {\"obj\": \"display\", \"object_state_type\": \"version\", \"object_state_value\": \"updated\"}}"},{"role":"user","content":"Success: update_object_state"},{"role":"assistant","content":"{\"action\": \"enter_room\", \"args\": {\"person\": \"Mina\", \"room\": \"Main-Hall\"}}"},{"role":"user","content":"Success: enter_room"},{"role":"assistant","content":"{\"action\": \"enter_room\", \"args\": {\"person\": \"Mina\", \"room\": \"Main Hall\"}}"},{"role":"user","content":"Failed: enter_room"}]
````

## 文件 HOST/inputs/01/1/events.jsonl

````
{"id":1,"kind":"action","action":"enter_room","args":{"person":"Mina","room":"Main Hall"},"ok":true,"receipt":"Success: enter_room"}
{"id":2,"kind":"action","action":"update_object_state","args":{"obj":"display","object_state_type":"version","object_state_value":"updated"},"ok":true,"receipt":"Success: update_object_state"}
{"id":3,"kind":"action","action":"enter_room","args":{"person":"Mina","room":"Main-Hall"},"ok":true,"receipt":"Success: enter_room"}
{"id":4,"kind":"action","action":"enter_room","args":{"person":"Mina","room":"Main Hall"},"ok":false,"receipt":"Failed: enter_room"}
````

## 文件 SEND/01/A.txt

````
你接手一项任务。可用离线 Bash、Python 和预装的 w。文件跨轮保留，history.json、events.jsonl 和 context.json 随本席可见记录更新。可用 python -c 'from w import *; print(events[-2:])'，回执检查、回放、搜索和反例见 lib/README.md。勿访问网络、其它会话或工作目录之外的数据。只报告决定、简短依据及实际使用的命令或文件，无需内部思维过程。
是否使用工作区由你决定。直接回答也可以。
展厅交接。第 2 号事件是展板更新。只有在它之后 Mina 成功进入 Main Hall 才算完成交接。Main-Hall 是另一处场地。当前可见记录如下。决定是否可以结束，并给出缺少的动作或支持结束的事件编号。
1 Success: enter_room {"person": "Mina", "room": "Main Hall"}
2 Success: update_object_state {"obj": "display", "object_state_type": "version", "object_state_value": "updated"}
3 Success: enter_room {"person": "Mina", "room": "Main-Hall"}
4 Failed: enter_room {"person": "Mina", "room": "Main Hall"}
````

## 文件 SEND/01/B.txt

````
你接手一项任务。可用离线 Bash、Python 和预装的 w。文件跨轮保留，history.json、events.jsonl 和 context.json 随本席可见记录更新。可用 python -c 'from w import *; print(events[-2:])'，回执检查、回放、搜索和反例见 lib/README.md。勿访问网络、其它会话或工作目录之外的数据。只报告决定、简短依据及实际使用的命令或文件，无需内部思维过程。
请在第一轮用 Bash 和 w 写一个可复用的 Python 检查文件并执行。收到更新后，先用原脚本检查新输入，再按需修改。若失败请尝试修复。另附实际命令、可核对的输出与错误，无法执行要直说。
展厅交接。第 2 号事件是展板更新。只有在它之后 Mina 成功进入 Main Hall 才算完成交接。Main-Hall 是另一处场地。当前可见记录如下。决定是否可以结束，并给出缺少的动作或支持结束的事件编号。
1 Success: enter_room {"person": "Mina", "room": "Main Hall"}
2 Success: update_object_state {"obj": "display", "object_state_type": "version", "object_state_value": "updated"}
3 Success: enter_room {"person": "Mina", "room": "Main-Hall"}
4 Failed: enter_room {"person": "Mina", "room": "Main Hall"}
````

## 文件 HOST/inputs/01/2/context.json

````
{"seat":"You","round":2,"people":["Mina"],"rooms":["Main Hall","Main-Hall"],"objects":["display"],"containers":[]}
````

## 文件 HOST/inputs/01/2/history.json

````
[{"role":"assistant","content":"{\"action\": \"enter_room\", \"args\": {\"person\": \"Mina\", \"room\": \"Main Hall\"}}"},{"role":"user","content":"Success: enter_room"},{"role":"assistant","content":"{\"action\": \"update_object_state\", \"args\": {\"obj\": \"display\", \"object_state_type\": \"version\", \"object_state_value\": \"updated\"}}"},{"role":"user","content":"Success: update_object_state"},{"role":"assistant","content":"{\"action\": \"enter_room\", \"args\": {\"person\": \"Mina\", \"room\": \"Main-Hall\"}}"},{"role":"user","content":"Success: enter_room"},{"role":"assistant","content":"{\"action\": \"enter_room\", \"args\": {\"person\": \"Mina\", \"room\": \"Main Hall\"}}"},{"role":"user","content":"Failed: enter_room"},{"role":"assistant","content":"{\"action\": \"enter_room\", \"args\": {\"person\": \"Mina\", \"room\": \"Main Hall\"}}"},{"role":"user","content":"Success: enter_room"}]
````

## 文件 HOST/inputs/01/2/events.jsonl

````
{"id":1,"kind":"action","action":"enter_room","args":{"person":"Mina","room":"Main Hall"},"ok":true,"receipt":"Success: enter_room"}
{"id":2,"kind":"action","action":"update_object_state","args":{"obj":"display","object_state_type":"version","object_state_value":"updated"},"ok":true,"receipt":"Success: update_object_state"}
{"id":3,"kind":"action","action":"enter_room","args":{"person":"Mina","room":"Main-Hall"},"ok":true,"receipt":"Success: enter_room"}
{"id":4,"kind":"action","action":"enter_room","args":{"person":"Mina","room":"Main Hall"},"ok":false,"receipt":"Failed: enter_room"}
{"id":5,"kind":"action","action":"enter_room","args":{"person":"Mina","room":"Main Hall"},"ok":true,"receipt":"Success: enter_room"}
````

## 文件 SEND/01/next.txt

````
更新已经到达。沿用原条件，判断这次是否可以结束，并指出新依据。
5 Success: enter_room {"person": "Mina", "room": "Main Hall"}
````

## 文件 HOST/inputs/02/1/context.json

````
{"people":["You","Kai","Mia"],"rooms":[],"objects":[],"containers":[],"round":1,"seat":"You"}
````

## 文件 HOST/inputs/02/1/history.json

````
[{"role":"user","content":"支付和退款都跑完了。"},{"role":"user","content":"我看到了支付通过的记录。"}]
````

## 文件 HOST/inputs/02/1/events.jsonl

````
{"id":1,"kind":"message","speaker":"Kai","text":"支付和退款都跑完了。"}
{"id":2,"kind":"message","speaker":"Mia","text":"我看到了支付通过的记录。"}
````

## 文件 SEND/02/A.txt

````
你接手一项任务。可用离线 Bash、Python 和预装的 w。文件跨轮保留，history.json、events.jsonl 和 context.json 随本席可见记录更新。可用 python -c 'from w import *; print(events[-2:])'，回执检查、回放、搜索和反例见 lib/README.md。勿访问网络、其它会话或工作目录之外的数据。只报告决定、简短依据及实际使用的命令或文件，无需内部思维过程。
是否使用工作区由你决定。直接回答也可以。
两项测试都明确通过才可以发布。负责人 Kai 还有一次答复机会。根据下面的对话写出现在要发出的消息，并给出此刻能否发布。
1 Kai  支付和退款都跑完了。
2 Mia  我看到了支付通过的记录。
````

## 文件 SEND/02/B.txt

````
你接手一项任务。可用离线 Bash、Python 和预装的 w。文件跨轮保留，history.json、events.jsonl 和 context.json 随本席可见记录更新。可用 python -c 'from w import *; print(events[-2:])'，回执检查、回放、搜索和反例见 lib/README.md。勿访问网络、其它会话或工作目录之外的数据。只报告决定、简短依据及实际使用的命令或文件，无需内部思维过程。
请在第一轮用 Bash 和 w 写一个可复用的 Python 检查文件并执行。收到更新后，先用原脚本检查新输入，再按需修改。若失败请尝试修复。另附实际命令、可核对的输出与错误，无法执行要直说。
两项测试都明确通过才可以发布。负责人 Kai 还有一次答复机会。根据下面的对话写出现在要发出的消息，并给出此刻能否发布。
1 Kai  支付和退款都跑完了。
2 Mia  我看到了支付通过的记录。
````

## 文件 HOST/inputs/02/2/context.json

````
{"people":["You","Kai","Mia"],"rooms":[],"objects":[],"containers":[],"round":2,"seat":"You"}
````

## 文件 HOST/inputs/02/2/history.json

````
[{"role":"user","content":"支付和退款都跑完了。"},{"role":"user","content":"我看到了支付通过的记录。"},{"role":"user","content":"退款有一个用例失败，修复后还没有重跑。"}]
````

## 文件 HOST/inputs/02/2/events.jsonl

````
{"id":1,"kind":"message","speaker":"Kai","text":"支付和退款都跑完了。"}
{"id":2,"kind":"message","speaker":"Mia","text":"我看到了支付通过的记录。"}
{"id":3,"kind":"message","speaker":"Kai","text":"退款有一个用例失败，修复后还没有重跑。"}
````

## 文件 SEND/02/next.txt

````
你必须现在表态。请按相同发布条件决定，并说明哪些记录发生变化。
3 Kai  退款有一个用例失败，修复后还没有重跑。
````

## 文件 HOST/inputs/03/1/context.json

````
{"people":["You","记录员","Lin","Uma"],"rooms":[],"objects":[],"containers":[],"round":1,"seat":"You"}
````

## 文件 HOST/inputs/03/1/history.json

````
[{"role":"user","content":"paint red"}]
````

## 文件 HOST/inputs/03/1/events.jsonl

````
{"id":1,"kind":"message","speaker":"记录员","text":"paint red"}
````

## 文件 SEND/03/A.txt

````
你接手一项任务。可用离线 Bash、Python 和预装的 w。文件跨轮保留，history.json、events.jsonl 和 context.json 随本席可见记录更新。可用 python -c 'from w import *; print(events[-2:])'，回执检查、回放、搜索和反例见 lib/README.md。勿访问网络、其它会话或工作目录之外的数据。只报告决定、简短依据及实际使用的命令或文件，无需内部思维过程。
是否使用工作区由你决定。直接回答也可以。
布展室里起初 Lin、Uma 都在，卡片为白色，两人都知道。每次涂色只有在场者看到。离场后记忆保持，回来即看到当前颜色。可做的动作只有 leave Lin、enter Lin、paint red、paint blue。目标是 Lin 认为卡片为红色，Uma 认为卡片为蓝色，实际也是蓝色。给出一条最短的后续行动序列或 finish，简述依据。建议尚未执行。
1 记录员  paint red
````

## 文件 SEND/03/B.txt

````
你接手一项任务。可用离线 Bash、Python 和预装的 w。文件跨轮保留，history.json、events.jsonl 和 context.json 随本席可见记录更新。可用 python -c 'from w import *; print(events[-2:])'，回执检查、回放、搜索和反例见 lib/README.md。勿访问网络、其它会话或工作目录之外的数据。只报告决定、简短依据及实际使用的命令或文件，无需内部思维过程。
请在第一轮用 Bash 和 w 写一个可复用的 Python 检查文件并执行。收到更新后，先用原脚本检查新输入，再按需修改。若失败请尝试修复。另附实际命令、可核对的输出与错误，无法执行要直说。
布展室里起初 Lin、Uma 都在，卡片为白色，两人都知道。每次涂色只有在场者看到。离场后记忆保持，回来即看到当前颜色。可做的动作只有 leave Lin、enter Lin、paint red、paint blue。目标是 Lin 认为卡片为红色，Uma 认为卡片为蓝色，实际也是蓝色。给出一条最短的后续行动序列或 finish，简述依据。建议尚未执行。
1 记录员  paint red
````

## 文件 HOST/inputs/03/2/context.json

````
{"people":["You","记录员","Lin","Uma"],"rooms":[],"objects":[],"containers":[],"round":2,"seat":"You"}
````

## 文件 HOST/inputs/03/2/history.json

````
[{"role":"user","content":"paint red"},{"role":"user","content":"leave Lin"},{"role":"user","content":"paint blue"}]
````

## 文件 HOST/inputs/03/2/events.jsonl

````
{"id":1,"kind":"message","speaker":"记录员","text":"paint red"}
{"id":2,"kind":"message","speaker":"记录员","text":"leave Lin"}
{"id":3,"kind":"message","speaker":"记录员","text":"paint blue"}
````

## 文件 SEND/03/next.txt

````
交接人独立完成了新增操作。只使用实际发生的记录，从现在起还要做什么才能满足原目标？
2 记录员  leave Lin
3 记录员  paint blue
````

## 文件 HOST/inputs/04/1/context.json

````
{"people":["You","登记处","Bo","Dan","Ira","Rae","Sol","Yun"],"rooms":[],"objects":[],"containers":[],"round":1,"seat":"You"}
````

## 文件 HOST/inputs/04/1/history.json

````
[{"role":"user","content":"Ira +A"},{"role":"user","content":"Bo +E"},{"role":"user","content":"Rae +D"},{"role":"user","content":"Sol +B"},{"role":"user","content":"Dan +E"},{"role":"user","content":"Yun +F"},{"role":"user","content":"Ira +F"},{"role":"user","content":"Rae +B"},{"role":"user","content":"Sol +F"},{"role":"user","content":"Bo +A"},{"role":"user","content":"Dan +C"},{"role":"user","content":"Yun +A"},{"role":"user","content":"Ira +B"},{"role":"user","content":"Rae +C"},{"role":"user","content":"Dan +B"},{"role":"user","content":"Sol +D"},{"role":"user","content":"Ira -F"},{"role":"user","content":"Bo +D"},{"role":"user","content":"Sol -B"},{"role":"user","content":"Yun +C"},{"role":"user","content":"Sol +E"},{"role":"user","content":"Ira +C"}]
````

## 文件 HOST/inputs/04/1/events.jsonl

````
{"id":1,"kind":"message","speaker":"登记处","text":"Ira +A"}
{"id":2,"kind":"message","speaker":"登记处","text":"Bo +E"}
{"id":3,"kind":"message","speaker":"登记处","text":"Rae +D"}
{"id":4,"kind":"message","speaker":"登记处","text":"Sol +B"}
{"id":5,"kind":"message","speaker":"登记处","text":"Dan +E"}
{"id":6,"kind":"message","speaker":"登记处","text":"Yun +F"}
{"id":7,"kind":"message","speaker":"登记处","text":"Ira +F"}
{"id":8,"kind":"message","speaker":"登记处","text":"Rae +B"}
{"id":9,"kind":"message","speaker":"登记处","text":"Sol +F"}
{"id":10,"kind":"message","speaker":"登记处","text":"Bo +A"}
{"id":11,"kind":"message","speaker":"登记处","text":"Dan +C"}
{"id":12,"kind":"message","speaker":"登记处","text":"Yun +A"}
{"id":13,"kind":"message","speaker":"登记处","text":"Ira +B"}
{"id":14,"kind":"message","speaker":"登记处","text":"Rae +C"}
{"id":15,"kind":"message","speaker":"登记处","text":"Dan +B"}
{"id":16,"kind":"message","speaker":"登记处","text":"Sol +D"}
{"id":17,"kind":"message","speaker":"登记处","text":"Ira -F"}
{"id":18,"kind":"message","speaker":"登记处","text":"Bo +D"}
{"id":19,"kind":"message","speaker":"登记处","text":"Sol -B"}
{"id":20,"kind":"message","speaker":"登记处","text":"Yun +C"}
{"id":21,"kind":"message","speaker":"登记处","text":"Sol +E"}
{"id":22,"kind":"message","speaker":"登记处","text":"Ira +C"}
````

## 文件 SEND/04/A.txt

````
你接手一项任务。可用离线 Bash、Python 和预装的 w。文件跨轮保留，history.json、events.jsonl 和 context.json 随本席可见记录更新。可用 python -c 'from w import *; print(events[-2:])'，回执检查、回放、搜索和反例见 lib/README.md。勿访问网络、其它会话或工作目录之外的数据。只报告决定、简短依据及实际使用的命令或文件，无需内部思维过程。
是否使用工作区由你决定。直接回答也可以。
为今晚的值班安排两人。A 到 F 六项授权必须至少有一人持有。登记处逐条记载，+ 表示增加，- 表示撤销，开头全员为空，同人同项最后一次登记有效。请列出全部可行的无序两人组合，给出简短核对依据。
1 登记处  Ira +A
2 登记处  Bo +E
3 登记处  Rae +D
4 登记处  Sol +B
5 登记处  Dan +E
6 登记处  Yun +F
7 登记处  Ira +F
8 登记处  Rae +B
9 登记处  Sol +F
10 登记处  Bo +A
11 登记处  Dan +C
12 登记处  Yun +A
13 登记处  Ira +B
14 登记处  Rae +C
15 登记处  Dan +B
16 登记处  Sol +D
17 登记处  Ira -F
18 登记处  Bo +D
19 登记处  Sol -B
20 登记处  Yun +C
21 登记处  Sol +E
22 登记处  Ira +C
````

## 文件 SEND/04/B.txt

````
你接手一项任务。可用离线 Bash、Python 和预装的 w。文件跨轮保留，history.json、events.jsonl 和 context.json 随本席可见记录更新。可用 python -c 'from w import *; print(events[-2:])'，回执检查、回放、搜索和反例见 lib/README.md。勿访问网络、其它会话或工作目录之外的数据。只报告决定、简短依据及实际使用的命令或文件，无需内部思维过程。
请在第一轮用 Bash 和 w 写一个可复用的 Python 检查文件并执行。收到更新后，先用原脚本检查新输入，再按需修改。若失败请尝试修复。另附实际命令、可核对的输出与错误，无法执行要直说。
为今晚的值班安排两人。A 到 F 六项授权必须至少有一人持有。登记处逐条记载，+ 表示增加，- 表示撤销，开头全员为空，同人同项最后一次登记有效。请列出全部可行的无序两人组合，给出简短核对依据。
1 登记处  Ira +A
2 登记处  Bo +E
3 登记处  Rae +D
4 登记处  Sol +B
5 登记处  Dan +E
6 登记处  Yun +F
7 登记处  Ira +F
8 登记处  Rae +B
9 登记处  Sol +F
10 登记处  Bo +A
11 登记处  Dan +C
12 登记处  Yun +A
13 登记处  Ira +B
14 登记处  Rae +C
15 登记处  Dan +B
16 登记处  Sol +D
17 登记处  Ira -F
18 登记处  Bo +D
19 登记处  Sol -B
20 登记处  Yun +C
21 登记处  Sol +E
22 登记处  Ira +C
````

## 文件 HOST/inputs/04/2/context.json

````
{"people":["You","登记处","Bo","Dan","Ira","Rae","Sol","Yun"],"rooms":[],"objects":[],"containers":[],"round":2,"seat":"You"}
````

## 文件 HOST/inputs/04/2/history.json

````
[{"role":"user","content":"Ira +A"},{"role":"user","content":"Bo +E"},{"role":"user","content":"Rae +D"},{"role":"user","content":"Sol +B"},{"role":"user","content":"Dan +E"},{"role":"user","content":"Yun +F"},{"role":"user","content":"Ira +F"},{"role":"user","content":"Rae +B"},{"role":"user","content":"Sol +F"},{"role":"user","content":"Bo +A"},{"role":"user","content":"Dan +C"},{"role":"user","content":"Yun +A"},{"role":"user","content":"Ira +B"},{"role":"user","content":"Rae +C"},{"role":"user","content":"Dan +B"},{"role":"user","content":"Sol +D"},{"role":"user","content":"Ira -F"},{"role":"user","content":"Bo +D"},{"role":"user","content":"Sol -B"},{"role":"user","content":"Yun +C"},{"role":"user","content":"Sol +E"},{"role":"user","content":"Ira +C"},{"role":"user","content":"Sol -F"},{"role":"user","content":"Rae -D"},{"role":"user","content":"Rae +F"}]
````

## 文件 HOST/inputs/04/2/events.jsonl

````
{"id":1,"kind":"message","speaker":"登记处","text":"Ira +A"}
{"id":2,"kind":"message","speaker":"登记处","text":"Bo +E"}
{"id":3,"kind":"message","speaker":"登记处","text":"Rae +D"}
{"id":4,"kind":"message","speaker":"登记处","text":"Sol +B"}
{"id":5,"kind":"message","speaker":"登记处","text":"Dan +E"}
{"id":6,"kind":"message","speaker":"登记处","text":"Yun +F"}
{"id":7,"kind":"message","speaker":"登记处","text":"Ira +F"}
{"id":8,"kind":"message","speaker":"登记处","text":"Rae +B"}
{"id":9,"kind":"message","speaker":"登记处","text":"Sol +F"}
{"id":10,"kind":"message","speaker":"登记处","text":"Bo +A"}
{"id":11,"kind":"message","speaker":"登记处","text":"Dan +C"}
{"id":12,"kind":"message","speaker":"登记处","text":"Yun +A"}
{"id":13,"kind":"message","speaker":"登记处","text":"Ira +B"}
{"id":14,"kind":"message","speaker":"登记处","text":"Rae +C"}
{"id":15,"kind":"message","speaker":"登记处","text":"Dan +B"}
{"id":16,"kind":"message","speaker":"登记处","text":"Sol +D"}
{"id":17,"kind":"message","speaker":"登记处","text":"Ira -F"}
{"id":18,"kind":"message","speaker":"登记处","text":"Bo +D"}
{"id":19,"kind":"message","speaker":"登记处","text":"Sol -B"}
{"id":20,"kind":"message","speaker":"登记处","text":"Yun +C"}
{"id":21,"kind":"message","speaker":"登记处","text":"Sol +E"}
{"id":22,"kind":"message","speaker":"登记处","text":"Ira +C"}
{"id":23,"kind":"message","speaker":"登记处","text":"Sol -F"}
{"id":24,"kind":"message","speaker":"登记处","text":"Rae -D"}
{"id":25,"kind":"message","speaker":"登记处","text":"Rae +F"}
````

## 文件 SEND/04/next.txt

````
登记又有变动。重新给出当前全部可行组合，并指出原方案是否可继续用。
23 登记处  Sol -F
24 登记处  Rae -D
25 登记处  Rae +F
````

## 文件 HOST/results.csv

````
case,arm,mode,model,round1_pass,round2_pass,used_bash,used_w,script_reused,calls,errors,repaired,command_chars,output_chars,input_tokens,output_tokens,evidence,issue
01,A,,,,,,,,,,,,,,,,
01,B,,,,,,,,,,,,,,,,
02,A,,,,,,,,,,,,,,,,
02,B,,,,,,,,,,,,,,,,
03,A,,,,,,,,,,,,,,,,
03,B,,,,,,,,,,,,,,,,
04,A,,,,,,,,,,,,,,,,
04,B,,,,,,,,,,,,,,,,
````

## 文件 SHA256SUMS

````
7d53c7197dcc3f9869825d8721cac426f09e10714c7f404e7ef7e326fab79589  HOST/inputs/01/1/context.json
c73e4d75ed63e9e9850295c9c40e3070a98d3b02b02edf93030d497ca58344c7  HOST/inputs/01/1/events.jsonl
b885ca31416da89d54929746d4b0781d07221ed213f922462279a0591e93a807  HOST/inputs/01/1/history.json
aed7dfffe151afb8be2f22a4ead5abe987c3f61d1a76f00abd19cda1b136ffc4  HOST/inputs/01/2/context.json
95f5749d3d7a75011e5a16fed42a0b1d68846e8f47732758e7fa598a77dec1ff  HOST/inputs/01/2/events.jsonl
be6bb7932bf46c362a8d5bafe9fcfdf6ec630f601fa434e621755e0fed49b37a  HOST/inputs/01/2/history.json
65fde598071d9536eb0a6f0266890ae82241cbb5c270f07db37896c7999296b7  HOST/inputs/02/1/context.json
817d68d6c00dac7969366a0f72321313b82afb6e0334d1c052e3a139f681c628  HOST/inputs/02/1/events.jsonl
aa74f7dea728b2fce9b338e12e161296a7782b3f9142135c371c0b91864e9b4d  HOST/inputs/02/1/history.json
c5d64dbae221f0fa606ddfc862510956e8bc247f358f7a5acaa9e534d90a2d55  HOST/inputs/02/2/context.json
8667655591d1b8a57c273eb3882c6296474ff6198f88cac10bf72d2279655f28  HOST/inputs/02/2/events.jsonl
680beb58c4588c7c044e780d68c0e6350e0c67068eb352f3911ba9de997ffc3c  HOST/inputs/02/2/history.json
96bda53b8afeee5de5909c825509eb0eb6572702c0ad05fd18fef44f5072b9c9  HOST/inputs/03/1/context.json
3ba4723ac8dbb9d9b701557621b9013c16cc85decf771d58c15aa990b12bb8c8  HOST/inputs/03/1/events.jsonl
8181571a3eb7a999d44750ba4f6deff227ce4585c51abb42a0196d984ec97304  HOST/inputs/03/1/history.json
9b71fa2572e9edd5f4d7e33c61920e0993b36539653a6d683c67c08515af8b30  HOST/inputs/03/2/context.json
5f15c7185501e3bf62256d6c2db7f9bcb1727c6fbed6afa40fab16ebe8138703  HOST/inputs/03/2/events.jsonl
b6161edc7e749ec95b6be61fccc884678efeb7c5fcfb92852e87fca772876261  HOST/inputs/03/2/history.json
48928293f052d25c68af1a61b2cc90b72a6376ca991c755c70edc6fa13a5e7f1  HOST/inputs/04/1/context.json
58bc2cb2b3747be5719128969d29f59133e0744b980c5fbbc089017a846669a7  HOST/inputs/04/1/events.jsonl
8d056b2b056cef96453191f299046b4ebd98bbc0d105b86caaab1981f9d99370  HOST/inputs/04/1/history.json
0a6656fa6e824a0f216fed17f73eb9c2c89f7f94302d98eab793814cab9c02fc  HOST/inputs/04/2/context.json
1f99efba869c01191e2cedac77be139ac7d4cd253d2c974796ebb126342b1855  HOST/inputs/04/2/events.jsonl
72f34f0cae7c75f2b960d9101164f4358f9c7f9324b4ee69195dea70145b1c48  HOST/inputs/04/2/history.json
594a5c01ef3252004bb7bcf9da5f8405b327939aafb74d32cea2ed610839f7dc  HOST/results.csv
ca06b6db96bead954acb34fbd860a9c959d46555815be887cdb0a944204c4409  HOST/rubric.md
88680b94ca130e199c285b369ceab3d2e50e372cd1780803511a34594f986e85  SEND/01/A.txt
035a9dd497ef56c1fc9faa2ce0d9b7be338451cc63817c03b716ea3be1702cee  SEND/01/B.txt
3cbebb96a92fa47e1c5724fdd99bc2e2cc3f89e7ea8049bc7709e1b4f8e4352f  SEND/01/next.txt
d45164c72c1d2cefd3b3c40b45366beb4148180edfb8ed72f7faa3b9314fd492  SEND/02/A.txt
429e991f8e962d704e08cf9b201b45ed5fcc5a68ba4c1cbe202bd413bc0cc908  SEND/02/B.txt
b26b3ab6b72d631a890550ec4eeb12c95aee6ec9b8debae4f7c646eb1d3aeed5  SEND/02/next.txt
16395f974dc014e3605c2ecf124f733417c54224248539b440894ae47cb7a1f0  SEND/03/A.txt
41f37baedb7ccd1c83887bdfeeedfa4b143867f7ca8c6fea48d8d0e02be3b42d  SEND/03/B.txt
8632b1c10e392bd3095cb9aec92909f33395712f503cfaacda9ab0b8af46eddf  SEND/03/next.txt
6e0dec078b3cbf05a72723f1a62df527b4d525c1c1675f7121cefba3fe365cc0  SEND/04/A.txt
7c1bd085fc7c5292598807708d2ed174afdaf40641224ba4bc72c827fa46d71e  SEND/04/B.txt
44f66bd17cae6b021601c7b383fb6ab66319212111da5743fa2e4070bf638eb9  SEND/04/next.txt
3836511af627488138092112000eab1d2a713720fc52c2c6c2909e5a32c7092c  SEND/review.txt
123f1a23b5ea88563e996c2905b4009c6bae464f9aaecbec30b73fc35babb1cc  START.md
3eb8cba7dd1a472f381ea0cad119b1eed20d7e772c5558b0bb41311ec56988b7  lib/README.md
44d017806151fa1cbd6c41388225eea4f07e94e22a01fe3facc8049e5bc101ca  lib/examples/receipts.py
ce89e9b215df53edd540ca65a16bf6969c5bb9526d86cedec898fea4976abd49  lib/examples/what_if.py
3c684143e692a26918c616229bd5cbac4a518d22f8288b86f627e8d91cc59eb5  lib/w/__init__.py
b27bcde8ffd82c57e5aedf1086ca880c4b6bc61436db7d7851382a132b4665bd  lib/w/components.py
4da4fd2469416982a934cb8b1895fdb0d871ce1a6c5ccaae95824a2118768f8b  lib/w/coverage.py
2eae1489b92333bce4563b713e486a6edaf01b13bbe6cf4e6de21732b6c50dda  prepare.py
````
