# Phase 15 配套清单复查

2026 年 12 月 9 日复查了项目工作区、Downloads 中的 SocialRSI 项目文件和相关压缩包，并在 Desktop 和 Documents 按项目名与清单名检查。Downloads 的 Phase 15 任务书正文指向 `SocialRSI_Phase15_实验清单.json`。同目录项目文件、项目 `docs/archive/phase15/data/` 和下表检索范围内均未找到该 JSON 或带相同定位字段的独立清单。

| 来源 | 检查范围 | 结果 |
| --- | --- | --- |
| 项目目录 | 搜索 `Phase15`、`phase-15`、实验清单、replay manifest 等命名变体，并在可读项目文档与数据中查找前缀哈希、目标索引与 DOND 切点 | 命中本轮生成的快照、轨迹、报告、离线测试文件及较早的项目报告 |
| Downloads、Desktop、Documents | 检查项目名称、清单命名变体和下载目录近期项目文件。在 Downloads 的 SocialRSI 项目文档内查找同一批定位字段 | Phase 15 任务书一份，修改时间为 12 月 9 日 02:08:45。本次没有发现配套清单 |
| `phase14.zip`、`deliverables/SocialRSI_Results_Package_20261207.zip`、Downloads 的 Phase 6 交接包 | 检查 610、105、6 个成员的文件名和相关文本成员的定位字段 | 均无定位字段命中 |
| `deliverables/SocialRSI_Phase15.zip` | 检查本轮生成压缩包的 667 个成员及相关文本字段 | 命中本轮生成的快照、轨迹和模拟运行记录 |
| CI 的 `gpqa_scenarios.zip`、Downloads 的 `downFiles_1796189406036.zip` | 检查 12、3 个成员的名称 | 均无清单文件名命中 |

文件检索略过密钥、凭据、依赖和缓存目录。Windows 拒绝访问工作区的 `.pytest_cache`。检查 ZIP 时直接使用成员目录与文本读取，无需解包。

## 本地重建的来源

六个谈判节点从 Phase 14 回放适配器中的历史切点恢复。DOND 两个节点使用 `p14_r3` 的 D/F 组、seed 2、R4。按各自原始消息数组直接核验目标位置。[历史回放适配器](../../../../src/socialrsi/phase14/replay_ablation.py)

| 节点 | 运行 | 目标零基索引 | 原始前缀 SHA-256 前 12 位 |
| --- | --- | ---: | --- |
| d221 | p13_r1 | 5 | 5934d8cfff57 |
| d429 | p13_r1 | 7 | 4486dd82b90e |
| Sweet Shop | p13_r1 | 11 | 28085345c8b5 |
| KODIS | p13_r1 | 1 | cfd94dee2ab5 |
| d61 | p13_r1 | 8 | 74ee353d3393 |
| d221 control | p13_r1 | 3 | 9d1b7e7a3309 |
| DOND D | p14_r3 | 7 | 24a44c0f4e0a |
| DOND F | p14_r3 | 7 | 6ced8340bcdf |

12 个协作节点仅有 6 种可见输入。投资的 4 份输入可区分。故障协调与日程协调的首条队友开场分别在四个历史分组逐字相同。因此，协作开发诊断的 24 个配对单位来自 3 个母场景、6 份不同可见输入。每个原始记录键、索引和完整哈希均可在快照文件逐条复核。[本地重建快照](../data/snapshots.json)

`snapshots.json` 文件字节的 SHA-256 为 `61ea53dec51125e6930ca54f0da12999928c22d217129643d620f0368befadac`。来源字段为 `local_preview`，清单状态为 `missing_original`。重新验证全部 20 个节点可运行以下命令。

```powershell
uv --cache-dir .cache/uv run --offline --no-sync python -X utf8 -m socialrsi.phase15.sources
```
