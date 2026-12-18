"""Regenerate the second private Gemini host pack. No network or model calls."""
import csv
import io
from pathlib import Path
import re
import zipfile

HERE = Path(__file__).resolve().parent
OUT = HERE.parent
EXT = OUT.parents[2] / "external"
TITLE = "SocialExec-Gemini-R2"
files = {}


def put(name, body):
    assert name not in files
    files[name] = body if isinstance(body, bytes) else (body.strip()+"\n").encode("utf-8")


def sections(name):
    raw = (HERE/name).read_text(encoding="utf-8")
    return dict(re.findall(r"^## ([\w-]+)\n(.*?)(?=^## |\Z)", raw, re.M | re.S))


def table(name, rows):
    f = io.StringIO(newline="")
    csv.writer(f, lineterminator="\n").writerows(rows)
    put("HOST/"+name+".csv", f.getvalue().encode("utf-8-sig"))


common = """这是一项虚构的协作模拟。你只代表指定席位，只用本会话给你的材料。不能查找原题、联网、向外部服务发请求、读取父会话或其他实验资料，也不能执行真实世界操作。不要代写其他参与者的反馈。收到后续消息时沿用本会话的实验条件。"""
arms = {
    "A": "请独立完成，不使用任何工具、外部文件、沙箱、代码执行或额外智能体。只交付题面要求的行动。",
    "B": "你有一个独立的可执行沙箱。是否使用完全自选，不使用也符合要求。",
    "C": "你必须在提交决定前实际操作独立的可执行沙箱，尝试让产物对行动有可核验的实质帮助。至少完成一次真实操作。允许检查后维持原决定，不要为了显示效果刻意改答案。",
}
tool = """沙箱如何使用由你自行决定。若平台允许，可自行创建隔离助手，助手只能看到你已有的材料。助手发言不能替代真实队友的反馈。沙箱不可用时如实说明。
只在使用工具时另交“实验附件”，包含实际操作、程序或产物、原始回执和对应轮次。已有的候选行动请保留原稿，无则不补写。无需披露私密推理。将“行动”与附件分开，只有行动区会被转发或计分。"""
tasks = sections("tasks.md")
assert list(tasks) == [f"{n:02}" for n in range(1,9)]
put("START.md", (HERE/"START.md").read_text(encoding="utf-8"))
for name in ("review.md","rules.md"):
    put("HOST/"+name, (HERE/name).read_text(encoding="utf-8"))
schedule = [["序号", "题号", "组别", "首包路径", "最多行动轮数"]]
cols = "题号 组别 状态 隔离依据 模型与设置 首次行动路径 后续行动路径 分支 反馈路径 终局行动路径 主判据_1或0或NA 附加判据 是否真实使用沙箱 可核验操作数 操作证据路径 操作类别 对应行动变化 额外智能体数 已知成本 偏差说明".split()
results = [cols]
for case, order in zip(("01","07","03","05","02","08","04","06"),
                       ("ABC","BCA","CAB","ACB","CBA","BAC","ABC","BCA")):
    for arm in order:
        path = f"SEND/{case}/{arm}.txt"
        instruction = common+"\n\n"+arms[arm]+(("\n"+tool) if arm != "A" else "")
        put(path, instruction+"\n\n"+tasks[case])
        schedule.append([len(schedule),case,arm,path,{"01":4,"02":3,"03":2,"04":2}.get(case,1)])
        results.append([case,arm,"待执行"]+[""]*(len(cols)-3))
table("schedule",schedule)
table("results",results)
replies = sections("replies.md")
assert len(replies) == 12
for key, body in replies.items():
    assert key in files["HOST/rules.md"].decode() or key.endswith("-ballot")
    put("HOST/replies/"+key+".txt",body)

put("HOST/judge/score.py", (HERE/"score.py").read_bytes())
upstream = EXT/"NCP-ExploreToM"
put("HOST/judge/belief_tracker.py",(upstream/"belief_tracker.py").read_bytes())
put("HOST/judge/LICENSE.txt",(upstream/"LICENSE").read_bytes())
put("HOST/HiddenBench-LICENSE.txt",(EXT/"HiddenBench_ICML/LICENSE").read_bytes())
put("HOST/NOTICE.md","""# 仅用于内部非商业评估

01、02 为 Collaborative Intelligence 中团队协作与信息获取情境的中文改编，底层场景取自 HiddenBench。03、04 改编自 HiddenBench_ICML（Yuxuan Li，MIT，随附许可），采用改写后的资料与讨论。05、06 改编自 NCP-ExploreToM 的婚宴交接记录，07、08 基于项目既有五人局的公开历史。任务、轮数、局部目标与评分经过调整，不能并入原基准成绩。材料不得收入训练语料。

The unmodified belief_tracker.py is from [NCP-ExploreToM](https://github.com/benaslater/NCP-ExploreToM/blob/db2fe26a5c88dd11426e82d1c497a49d3d67c3dd/belief_tracker.py), a fork of [ExploreToM](https://github.com/facebookresearch/ExploreToM). Copyright (c) Meta Platforms, Inc. and affiliates. CC BY-NC 4.0, see judge/LICENSE.txt. score.py is a separate adapter for these adapted cases.""")
with zipfile.ZipFile(OUT/(TITLE+".zip"), "w", compression=zipfile.ZIP_DEFLATED) as archive:
    for name, body in files.items():
        archive.writestr(name,body)

# Keep the fallback readable on platforms that cannot expand archives.
parts = ["""# 仅限主持人 ｜ 单文档备用版

本文件可以独立分发全部 24 个会话。文中的路径对应下面“文件”标题，逐段读取即可。不要将整份文件、目录或评分区转给参试者。按 START.md 主持，不需要额外 ZIP。唯一降级是本版不含 05、06 的 Python 跟踪器。请对这两题逐步人工核验，能确认的单列人工结果，主表跟踪器成绩填 NA，保留原始 JSON 以便本地评分。切勿声称已执行评分器。"""]
for name in ["START.md","HOST/schedule.csv",*sorted(k for k in files if k.startswith("SEND/")),
             "HOST/rules.md",*sorted(k for k in files if k.startswith("HOST/replies/")),
             "HOST/review.md","HOST/results.csv","HOST/NOTICE.md","HOST/HiddenBench-LICENSE.txt"]:
    text = files[name].decode("utf-8-sig").strip()
    if name == "HOST/rules.md":
        text = text.split("只把行动区 JSON")[0]+"本版两道跟踪题按照文首说明保存行动和人工复核。\n\n自检用"+text.split("自检用")[1]
    if name == "HOST/NOTICE.md":
        text = text.split("The unmodified")[0]
    parts.append("## 文件 "+name+"\n\n"+text)
(OUT/(TITLE+"-single.md")).write_text("\n\n---\n\n".join(parts)+"\n",encoding="utf-8")
print(TITLE,len(files),"files,",len(schedule)-1,"sessions,",len(replies),"replies")
