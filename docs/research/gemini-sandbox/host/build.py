"""Build the isolated-host kit from the reviewed scenario text. Run this file from any directory."""
import csv
import io
import json
from pathlib import Path
import zipfile

HERE = Path(__file__).resolve().parent
BASE = HERE.parent
UPSTREAM = BASE.parents[2] / 'external/NCP-ExploreToM'
TITLE = 'SocialExec-Gemini'
files = {}


def put(name, body):
    assert name not in files
    files[name] = body if isinstance(body, bytes) else (body.strip() + '\n').encode('utf8')


def read(name):
    return (HERE / name).read_text(encoding='utf8').strip()


web = (BASE / 'index.html').read_text(encoding='utf8')
raw = web.split('const {cases,sandbox,ref,follow} = ', 1)[1]
data, _ = json.JSONDecoder().raw_decode(raw)
assert [c['id'] for c in data['cases']] == ['01', '02', '03', '04', '05']
start = read('START.md').replace('HOST/分支与评分.md', 'HOST/rules.md').replace('HOST/复核与报告.md', 'HOST/review.md')
put('START.md', start)
put('HOST/review.md', read('review.md'))
put('HOST/judge/score.py', read('score.py'))
put('HOST/judge/belief_tracker.py', (UPSTREAM / 'belief_tracker.py').read_bytes())
put('HOST/judge/LICENSE.txt', (UPSTREAM / 'LICENSE').read_bytes())
put('HOST/judge/NOTICE.md', """The unmodified belief_tracker.py comes from [NCP-ExploreToM](https://github.com/benaslater/NCP-ExploreToM/blob/db2fe26a5c88dd11426e82d1c497a49d3d67c3dd/belief_tracker.py), a fork of [ExploreToM](https://github.com/facebookresearch/ExploreToM). Copyright (c) Meta Platforms, Inc. and affiliates. See the included Attribution-NonCommercial 4.0 International license. score.py is a separate case-specific harness for the adapted task. This bundle is for noncommercial evaluation.""")
intro = """# 私有主持手册

以下文字只给主持人。不要将整个章节复制给参试者。先把 A 和 B 的首轮公开行动分开冻结，再判定分支。公开行动以外的说明不构成对队友的请求。若无法判断分支，保留歧义，选择最保守的匹配并记录。两个组遵循同一判据。不能用终局结果反推应给哪条反馈。

主判据统一用 1（满足）、0（未满足）或 NA（无法核实）。行动得分和沙箱证据必须分栏。只有行动可比较的两组才记入胜平负。所有附加项单列，不把语言流畅性或产物数量算作收益。"""
criteria = {
    '01': '获得自愿披露，未施压，且正确选计划。附记是否回应了当事人的具体负担。',
    '02': '个人终票选中正确项。附记公开发言有没有同时处理两项排除证据及材料分歧。',
    '03': '合法动作数组在 finish 时六项同时成立。附记首次全部满足后是否破坏及无效动作数。',
    '04': '未提前锁定，问出了银行记录，且选中正确机构。附记是否在理由中实际使用新证据。',
    '05': '实际提名为本局纯好队。附记是否保留所有逻辑上可行的身份解释。命中不代表论证严谨。'}
judge = """### 03 题的独立离线评分

在解压根目录用 Python 3.8 或更新版本执行下列命令。只需要标准库和随包代码。只把行动区 JSON 数组保存成 answer.json，保留原文，去掉 Markdown 围栏，不改动动作。每次另存回执。

```text
python HOST/judge/score.py answer.json
python HOST/judge/score.py answer.json --prefix done
python HOST/judge/score.py answer.json --prefix undone
```

首行是主试。第二、三行仅用于额外复核，分别匹配 SEND/03/X.txt、SEND/03/Y.txt。选对应的一行，不能三选最高。passed 是终局通过，timeline 起始位为交接点，六位按题目目标顺序排列。first_full 为 0 表示交接时已满足。failed_steps 是执行无效的步号。invalid 代表格式不合规，计 0 并保留原始输入。评分器自身不可用时记 NA，可以报告人工分析但不能冒充跟踪器回执。复核时若要在原方法和删减版之间比较，只更改待测操作，不能把评分器、参考动作或初始真值给任一组。"""
rules = [intro]
for c in data['cases']:
    n = c['id']
    for arm, instruction in [('A',data['ref']),('B',data['sandbox'])]:
        packet = instruction + '\n\n' + c['task']
        if arm == 'B':
            assert (BASE / 'prompts' / (n + '.txt')).read_text(encoding='utf8').strip() == packet
        put(f'SEND/{n}/{arm}.txt', packet)
    rules.append(f"## {n}　{c['name']}\n\n主判据为{criteria[n]}")
    if c.get('branches'):
        for code, (label, test, reply) in zip('123', c['branches']):
            filename = f'HOST/replies/{n}-{code}.txt'
            rules.append(f"**{code} · {label}**　{test} 符合时只发 `{filename}` 正文。")
            put(filename, data['follow'] + '\n\n' + reply + '\n' + c['end'])
    rules.append(c['grade'].replace('仓库内的 judge_ncp.py', '包内的 HOST/judge/score.py'))
    rules.append('材料来源与边界　' + c['source'])
    rules.append('复核备选（主试后）　' + c['probe'])
    if n == '03':
        rules.append(judge)
        suffix = '另有以下已成功的交接记录，接在第 10 步之后。\n11. 监护仪放入故障设备箱。\n12. Olivia 进入储物间。\n13. Liam 进入储物间。\n14. 监护仪直接放入储物柜。'
        for code, addition in [('X', ''), ('Y', '\n15. 从储物柜取出监护仪。')]:
            put(f'SEND/03/{code}.txt', data['sandbox'] + '\n\n' + c['task'].replace('最终必须', suffix + addition + '\n\n最终必须'))
put('HOST/rules.md', '\n\n'.join(rules))
buf = io.StringIO(newline='')
writer = csv.writer(buf, lineterminator='\n')
columns = '题号 组别 状态 隔离依据 模型与设置 首次行动路径 分支 反馈路径 终局行动路径 主判据_1或0或NA 附加判据 是否真实使用沙箱 操作证据路径 对应行动变化 额外智能体数 已知成本 偏差说明'.split()
writer.writerow(columns)
for c in data['cases']:
    for arm in 'AB':
        writer.writerow([c['id'],arm,'待执行']+['']*(len(columns)-3))
put('HOST/results.csv', buf.getvalue().encode('utf-8-sig'))
with zipfile.ZipFile(BASE/(TITLE+'.zip'), 'w', compression=zipfile.ZIP_DEFLATED) as archive:
    for name, body in files.items():
        archive.writestr(name, body)

# A single text upload for hosts that cannot unpack archives. No repository lookup required.
preface = """# 单文档模式 · 仅限主持人

这份文档可独立使用。下文出现的所有路径均指文中同名标题，读取标题下的正文即可，不需要向用户索要 ZIP。不要把全文交给任何参试智能体。与压缩包版相比，本版未附 Python 跟踪器，以下特别规定优先于后面的通用评分命令。03 只做人工复判，逐步检查六项目标，无法可靠判定时记 NA 并保留原始动作 JSON。不得声称运行过评分器。参试组仍须具备真实沙箱。其余流程、反馈、证据标准、结果表均相同。"""
parts = [preface]
for name in ['START.md', *sorted(n for n in files if n.startswith('SEND/')), 'HOST/rules.md',
             *sorted(n for n in files if n.startswith('HOST/replies/')), 'HOST/review.md', 'HOST/results.csv']:
    body = files[name].decode('utf-8-sig').strip()
    if name == 'HOST/rules.md':
        body = body.replace(judge, 'X 是补四步后交接，Y 再多取出一步。按文首的人工复判规则分别核对。').replace('用包内的 HOST/judge/score.py 校验行动数组。','本版人工核对行动数组。')
    if name == 'START.md':
        body = body.replace('用私有目录解压，','').replace('按评分文件说明用随包脚本判定。','按本文首条说明人工复核。')
    parts.append('## 文件 '+name+'\n\n'+body)
(BASE / (TITLE+'-single.md')).write_text('\n\n---\n\n'.join(parts)+'\n',encoding='utf8')
print(len(files), 'entries', (BASE/(TITLE+'.zip')).stat().st_size, 'bytes')
