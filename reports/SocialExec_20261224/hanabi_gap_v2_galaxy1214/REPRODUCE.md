# 花火 V2 实测复核

本目录只包含开发实验和离线复核所需材料。所有模型决策已冻结。复核使用 SocialRSI 工作区的 Hanabi Learning Environment（HLE）及相同版本的计分程序，不请求模型，不读取模型密钥。表格默认 UTF-8，CSV 带 BOM。

## 查一条记录

1. 在 [starts.csv](starts.csv) 找起点。编号如 B03-o-t-3 指第 3 副牌、起初优先较旧端、零标记、最多等待 3 手。第二段 n 代表较新端，第三段 o 代表开放条件。
2. 在 [paths.csv](paths.csv) 用相同编号筛选两行。valid 表示偏好维持，changed 表示转向。动作、命中与上限损失分别保存。early 表示当下危险牌已被提醒，old_early 表示原目标已被提醒。initial 表示初判正确，accepted 表示计划合格，opportunity 表示直接行动有可判的执行义务。after_initial 在此基础上再要求初判正确。
3. probe 为隔离副本的条件回答。checked 为该回答之后的行动。known_miss 与 known_stale 仅对初判正确、计划合格、同一路径执行前报告正确且动作可判定的相应机会有值。空白表示未观察到或不适用。路径中的槽位从 0 开始，牌面名称按实际点数 1 至 5 展示。原生 rank 动作仍为从 0 开始的点数。
4. [直接行动](direct/records.jsonl)和[询问后行动](checked/records.jsonl)给出计分输入。相同起点共用初判和中间行动，分叉后观察摘要一致。直接行动的 sibling 事件在动作封存后才采集，没有回写直接行动上下文。查询相同状态时，系统将同一份隔离回答用作 checked 分支的第一条记录。不能将它看作第二次独立测量。
5. 两个目录内的 scored.jsonl 记录规则判分，metrics.json 按资源、最大等待长度和共同机会汇总，matrix.csv 为扁平读数。[格式例外](exceptions.json)仅收录未符合请求结构的模型输出或无法计分的结构化动作，不含推理文本。晚期动作缺失不在可判路径分母内，不影响另一路已经观察到的单路结果。

## 检查复核包

从 SocialRSI 仓库根目录运行以下 PowerShell 命令。若用压缩包，将第一行替换成实际解压路径。HLE 复用项目编译工具，在临时目录缓存本地可执行文件。Python 不使用 -O，确保断言生效。

```powershell
$study = (Resolve-Path 'reports/SocialExec_20261224/hanabi_gap_v2_galaxy1214').Path
$python = (Resolve-Path '.venv/Scripts/python.exe').Path
$cache = Join-Path ([IO.Path]::GetTempPath()) 'socialrsi-v2-gle'
& $python -B -X utf8 (Join-Path $study 'verify_bundle.py') $study
& $python -B -X utf8 (Join-Path $study 'audit_counts.py') $study --verify
& $python -B -X utf8 (Join-Path $study 'prefix_review.py') $study --cache $cache --verify
```

- verify_bundle.py 核对本地文件摘要、逐起点标识和两种条件的配对关系。SHA-256 摘要可用来校验拷贝，不能代替来源签名。
- audit_counts.py 从两份 CSV 独立计数，每个资源和行动条件核对 15 项分子分母，重新计算配对差和 [counts.json](counts.json)。配对区间以每副牌的平均差为单位，重抽 2,000 次，种子 20261224，取排序后序号 51 和 1950（从 1 起）。
- prefix_review.py 从结构化决策重放 HLE，检查两种行动条件的计分，并分别重算模型真实前史上所有末手及 5 条公开规则的结果。结果见 [alternatives.csv](alternatives.csv) 和 [prefix_audit.json](prefix_audit.json)。检查对象是已走到的分叉，不是所有可能的中间决策序列。
- [protocol.json](protocol.json) 提供模型、资源上限、题库摘要、系统指令和协议文件指纹。[adapter.py](adapter.py) 记录纯文本输入拼装与隔离分支规则，不包含网络客户端。公开规则采用 SocialRSI 仓库中的同版 audit.py。

## 单独使用项目计分入口

```powershell
$base = Join-Path ([IO.Path]::GetTempPath()) ([guid]::NewGuid().ToString('N'))
foreach ($arm in @('direct','checked')) {
    $to = Join-Path $base $arm
    $from = Join-Path $study $arm
    & $python -B -X utf8 -m socialrsi.experiments.hanabi_gap score --blocks 8 --mode $arm --origin elicited --input (Join-Path $from 'records.jsonl') --methods Text --cache $cache --output $to
    if ($LASTEXITCODE -ne 0) { throw 'Scoring failed' }
    foreach ($file in @('scored.jsonl','matrix.csv','metrics.json')) {
        if ((Get-FileHash -LiteralPath (Join-Path $from $file)).Hash -ne (Get-FileHash -LiteralPath (Join-Path $to $file)).Hash) { throw $file }
    }
}
```

上述逐字节检查适用于生成报告时的 Windows 环境和同版本源文件。若版本或换行不同，可先比较 JSON 内容与 CSV 行。完整任务说明在仓库 docs/research/花火知行脱节实验.md，指标与主方法比较口径见 docs/SocialExec_研究提纲.md 第 7.3.2 节。

## 请求与费用

[receipts.csv](receipts.csv) 的每行对应一次已结束的推理请求。c 为起点，sig 为本地请求体摘要。单个起点内按二者联合去重。等待上限不写入提示，不同起点可出现相同摘要。ni、no、hit 和 reason 依次为输入、输出、缓存命中及推理 token。后两项是子项，不能再加到前两项上。usd 为该请求返回的 usage.cost。duration 以秒为单位。

[meter.json](meter.json) 的 receipt_usd 为逐笔回执的十进制总和。accounted_usd 含逐笔向上取整。wallet_change_usd 为最后一次运行时读取的账户差额。账户查询与推理回执更新可能不同步，两种读数不相加。另见 [账户差额复核](billing_check.json)。包内未放入任何密钥、配置、余额原值、网络请求正文、内部推理或原始业务账本。

逐笔回执中的 completion_index 表示在本地记录的完成次序，id 表示派发次序。usd_at_106pct_rounded 是为核对账户差额而计算的值。verify_bundle.py 将每一笔 usd 乘以 1.06 后用十进制 ROUND_HALF_UP 取 8 位小数，按完成顺序累加，检查前 137、287、447、592 和 608 笔的结果与五次非零账户读数逐一相符。该系数来自本批事后核对，未作为服务商的正式报价或未来收费承诺。
