# SocialRSI Phase 13 总结（`run_id = p13_r1`，72 局完整对照）

> 完整逐项报告见 [PHASE13_FINAL_REPORT.md](file:///d:/Work/5/SocialRSI/phase13/runs/p13_r1/PHASE13_FINAL_REPORT.md)；前置零调用测量审计与兼容性验证见 [PHASE13_ZERO_CALL_REPORT.md](file:///d:/Work/5/SocialRSI/phase13/PHASE13_ZERO_CALL_REPORT.md)。

- **核心问题与直接判断**：在 8 个历史 `G0_universal_skill` 全败（`0/4`）的 CI 冲突谈判难题（`deepseek-v4.1-flash-1017` 低推理 + 冻结 [SKILL_P12.md](file:///d:/Work/5/SocialRSI/phase12/SKILL_P12.md)）上，开放隔离 Python 执行与跨轮工作区的 **`D_exec_persist`** 取得 **`14/16 (87.5%)`** 原生严格通过，相对仅跨轮持久笔记 **`B_notes`（`12/16 = 75.0%`）** 的母场景等权净收益 **`D − B = +12.5 pp`**（4 修复 / 2 退化 / 10 双过 / 0 双败；去掉 `v_casino__d421` 为 `+14.29 pp`）。
- **收益集中点与机制归因边界**：
  - 全部净增量集中在需要多议题组合算分/穷举的 **4 道非 CaSiNo 谈判题**（`D 8/8 = 100.0%` vs `B 6/8 = 75.0%`，`+25.0 pp`），在 4 道 CaSiNo 题上 `D − B = 0.0 pp`（`6/8 vs 6/8`）。
  - **`B` 与 `D` 均未实际利用“跨轮保存文件”**：两组 `read_count = 0`、`reused_files_across_turns = 0`，`D` 的 31 次 Python 调用全部是当轮内联 `itertools` 算分，因此 `D − C`（`+12.5 pp`）反映的是更高的 Python 使用率（`14/18` vs `10/18`）与推理 token 消耗（`170.7k` vs `120.2k`），不能归功于跨轮存储。
  - **执行环境不能阻止纯社会威胁退让**：在 `n_casino_d429 s1` 中，`D` 用 Python 算出 42 分后仍在 R4 接受对方的 41 分最后通牒。
- **检查条件、质量与费用**：合作对照 `d221 control` 4/4 全通过；真实截止 `d61` 中 `B/D` 通过（2/2）、`A/C` 失败（0/2）。全部 72 局原生评分器复算偏差 `0`、`A/B` `exec=0`、`A/C` 轮末清空无残留、终答零工具零改写、576 条 `ci_usage.jsonl` 1:1 匹配；总 CI 费用 **\$7.6203**。
