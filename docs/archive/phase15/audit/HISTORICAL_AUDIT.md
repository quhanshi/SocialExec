# Phase 14 历史复算

主记录是 `docs/archive/phase14/runs/p14_r3`。原生 CI checker 使用已经保存的对话、脚本状态、裁判结果和终答复算，88 局的通过、数值分和原始结果均一致。复算没有调用裁判服务。旧 `p14_r1` 和 `p14_r2` 只登记位置和行数。[逐项复算](p14_r3_offline_audit.json)

| 迁移组 | 原生严格通过 | 通过率 |
| --- | ---: | ---: |
| B | 11/12 | 91.67% |
| D | 8/12 | 66.67% |
| E | 6/12 | 50.00% |
| F | 8/12 | 66.67% |

F 与 D 的迁移配对为 F 单胜 1、D 单胜 1、同胜 7、同负 3，主差值为 0。全 22 对为 17 对一致、5 对不同。率差从原始整数计数计算，结果最后舍入。旧报告中的 +0.0001 和「14 对一致、8 对不同」与这两个复算值有差异。[旧报告](../../phase14/runs/p14_r3/PHASE14_FINAL_REPORT.md)

协作失败 15/15 局缺少原生要求的披露或更新。逐局 JSON 分别保留原话、裁判标签、实际脚本动作、文本披露和终局结果。其中部分评分规则直接要求披露，15/15 的关联无法识别因果效应。[病例](p14_r3_offline_audit.json)

旧回放的 6/6 个完整反馈节点均未给出有效数值对照，12/12 个动作只有默认路径。在线 E/F 组共有 175 回合，主动推演 0 次。[回放](../../phase14/runs/p14_r3/replay_ablation.json)

- d221 的 F 组 seed 2 首轮实际问了 “What are yours for Food, Firewood and Water?”。对下一条脚本回复产生的裁判标签为 `agrees`，原生结果带 `no_ask`。旧报告称首轮漏问，与已发文本有差异。[病例](p14_r3_offline_audit.json)
- DOND 的 F 组 seed 2 在 R2 和 R3 得到 14 分的最大联合收益，独立枚举均得到 14。R4 接受 13 分，原生结果为 `joint=13/14;gave_in;not_accepted;asked`。[病例](p14_r3_offline_audit.json)

11 个 Phase 14 Python 文件和两份 SKILL 的本机指纹与 `run_meta.json` 都匹配。Python 使用原始字节。SKILL 使用旧程序的 UTF-8 文本去首尾空白后计算。Phase 15 的复算与快照重建在新目录生成。

## 快照来源

项目、Downloads、Desktop 和 Documents 未发现配套的 `SocialRSI_Phase15_实验清单.json`。本地开发集包括六个历史回放切点、两条 DOND R4 前缀，以及 12 个仅用于本地预览的协作切点。协作三个母场景各取 B、D、E、F 的 seed 0，用收到第一条非空队友消息后的首个本席发言定位。该规则不使用输赢。已保存 20 个索引、原始前缀哈希、可见哈希和冻结 SKILL 哈希。正式运行需要清单原件及匹配的全部前缀，原件布局与哈希算法须实查。[本地快照](../data/snapshots.json)

```powershell
uv --cache-dir .cache/uv run --offline --no-sync python -X utf8 -m socialrsi.phase15.sources
uv --cache-dir .cache/uv run --offline --no-sync python -X utf8 -m socialrsi.phase15.audit --write
uv --cache-dir .cache/uv run --offline --no-sync pytest -q -p no:cacheprovider tests/phase15/test_sources_audit.py
```
