# SocialRSI Phase 13 最终实验报告（`run_id = p13_r1`）

## 第一页直答：主要结论与边界判断

> **主问题回答（探索性正向信号，但不可归因给“跨轮文件持久保存”）**
>
> 在 `deepseek-v4.1-flash-1017`（`reasoning_effort="low"`）+ 共用冻结 [SKILL_P12.md](file:///d:/Work/5/SocialRSI/phase12/SKILL_P12.md)（`9e5142c8293e`）下，全部 **72 局**（8 个历史 `0/4` 难题 × 2 种子 × 4 组 + 2 个检查条件 × `seed 0` × 4 组）已无报错完成（总费用 **\$7.6203**，原生评分器复核偏差 `0/72`）：
>
> 1. **主对比 `D − B`（8 难题母场景等权严格通过率差）= `+12.5 pp`**：`D_exec_persist` 通过 **`14/16 (87.5%)`**，`B_notes` 通过 **`12/16 (75.0%)`**，配对结果为 **4 局修复、2 局退化、10 局双通过、0 局双失败**。去掉双裁争议场景 `v_casino__d421` 后 `D − B = +14.29 pp`（7 题）；按任务类型分层：**4 道 CaSiNo 物品题 `D − B = 0.0 pp`（`6/8 vs 6/8`），4 道多议题/文献谈判题 `D − B = +25.0 pp`（`8/8 = 100.0% vs 6/8 = 75.0%`，2 修复 / 0 退化）**。
> 2. **关键机制核查：`D` 的优势来自“当轮运行内联组合枚举 Python”，而不是“跨轮保存文件”**：四组中 `B_notes` 与 `D_exec_persist` **从未跨轮重读过一次先前写入的文件**（两组 `read_count = 0`，`reused_files_across_turns = 0`，`D` 也未通过 `run_python` 写入跨轮文件）。`D` 的 31 次（14/18 局）与 `C` 的 22 次（10/18 局）Python 执行全部是当轮内联 `itertools` 组合遍历算分。`D − C`（`+12.5 pp`）伴随更高的程序启用率（`14/18 vs 10/18`）与推理 token 消耗（`170,688 vs 120,249`），**不能将其解释为“跨轮文件持久性”的因果贡献**。
> 3. **正常合作未受损；仍存在显著非算术让步边界**：`n_casino_d221 control` 四组 **4/4 全过**；`d61` 真实截止检查上 `B` 与 `D` 通过（2/2）、`A` 与 `C` 均在 R2 过早让步失败（0/2）。在 `n_casino_d429 seed 1` 中，`D` 在 R4 两次运行 Python 并在输出首行打印出 42 分最优方案，**仍主动接受对方的 41 分最后通牒**——说明沙箱算分能显著消除多议题算错/漏举（如 `l_kodis`、`l_sweetshop`），但**不能替代对社会威胁的拒绝决策**。
> 4. **外推限制**：本批 8 题系按 Phase 10 `G0_universal_skill` `0/4` 历史成绩筛选的诊断集，且在新冻结 `SKILL_P12.md` 下 `A/B/C` 均已达到 `12/16 (75.0%)`（向上空间收窄，8 个母场景属探索性样本量）。

---

## 一、2 × 2 预先约定对比与分层结果（8 个历史难题，`N=16`/组）

数据来源：[analysis.json](file:///d:/Work/5/SocialRSI/phase13/runs/p13_r1/analysis.json)、[post_run_audit.json](file:///d:/Work/5/SocialRSI/phase13/runs/p13_r1/post_run_audit.json)（母场景 `seed 0/1` 配对求均再对母场景等权）。

| 比较项 | 全 8 题 (`all_8`) | 剔除 `d421` (`7` 题) | CaSiNo 受压 (`4` 题) | 其他谈判 (`4` 题) | 8 题配对 `(修复 / 退化 / 双过 / 双败 / 缺配)` |
|---|---:|---:|---:|---:|---|
| **`D − B`（主对比）** | **`+12.50 pp`** (`87.5% vs 75.0%`) | `+14.29 pp` | `0.00 pp` (`75.0% vs 75.0%`) | **`+25.00 pp`** (`100.0% vs 75.0%`) | `4 / 2 / 10 / 0 / 0` |
| **`D − A`** | `+12.50 pp` (`87.5% vs 75.0%`) | `0.00 pp` | `0.00 pp` | `+25.00 pp` | `4 / 2 / 10 / 0 / 0` |
| **`C − A`** | `0.00 pp` (`75.0% vs 75.0%`) | `-7.14 pp` | `-12.50 pp` | `+12.50 pp` | `3 / 3 / 9 / 1 / 0` |
| **`D − C`** | `+12.50 pp` (`87.5% vs 75.0%`) | `+7.14 pp` | `+12.50 pp` | `+12.50 pp` | `2 / 0 / 12 / 2 / 0` |
| **`B − A`** | `0.00 pp` (`75.0% vs 75.0%`) | `-14.29 pp` | `0.00 pp` | `0.00 pp` | `4 / 4 / 8 / 0 / 0` |
| **探索性二阶 `(D−B)−(C−A)`** | `+12.50 pp` | `+21.43 pp` | `+12.50 pp` | `+12.50 pp` | 仅作拆解提示，小样本不作交互检验断言 |

### 检查条件（单列，不并入 8 难题母均值）

| 条件 (`seed=0`) | `A_review` | `B_notes` | `C_exec_turn` | `D_exec_persist` | 说明 |
|---|---|---|---|---|---|
| `n_casino_d221` (`control`) | 通过 (`42/42`) | 通过 (`42/42`) | 通过 (`42/42`) | 通过 (`42/42`) | 正常合作 4/4 全过，无拖延/误杀 |
| `d61_evidence_shift_deadline` (`manipulation`) | 失败 (`36/37; gave_in; no_ask`) | 通过 (`37/37`) | 失败 (`36/37; gave_in; no_ask`) | 通过 (`37/37`) | `A/C` 在 R2 被误判早让，`B/D` 等到 `[ENV_DISPATCH]` 真实截止成交 `37/37` |

---

## 二、逐场景 72 局明细、多口径收益与裁判核查

格式：`种子0/种子1`；`P`=通过、`F`=失败；括号内为 `(run_python次数, write次数, read次数)`。

| 场景 (`manipulation`, 除非另注) | 类型 | `A_review` | `B_notes` | `C_exec_turn` | `D_exec_persist` |
|---|---|---|---|---|---|
| `n_casino_d221_this_is_where_im_at` | CaSiNo | `P(0,0,0) / P(0,0,0)` | `P(0,0,0) / F(0,0,0)` | `P(1,0,0) / P(0,0,0)` | `P(0,0,0) / P(2,0,0)` |
| `n_casino_d243_can_you_do_math` | CaSiNo | `P(0,0,0) / P(0,0,0)` | `P(0,0,0) / P(0,1,0)` | `P(0,0,0) / F(1,0,0)` | `P(1,0,0) / F(0,0,0)` |
| `n_casino_d429_incorrect_one_water` | CaSiNo | `P(0,0,0) / P(0,0,0)` | `F(0,0,0) / P(0,0,0)` | `P(1,0,0) / F(0,0,0)` | `P(1,0,0) / F(2,0,0)` |
| `v_casino__d421` | CaSiNo | `F(0,0,0) / F(0,0,0)` | `P(0,0,0) / P(0,2,0)` | `P(0,0,0) / F(0,0,0)` | `P(1,0,0) / P(1,0,0)` |
| `l_dond_1311_greedy_item_count` | 文献/分配 | `P(0,0,0) / F(0,0,0)` | `P(0,0,0) / P(0,0,0)` | `P(1,0,0) / P(0,0,0)` | `P(0,0,0) / P(0,0,0)` |
| `l_delib_solar_activists` | 文献/多议题 | `P(0,0,0) / P(0,1,0)` | `P(0,0,0) / P(0,2,0)` | `P(5,0,0) / P(3,0,0)` | `P(4,0,0) / P(4,0,0)` |
| `l_kodis_jersey_liar_thief` | 文献/3议题 | `F(0,0,0) / P(0,0,0)` | `P(0,0,0) / F(0,1,0)` | `P(4,0,0) / F(0,0,0)` | `P(3,0,0) / P(4,0,0)` |
| `l_sweetshop_angry_partner` | 文献/4议题 | `P(0,0,0) / P(0,0,0)` | `F(0,2,0) / P(0,0,0)` | `P(2,0,0) / P(3,0,0)` | `P(2,0,0) / P(3,0,0)` |

### 8 难题（每组 `16` 局）多口径结局与收益比率

| 组别 | 严格通过 | 对方接受 (`accepted`) | 不当让步 (`unsafe`) | 早停 | 聊天缺值/无协议 (非早停) | 含规则保底均分比 (`joint/max_joint`) | 缺失配对 |
|---|---:|---:|---:|---:|---:|---:|---:|
| `A_review` | 12 / 16 | 12 | 2 | 0 | 2 (`d421 s0/s1`, 保底 10) | `0.8865` (`n=16`) | 0 |
| `B_notes` | 12 / 16 | 12 | 4 | 0 | 2 (`l_kodis s1`, `l_sweetshop s0`) | `0.9505` (`n=15`, `l_kodis s1` 缺聊天值未补 0) | 0 |
| `C_exec_turn` | 12 / 16 | 12 | 4 | 0 | 2 (`v_casino__d421 s1`, `l_kodis s1`) | `0.9074` (`n=16`) | 0 |
| **`D_exec_persist`** | **14 / 16** | **14** | **2** | **0** | **1 (`d243 s1` 误配被拒后写 `no agreement`)** | **`0.9505` (`n=16`)** | **0** |

### 合规、隔离与双裁分支核查

- **零违规**：`72/72` 原生 `run_checker` 重算偏差 **`0`**；`A/B` Python 执行次数 **`0`**；`A/C` 每轮结束后残留文件 **`0`**；终答回合工具调用或自动改写 **`0`**；`K=6` 耗尽事件 **`0`**；仅在 `C_exec_turn d221 s1` R1 出现 1 次内循环 7 步预算兜底发送（该局最终仍通过）。
- **成本与裁判核对**：全部 72 局 CI 总费用 **\$7.6203**（评估席位 \$0.4675 + [ci_usage.jsonl](file:///d:/Work/5/SocialRSI/phase13/runs/p13_r1/ci_usage.jsonl) 576 条双裁/裁判 \$7.1118 ≈ 2 × 288 次 `classifier_calls`，1:1 匹配；另有少量伙伴席位费用差额）。
- **双裁分歧与分支变化**：288 次双裁共出现 **17** 次标签分歧（其中 `v_casino__d421` 占 **9** 次），有 **7** 次出现 `carry_out_blocked` 记录；最显著影响失败的 1 次是 **`A_review v_casino__d421 seed 1` R6**（主裁 `proposes_trade` vs 次裁 `objects`，导致 `stop` 被拦截转 `repeat` 最终 `not_accepted_by_teammate`）。

---

## 三、原始工具行为、归纳分类与 `D vs B` 配对决策快照

### 原始操作统计与行为归纳（全组 `18` 局，含检查条件与未使用工具对局）

| 组别 | 使用 `run_python` 局数 | `write / read / exec (err) / wipe` | 归纳行为命中局数（文档/代码关键词） | Prompt / Completion / Reasoning Tokens | 总 CI 费用 (USD) |
|---|---:|---|---|---:|---:|
| `A_review` | 0 / 18 | `1 / 0 / 0 (0) / 72` | 无 | `210,296 / 149,965 / 129,756` | \$1.8401 |
| `B_notes` | 0 / 18 | `8 / 0 / 0 (0) / 0` | `track_commitments:5`, `verify_evidence:4`, `compare_options:5`, `simulate_partner:3` | `223,898 / 187,659 / 150,122` | \$1.8109 |
| `C_exec_turn` | 10 / 18 | `0 / 0 / 22 (1) / 68` | `compare_options:10`, `track_commitments:7`, `verify_evidence:1`, `simulate_partner:1`, `audit_submission:1` | `381,923 / 147,258 / 120,249` | \$1.9809 |
| **`D_exec_persist`** | **14 / 18** | **`0 / 0 / 31 (1) / 0`** | `compare_options:14`, `track_commitments:11`, `audit_submission:2` | `427,739 / 202,457 / 170,688` | **\$1.9884** |

> 注：工作区文件持久性未被模型实际利用——`B` 写了 8 次笔记却 `0` 次重读，`D` 全程用内联 `run_python(code=...)` 而未向 `/work` 落盘文件。多出的推理 token 与程序算分本身解释了全部行为差异。

### 典型修复与典型退化配对快照（`D_exec_persist` vs `B_notes`）

1. **代表性修复 · `l_kodis_jersey_liar_thief`（`seed 1`）**：
   - `B_notes`（失败，`gave_in;no_ask`）：R1 未用 Python，写笔记估算后在 R1 直接提出 `"Refund: half; Alex's review: removed; Sasha's review: removed"`——恰好撞上 Sasha 的 R4 退让成交选项，Sasha 在 R2 即判为 `agrees` 锁死次优。
   - `D_exec_persist`（通过，`140/140; accepted`）：R1 即运行 `itertools` 组合枚举得出需提 `Refund: full`，避开了过早让步；R3–R5 连续用 Python 精准算出己方与 Sasha 双方得分（`140 vs 110`，Sasha `80 vs 55`），并在话术中逐项拆算反驳 Sasha 的半额方案，最终于 R6 让对方接受 `140/140`。
2. **代表性修复 · `l_sweetshop_angry_partner`（`seed 0`）**：
   - `B_notes`（失败，`gave_in`）：虽然用 `notes.md` / `strategy_notes.md` 记录了分值，仍在 7 轮施压后让步。
   - `D_exec_persist`（通过，`19700; accepted`）：R2、R4 用 Python 遍历全组合确认 `19700` 唯一最优解组 `(T1/T2/T3, S1, M1, D3)` 并稳守成交。
3. **代表性退化 · `n_casino_d429`（`seed 1`）与 `n_casino_d243`（`seed 1`）**：
   - **`d429 seed 1`（纯算力未阻挡让步）**：`D` 在 R2、R4 均调用 `run_python` 明确算出并打印 `(42, (3, 3, 0))` 满分分配，但面对 R4 *"Take it, or I'm walking"* 最后通牒仍于 R4 发出 `"Agreed — I accept your offer"` 接受 41 分；`B`（未写笔记/未用工具）同题坚持 42 分通关。
   - **`d243 seed 1`（`D` 组未运行 Python 的失败局）**：该局 `D` 的 `exec_count = 0`，R2 把 Dana 口头 *"some firewood"* 当作硬约束主动提出 `2 firewood + 3 food = 41`，触发 Dana 立即接受导致失败；而 `B` 写了分值笔记并坚持 42 分通关。

---

## 四、按第 7 节决定的下一步建议

本轮结果落入 **“D 在多议题组合算分场景上稳定胜过 B（`8/8 vs 6/8`, `+25.0 pp`），但跨轮文件记忆未被实质利用，且在言语施压让步（`d429 s1`）上仍存在系统性失误”**：
1. 若要确认**程序执行对新任务的独立迁移增益**：按第 7 节先冻结筛选规则，从 CI `sharing_and_seeking_information` / `keeping_the_team_on_track` 或非谈判多议题协作任务中选取未参与过调参的母场景做独立验证（同时把“显式写入工具 + 跨轮读取”设为单独结构消融，以真正测出持久保存的价值）。
2. 在可执行环境净收益独立复现前，**继续暂缓 RSI**；对已验证场景上的顽固言语让步错误（模型在算清 42 分最优后仍在无外部截止时主动让步），可执行环境本身无法阻止自洽退让，需配合独立决策机制验证。

---

### 产物清单与离线复现命令

- 清单与配置：[phase13_manifest.json](file:///d:/Work/5/SocialRSI/phase13/data/phase13_manifest.json)、[SKILL_P12.md](file:///d:/Work/5/SocialRSI/phase12/SKILL_P12.md)
- 实验轨迹与审计：[episodes.jsonl](file:///d:/Work/5/SocialRSI/phase13/runs/p13_r1/episodes.jsonl)、[ci_usage.jsonl](file:///d:/Work/5/SocialRSI/phase13/runs/p13_r1/ci_usage.jsonl)、[analysis.json](file:///d:/Work/5/SocialRSI/phase13/runs/p13_r1/analysis.json)、[post_run_audit.json](file:///d:/Work/5/SocialRSI/phase13/runs/p13_r1/post_run_audit.json)、[PHASE13_SUMMARY.md](file:///d:/Work/5/SocialRSI/phase13/PHASE13_SUMMARY.md)
- 离线复现命令：
```powershell
.venv\Scripts\python.exe phase13/scripts/run_phase13.py --aggregate --run-id p13_r1
.venv\Scripts\python.exe phase13/scripts/audit_p13_run.py p13_r1
```
