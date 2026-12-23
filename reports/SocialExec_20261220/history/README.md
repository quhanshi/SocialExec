# SocialExec 早期实验归档

[当前实验与版本](../README.md) · [项目历史](../../../docs/archive/README.md)

| 范围 | 阅读入口 | 结果如何使用 |
|---|---|---|
| P1–P2 | [首次配对](../../SocialExec_Paired_P2/P1.md) · [重复与分组](../../SocialExec_Paired_P2/README.md) | 观察原有工作区与精简版本在不同对手上的表现。 |
| P3–P20 | [历史综述](P01_P20.md) · [跨环境配对表](../environment_pairs.csv) · [离线对照图表](../dashboard.html) | 按单步、续局与整局区分。早期运行进度只反映写作时点。 |
| P21–P57 | [工作区机制与复用](P21_P64.md) · [阶段复核](../ENVIRONMENTS.md) | 区分程序运行、建议改变、最终采纳和实际得分。 |
| P58–P64 | [同期对照](../p60/README.md) · [R18 人工程序](../p63/README.md) · [自主编程](../p64/README.md) | 核对方法是否使用人工策略，区分开发批次与独立起局。 |

## P1–P20 文件清单

2026 年 12 月 23 日归档了两个旧报告目录中的 794 个文件，共 62,053,352 字节。[清单](p01-p20-files.csv)记录原仓库相对路径、归档时的字节数、SHA-256 和存放范围。它覆盖该批报告、分析脚本与结果表，未收集运行目录中的原始对话、密钥或账本。

- `git+local` 共 148 个文件，包括旧报告、分组表、部分复核程序和后续研究引用的输入。Git 中保留其原始路径。清单中的校验值对应归档时的原始字节，发布副本清理了文件末尾的空行，指向未入库运行记录的链接改为本地路径说明。Git 检出还可能转换文本换行。
- `local` 共 646 个文件，包括早期逐手明细、分析中间文件和仅用于旧批次的脚本。它们已移到本机归档目录。完整解压副本和 ZIP 都包含上述两组文件。
- P21–P64 的代码和结果仍在 `reports/SocialExec_20261220/p*/` 原位置。P65 以后的程序快照、基线续跑和计分核验继续使用原来的文件路径。

## 本机查阅与恢复

归档目录为仓库根目录下的 `runs/archives/socialexec-p01-p20-20261223/`，不随 Git 分发。`files/` 下可直接按清单路径浏览原件。`socialexec-p01-p20.zip` 包含同一份目录结构，`inventory.csv` 与 `SHA256SUMS` 用于复核。原始开发索引另存为 `README.before-split.md`。

以下命令核验 ZIP 和解压副本，不改动工作树。若需单独恢复，在空目录中解压已核验的 ZIP，保留 `reports/` 开始的相对路径。依赖旧运行记录的分析仍需要相应的本地数据。

~~~powershell
$archive = 'runs/archives/socialexec-p01-p20-20261223'
$zip = Join-Path $archive 'socialexec-p01-p20.zip'
$expected = 'afb6feed4e126ec7ca5596727f3ca0aa4064445ce8760c1cb5cfcdab1c16f4a4'
if ((Get-FileHash -LiteralPath $zip -Algorithm SHA256).Hash -ne $expected) { throw 'ZIP checksum mismatch' }
$entries = Import-Csv -LiteralPath 'reports/SocialExec_20261220/history/p01-p20-files.csv'
if ($entries.Count -ne 794) { throw 'Unexpected file count' }
foreach ($entry in $entries) {
    $file = Join-Path (Join-Path $archive 'files') $entry.path
    if ((Get-FileHash -LiteralPath $file -Algorithm SHA256 -ErrorAction Stop).Hash -ne $entry.sha256) {
        throw $entry.path
    }
}
~~~
