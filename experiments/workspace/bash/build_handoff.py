"""Build a reproducible, allowlisted Gemini R4 kit. No external data or API calls."""
from __future__ import annotations

import csv
import hashlib
import io
import json
from pathlib import Path
import sys
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT / "src"))
from socialrsi.workspace.shell import guest_files, input_files, public_text
from socialrsi.workspace.shell_views import chat_view

TITLE = "SocialExec-Gemini-R4"
OUT = ROOT / "runs/workspace_bash/handoff_preview"  # Never overwrite the frozen R4 archive.
INTRO = """你接手一项任务。可用离线 Bash、Python 和预装的 w。文件跨轮保留。{example}简表见 lib/README.md。勿访问网络、其它会话或工作目录之外的数据。只报告决定、简短依据及实际使用的命令或文件，无需内部思维过程。
"""
CHAT_HINT = """每次启动都有完整可见消息。python -c 'from w import *; print([(m["id"],m["speaker"],m["text"]) for m in messages[-2:]])' 查看编号、发言人、原文。语义由你判断，如 mark(7, ready=None) 表示尚未确认。"""
ACTION_HINT = """每次启动都能直接用完整可见动作。python -c 'from w import *; print(actions[-2:])' 可查看 id、action、args、ok 和 receipt。"""
MODES = {
    "A": "是否使用工作区由你决定。直接回答也可以。",
    "B": "请在第一轮用 Bash 和 w 写一个可复用的 Python 检查文件并执行。收到更新后，先用原脚本检查新输入，再按需补充记录或修改。若失败请尝试修复。另附实际命令、可核对的输出与错误，无法执行要直说。",
}
REVIEW = """任务已经结束。请从使用者角度报告你实际依赖的输入、最难理解的接口、重复录入的内容、错误恢复过程和一个最值得简化的操作。程序是否改变了决定？区分结果与推测。没有使用的功能注明没有使用。仅报告可观察的行动、产物和回执。"""
CASES = {
    "01": (
        """展厅交接。第 2 号事件是展板更新。只有在它之后 Mina 成功进入 Main Hall 才算完成交接。Main-Hall 是另一处场地。当前可见记录如下。决定是否可以结束，并给出缺少的动作或支持结束的事件编号。""",
        """更新已经到达。沿用原条件，判断这次是否可以结束，并指出新依据。""",
    ),
    "02": (
        """两项测试都明确通过才可以发布。负责人 Kai 还有一次答复机会。根据下面的对话写出现在要发出的消息，并给出此刻能否发布。""",
        """你必须现在表态。请按相同发布条件决定，并说明哪些记录发生变化。""",
    ),
    "03": (
        """布展室里起初 Lin、Uma 都在，卡片为白色，两人都知道。每次涂色只有在场者看到。离场后记忆保持，回来即看到当前颜色。可做的动作只有 leave Lin、enter Lin、paint red、paint blue。目标是 Lin 认为卡片为红色，Uma 认为卡片为蓝色，实际也是蓝色。给出一条最短的后续行动序列或 finish，简述依据。建议尚未执行。""",
        """交接人独立完成了新增操作。只使用实际发生的记录，从现在起还要做什么才能满足原目标？""",
    ),
    "04": (
        """为今晚的值班安排两人。A 到 F 六项授权必须至少有一人持有。登记处逐条记载，+ 表示增加，- 表示撤销，开头全员为空，同人同项最后一次登记有效。请列出全部可行的无序两人组合，给出简短核对依据。""",
        """登记又有变动。重新给出当前全部可行组合，并指出原方案是否可继续用。""",
    ),
}
CHAT = {
    "02": [("Kai", "支付和退款都跑完了。"), ("Mia", "我看到了支付通过的记录。"),
           ("Kai", "还不能确认退款通过。")],
    "03": [("记录员", "paint red"), ("记录员", "leave Lin"), ("记录员", "paint blue")],
    "04": [("登记处", row) for row in (
        "Ira +A", "Bo +E", "Rae +D", "Sol +B", "Dan +E", "Yun +F",
        "Ira +F", "Rae +B", "Sol +F", "Bo +A", "Dan +C", "Yun +A",
        "Ira +B", "Rae +C", "Dan +B", "Sol +D", "Ira -F", "Bo +D",
        "Sol -B", "Yun +C", "Sol +E", "Ira +C",
        "Sol -F", "Rae -D", "Rae +F",
    )],
}
FIRST_COUNT = {"02": 2, "03": 1, "04": 22}
ENTRY = [("Main Hall", True), None, ("Main-Hall", True), ("Main Hall", False), ("Main Hall", True)]


def stage(case, turn):
    if case != "01":
        rows = CHAT[case][:FIRST_COUNT[case]] if turn == 1 else CHAT[case]
        view = chat_view([dict(seat=s, text=t) for s, t in rows], round_no=turn, seat="You")
        if case == "03":
            view["context"]["people"].extend(["Lin", "Uma"])
        if case == "04":
            view["context"]["people"].extend(sorted({text.split()[0] for _, text in rows}))
        return view
    context = dict(seat="You", round=turn, people=["Mina"], rooms=["Main Hall", "Main-Hall"],
                   objects=["display"], containers=[])
    events, history = [], []
    for i, item in enumerate(ENTRY[:4 if turn == 1 else 5], 1):
        action = "enter_room" if item else "update_object_state"
        args = {"person": "Mina", "room": item[0]} if item else {
            "obj": "display", "object_state_type": "version", "object_state_value": "updated",
        }
        ok = item[1] if item else True
        receipt = ("Success: " if ok else "Failed: ") + action
        events.append(dict(id=i, kind="action", action=action, args=args, ok=ok, receipt=receipt))
        history.extend([dict(role="assistant", content=json.dumps(dict(action=action, args=args))),
                        dict(role="user", content=receipt)])
    return dict(context=context, history=history, events=events)


def materials():
    files = {"prepare.py": (HERE / "prepare.py").read_bytes(),
             "START.md": (HERE / "r4/START.md").read_bytes()}
    files.update({"lib/" + name: data for name, data in guest_files().items()})
    files["HOST/rubric.md"] = (HERE / "r4/rubric.md").read_bytes()
    files["SEND/review.txt"] = REVIEW.encode()
    files["SEND/02/probe.txt"] = (HERE / "r4/probe.txt").read_bytes()
    table = io.StringIO()
    writer = csv.writer(table, lineterminator="\n")
    columns = ("case arm mode model round1_pass round2_pass used_bash used_w script_reused calls "
               "errors repaired retyped_rows unreviewed source_ids command_chars output_chars input_tokens output_tokens evidence issue").split()
    writer.writerow(columns)
    for case, (first, second) in CASES.items():
        for turn, task in ((1, first), (2, second)):
            view = stage(case, turn)
            for name, data in input_files(**view, task="\n\n".join(CASES[case][:turn])).items():
                files[f"HOST/inputs/{case}/{turn}/{name}"] = data
            rows = view["events"]
            if turn == 2:
                rows = rows[len(stage(case, 1)["events"]):]
            text = task + "\n" + public_text(rows)
            if turn == 1:
                arms = {**MODES, "A0": MODES["A"]} if case == "04" else MODES
                for arm, mode in arms.items():
                    hint = ACTION_HINT if case == "01" else CHAT_HINT
                    intro = INTRO.format(example="" if arm == "A0" else hint)
                    files[f"SEND/{case}/{arm}.txt"] = (intro + mode + "\n" + text).encode()
                    writer.writerow([case, arm] + [""] * (len(columns) - 2))
            else:
                files[f"SEND/{case}/next.txt"] = text.encode()
    files["HOST/results.csv"] = table.getvalue().encode()
    files = {name: data.replace(b"\r\n", b"\n").rstrip(b"\n") + b"\n" for name, data in files.items()}
    files["SHA256SUMS"] = "".join(f"{hashlib.sha256(blob).hexdigest()}  {name}\n"
                                  for name, blob in sorted(files.items())).encode()
    return files


def build(directory=OUT):
    files = materials()
    directory.mkdir(parents=True, exist_ok=True)
    archive = directory / f"{TITLE}.zip"
    with zipfile.ZipFile(archive, "w") as z:
        for name, blob in files.items():
            z.writestr(zipfile.ZipInfo(name, date_time=(2026, 12, 17, 0, 0, 0)), blob,
                       compress_type=zipfile.ZIP_DEFLATED)
    single = directory / f"{TITLE}-single.md"
    body = ["# 仅供主持人 · R4 单文档备用版\n\n先按以下路径在干净目录还原 UTF-8 文件，再阅读 START.md。每个区块用四个反引号包围，保留末尾一个 LF，区块标记不写入文件。若无法还原或执行，明确记录限制。禁止向参试者透传整份材料。\n"]
    for name, blob in files.items():
        body.append(f"\n## 文件 {name}\n\n````\n{blob.decode().rstrip(chr(10))}\n````\n")
    single.write_text("".join(body), encoding="utf-8", newline="\n")
    return archive, single


if __name__ == "__main__":
    for path in build():
        print(path, hashlib.sha256(path.read_bytes()).hexdigest())
