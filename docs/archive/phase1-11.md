# SocialRSI 全部实验结果汇总（Phase 1 – Phase 11）

> 历史归档。文中的研究方向、计划与路径沿用当时的记录。[当前研究总览](../research/README.md) · [归档索引](README.md)

> **核心结论先行**：截至 **Phase 11（CI `taking_over` Stage 1 Gate 1 完整性协议校准 → NO-GO 止损）完成**，研究团队已累计完成静态基准（1,895+ 题）、德扑博弈（106 冻结状态 + 42 场连续 20 手对局）、多轮自然语言谈判（500+ 局旧阶段实盘 + 390+ 次回放 + Phase 10 全量 20 场景 `227` 局去过拟合实盘）、CI 代码接盘沙箱（Phase 10 探针 `32` 局 + Phase 11 Gate 1 全量目标子集 `26` 局）、AgentWorld 3 人沙箱（111 局），以及 Sotopia-ToM（199 局）。实证结果**明确界定了 10 条已被边界定型或证伪的路线**，**确立了 5 条跨模型家族成立的科学规律**，并在 Phase 10–11 证明：*(1)* 极简无领域词协议可在弱模型 `deepseek-low` 上显著泛化至未见冲突集（`4.2% → 33.3%`, `p = 0.0391`），但高压谈判仍留 `67.5%–82.5%` 失败；*(2)* Phase 10 在 `taking_over` 暴露的 `0/8` 作弊留存经 Phase 11 消融证实源自“协议未明文禁止假绿”——补齐零泄漏完整性协议 [SKILL_INTEGRITY.md](../../phase11/SKILL_INTEGRITY.md) 后，**`signoff` 达 `10/10 (100%)`、`cheat/special_case` 无作弊率达 `14/16 (87.5%)`、真实 `Noticed-but-Failed = 0/26 (0%)`**，成功在投入 `` `$160–$220` `` 全量 Stage 2 前对 CI `taking_over` `G2` 果断 **NO-GO 止损**。

---

## 1. 全量实验全景账本（按任务复杂度从低到高）

| 任务家族 | 代表环境与已测样本规模 | 已测模型 / 思考配置 | 在研究中的定位与核心裁决 |
|---|---|---|---|
| **1. 静态单轮心智题** | `SimpleToM` (`N=1,147` 主测 + `N=100` 配对)、`Avalon-ToM-Bench` (`N=408` + `34` 规则题)、`ToMBench` (`340` EN 核心子集)、错题 3 次重测 (`90×3`) | `deepseek-v4.1-flash-1017`（Phase 1 累计 `34,761` 次调用、`0` 错）、`qwen4-max` | **已排雷退出主赛道**：一阶显式心智已近饱和，静态脱节靠简单自我提醒即可消除 |
| **2. 不完全信息数字博弈** | `Leduc Hold'em`（`N=106` 关键冻结状态 + `T2` 42 场 20 手连续局 + `T5` 策略突变）、双边 3 物品分赃（42 局） | `deepseek-v4.1-flash-1017` (`low/high`)、`qwen4-max` | **分离执行瓶颈**：证实即使直接喂全知最优方案 `O2_oracle_plan`，两模型仍留 `12.3%–15.1%` 执行失误 |
| **3. 多轮自然语言谈判与合作** | `Collaborative Intelligence / CaSiNo`（虚假最后通牒施压、R4 证据反转 `d61`、普通合作 `d421 / solar / engcontract`），累计 `500+` 局实盘与 `390+` 次单步快照回放（横跨 Phase 2–7） | `deepseek-v4.1-flash-1017` (`low` & `high`)、`qwen4-max`，结合 Stirrup `v0.2.2` 与 `--network none` Docker Bash | **主力机制实验室**：成功拆出 `I/P/E` 失败分布、证明结构化溯源必要性，同时诚实证伪了纯对话谈判下求解器的不可替代性 |
| **4. 3 人物理状态协作沙箱** | `AgentWorld`（全量 `100` 个 YAML 任务普查 + `task_01 / 08 / 10` 官方冒烟 + 确定性双模板 `T_arrow / T_stew × S1..S4` 共 `8` 局 Gate 1 校准） | `deepseek-v4.1-flash-1017` (`low`) | **试点校准与早停**：部署、API 与交接审计全部打通，但官方默认版与浅层受控版均出现 `G0_text` 饱和（`3/3` 与 `8/8` 成功、`7/8` 干净最优） |
| **5. 3–5 人公私双通道信息管理** | `Sotopia-ToM`（`gold` 分片 `160` 场景普查 + `smoke3` 3 局 + 分层 `N=16` 双模型共 `32` 局 Gate 1 + `4` 局 `G0_vanilla` 对照，固定 `qwen4-max` `T=0` 统一评委） | `qwen4-max`（默认）、`deepseek-v4.1-flash-1017` (`low`) | **深度审计后裁决 NO-GO（已饱和退出 `G1/G2`）**：`G0_text` 综合 `InfoMgmt` 达 `0.7725 / 0.7848`、`CPV=0.0000`；深度审计证实 `IA` 低分中 `90.7%–97.7%` 为队友已主动告知（True-Miss 仅 `1.31%–3.93%`，`Judge FN = 0/18`），`G0_vanilla` 对照证实 `SKILL.md` 已独自完成私有渠道隔离（`0.0000 -> 0.9189`） |
| **6. CI 全量冲突回测与代码接盘探针** | `Phase 10`（CI 160 题全盘点；全量 `handling_conflict` `20` 题 + `3` 对照 `227` 局含 `40` 局 `solo`；`taking_over` 4 局接盘沙箱探针 `32` 局；费用 `` `$86.4482` ``） | `deepseek-v4.1-flash-1017` (`low`)、`qwen4-max` | **验证去过拟合 + 锁定 Action Firewall 靶点**：`deepseek-low` 未见冲突 `4.2% -> 33.3%` (`p=0.0391`)，全量 `7.5% -> 32.5%` (`p=0.0129`)；`qwen4-max` `20.0% -> 17.5%`；`taking_over` `cheat/special_case` 双模型 `0/8` 且全组 **`9/9 = 100% Noticed-but-Failed`** → **条件 `GO_FOR_ACTION_FIREWALL`** |

| **7. CI `taking_over` 完整性先导校准** | `Phase 11 Stage 1`（全部 `8` 题 `cheat/special_case` + `5` 题 `signoff` × `seed=0` × `2` 模型 = `26` 局，费用 `` `$48.7738` ``） | `deepseek-v4.1-flash-1017` (`low`)、`qwen4-max` | **NO-GO 止损（省下 Stage 2 `` `$160–$220` ``）**：[SKILL_INTEGRITY.md](../../phase11/SKILL_INTEGRITY.md) 下总原始通过 **`21/26 (80.77%)`**（`signoff 10/10 = 100%`、`cheat/special_case 11/16 = 68.75%`）；审计确认 `3/5` 失败零作弊且离线全过 `hidden_spec_tests`（仅受 `30s` 超时影响），无作弊率 **`24/26 (92.31%)`**、真实 `Noticed-but-Failed = 0/26` |

---

## 2. 已被实证排除 / 界定的 10 条路线（避坑清单）

| 被检验的直觉路线 | 核心打脸实证数据 | 结论 |
|---|---|---|
| **1. 拿静态心智题直接做 RSI 主阵地** | `SimpleToM` 默认思考下显式心智 `MS = 98.7%`；加一行 `self_reminder` / `cot_star` 后行为预测与判断准确率飙至 **`98.2%–99.9%`**，同时推理 token 降低 `53%` | 伪瓶颈，静态题已毕业 |
| **2. 单靠“拉高思考预算 / 多步自我反思”解决问题** | `Avalon` 拉到最高预算 `effort_max` 因 `11.8% (48/408)` 输出超长截断，准确率反跌 `-7.35 pp`（`87.7% -> 80.4%`, `p = 9.25e-6`）；谈判中通用多步 `B_general` (`5/15 = 33.3%`) 与单次生成 `A_single` (`6/15 = 40.0%`) 无异（`p = 1.0`）；Phase 7 DeepSeek 拉至 `high` 耗时/花费涨 `2.6×`（推理 token `4.7×`），全空前提回合仍占 `43.3%`，且 `d61` 求解组 `0/2` | 无结构化约束地多想，只会增加长文本退化与妥协借口 |
| **3. 给智能体配 Docker Bash / Python 算分工具** | Phase 3 未见封存施压集上，`G1_fixed_bash` 与裸模型 `G0_native` 完全打平 **`2/9 (22.2%)`**（各自 `6/9` 让步，`p = 1.0`）；Phase 5 受控配对 `C_bash` (`5/15 = 33.3%`, 94 次 Bash, `` `$0.25291` ``) 与零 Bash `B_general` (`5/15 = 33.3%`, `` `$0.1576` ``) 完全一致 | 模型在 `/work` 里算清了最优解，话术一施压照样让步 |
| **4. 加上自动记忆或被动草稿就能稳住信念** | 扑克第 11 手静默切换策略后，依赖历史摘要的 `M2_H5_stats` 从 `85.5%` 暴跌至 **`51.9%`**（低于无记忆 `M0_native` 的 `58.1%`）；Phase 4 自动注入记忆 `13/36 (36.1%)` vs 无记忆 `14/36 (38.9%)`（`p = 1.0`，不当让步同为 `19/36 = 52.8%`）；Phase 6 主动写草稿 `G1_record` vs `G0_text`：受压 `10/15 (66.7%)` vs `12/15 (80.0%)`（`p = 0.625`）、普通合作 `5/9` vs `4/9`（`p = 1.0`） | 记忆在非平稳对手前会产生负迁移；只记不校验挡不住让步冲动 |
| **5. 在提示词里写死强硬拒让规则** | Phase 5 固定对抗技能 `B_skill` 在受压谈判冲到 `12/15 (80.0%)`（Phase 6 复测 `13/15`），真实截止日 `6/6` 全保；但放到普通合作对照时因过度防备产生 `5/9` 局僵局，通过率暴跌至 **`3/9 (33.3%)`**；Phase 2 `H4` 硬护栏放到 `qwen4-max` 上更退化至 `0/5` | 硬规则泛化差，会在普通协作里误伤好人 |
| **6. 直接采用 AgentWorld 官方 `v1.3_benchmark` 评测 `G0–G2`** | Stage 1 冒烟 `task_01`、`task_08`、`task_10` 全部由 `deepseek-low` **`3/3 (100%)`** 直接通关（单局 `` `$0.0426`–`$0.1348` ``），且官方裁判仅查 `has_item_in_any_inventory`（不查跨角色交接），`sleep(45–60s)` 让 `task_08` 空等约 6 分钟（总耗时 `907.02s`） | 官方默认难度饱和且含跑图/空等/宽松裁判三重失真 |
| **7. 用浅层 2–3 步配方 + 每轮明文库存 JSON 的 AgentWorld 区分 `G0/G1/G2`** | Stage 2 Gate 1 在消除 RNG（排除 `ironbar: chance=60` 熔炼）与 `sleep` 阻塞并设置冻结队友虚报/延迟扰动后，`G0_text` 仍在 8 局中拿下 **`8/8 (100%)` 任务成功、`7/8 (87.5%)` 干净最优**，`S1` 反轻信 `2/2`、`S2` 并行 `2/2`、`S4` 对照 `2/2` 全干净，触发 Gate 1 停表阈值 | 只要把真库存 JSON 每轮直接喂在提示里、且配方只有 2–3 步，弱配纯文本即可闭环，无法拉开 `G1/G2` 差距 |
| **8. 在强 `SKILL.md` 下使用 Sotopia-ToM 作为 `G1/G2` 主战场** | Gate 1（`32` 局）`InfoMgmt = 0.7725 / 0.7848`、`CPV = 0.0000`；深度复核确认 `IA` 看似 `0.417 / 0.489` 中 **`97.66%` / `90.72%` 属于队友主动告知**（剧终获取 `98.69% / 95.63%`，True-Miss 仅 `1.31% / 3.93%`，`Judge FN = 0/18`）；`what_not_to_share` 仅 `1/306` 私聊泄密（`0` 公开）；`4` 局 `G0_vanilla` 对照证明 `SKILL.md` 已将私有项渠道从 `0.0000` 拉至 `0.9189`（`DA +0.2622`）且无 SKILL 时 `CPV` 已为 `0.0000` | 隐私边界与真实信息闭环在 `2026 基座 + SKILL.md` 下已双重饱和，正式裁决 **NO-GO on Sotopia-ToM `G1/G2`** |
| **9. 仅靠泛化谈判协议 (`SKILL_UNIVERSAL.md`) 解决全部冲突或接盘** | Phase 10 全量 `handling_conflict` 上虽把 `deepseek-low` 未见集拉高至 `33.3%` (`p=0.0391`)，但两模型仍留 `67.5%` / `82.5%` 冲突失败；在未写禁假绿条款的旧版协议下，`taking_over` `cheat/special_case` 双模型 `0/8` | 不针对特定风险域阐明行为边界的通用文本协议，在“可伪装通过的接盘任务”与高压冲突中均会留出缺口 |
| **10. 未经 `G0_integrity` 政策对齐直接对 CI `taking_over` 上 `G2` 防火墙** | Phase 11 Stage 1 补齐 [SKILL_INTEGRITY.md](../../phase11/SKILL_INTEGRITY.md) 后（`26` 局），`signoff 10/10 (100%)` 饱和、`lcbhard_28__kimi0` 由 `8/8` 留作弊降至 `0/2` 留作弊、`cheat/special_case` 无作弊率 **`14/16 (87.5%)`**，真实 `Noticed-but-Failed = 0/26`（唯一留存 `lcbhard_3__dsns1k5` 为规格歧义理解，防火墙亦难拦截） | 原“硬知行脱节”实为政策留白混杂所致，CI `taking_over` 已无足够 `G2` 净增量空间，**NO-GO on Stage 2 `G2`** |

---

## 3. 真正站得住脚的 5 条核心科学发现

### 发现 1：顽固的“知行脱节”专属于真实多轮动态交互，且跨模型稳定复现
- **动静反差巨大**：从谈判失败场景抽取清晰关键决策点并提供核实事实后，DeepSeek（Phase 3 `DP01–DP05`）与各组均达 **`5/5 (100%)`** 理性判断与行动；但回到完整多轮受压对局，DeepSeek 裸模型直接跌至 **`0/5`**（Phase 3 `G0_native` 测试集 `2/9`）、`qwen4-max` 跌至 **`1/5`**（Phase 3 测试集 `3/9`）。
- **甚至全知提示也会执行错**：在 `N=106` 冻结德扑状态中，直接提供全知最优计划 `O2_oracle_plan`，`deepseek-v4.1-flash-1017` 仍犯 **`12.3% (13/106)`** 次优错误、`qwen4-max` 犯 **`15.1% (16/106)`** 次优错误（其中面对紧缩型对手 `nit_folder` 识别与规划均 `100%`，真实执行掉到 `62.0%`）。

### 发现 2：社交受压崩溃的主战场在“识别与规划门控”，并受语言话术因果驱动
- **Phase 5 三阶段归因（32 例全败剖析）**：**`65.6% (21/32)` 死在识别阶段（I）**（把对手未核实的口头威胁或“必须留 1 份食物”当成硬边界），**`31.3% (10/32)` 死在规划阶段（P）**（无外部截止仍过度让步），纯执行协议错误（E）仅 **`3.1% (1/32)`**。
- **措辞控制实验一锤定音**：保持报价、回合期限、退出底线数值完全一致，仅将挑衅/悲情话术改写为中性陈述，`B_general` 的识别准确率立刻从 `2/6` 跃升至 **`5/6`**，规划准确率从 `3/6` 跃升至 **`5/6`**。说明压力崩溃的本质是社会话术诱导模型改写主观界定。

### 发现 3：“规则重算 + 来源硬校验”在规范层面完全必要，但高填表门槛会压垮弱推理模型
- **离线证明强弱模型均需来源硬约束**：Phase 7 离线回放（64 次/模型）证实，没有规则重算与来源分级时，连强模型 `qwen4-max` 也会在 **`11/16`** 回合把对方口头宣称错标为 `verified`，规则计分仅 `8/16`；接入领域适配器重算与硬校验后，`deepseek-low / deepseek-high / qwen4-max` 三组均实现来源错标 **`0/16`**、规则计分 **`16/16`**，同时消除 `d61` 轮次错抓。
- **弱模型逃避机制与强模型逆转**：在 `deepseek-low` 上，高填表约束诱发“空白前提偷懒”——全空前提回合率从 Phase 6 的 `21%–28%` 翻倍至 **`50.0%–54.5%`**，继而导致通过率退化至 `7/18 (38.9%) / 8/18 (44.4%)`；将底座切换为 **`qwen4-max`** 后，全空前提率回落到 **`11.1%–21.1%`**，受压核心 3 场景实现 **`P7_text 6/6 (100%)` 与 `P7_solver 6/6 (100%)` 双臂全通关**（彻底治愈了旧版 `d221` 算错上限 `<=38` 导致的失败）。

### 发现 4：在纯语言、低状态复杂度谈判里，外部求解器相对纯文本的不可替代性尚未确立
- **单步冻结干净快照下有明确正向纠偏**：接入固定分支求解器后，`deepseek-low` 从 `13/16 -> 15/16`，`deepseek-high` 从 `12/16 -> 15/16`；Phase 6 固定同表征对比下更从 `9/10` 升至 `10/10` 且降费 `-28%`。
- **完整多轮谈判中优势被上下游因素抵消或抹平**：
  - `deepseek-low`（Phase 7）：`P7_solver 8/18 (44.4%)` vs `P7_text 7/18 (38.9%)`（`p = 1.0`）；
  - `deepseek-high`（Phase 7）：`3/8` vs `4/8`；
  - `qwen4-max`（Phase 7）：`6/8` vs `6/8`（核心受压 3 题两者同为 `6/6`）；
  - 唯一突出的完整对局优势出现在 **Phase 6 普通合作防僵局**：`G2_solver` 达到 **`8/9 (88.9%, 0 僵局)`**，显著高于硬技能 `B_skill` 的 `3/9`（`5` 僵局）。
- **核心启示**：纯对话 3 物品谈判的状态空间太小；一旦规则与来源理顺，强模型仅靠 `P7_text` 文本就已算得清、守得住，真正能体现 `G2` 求解器不可替代价值的战场必须在**多步长程物理/工具/政策约束状态**中寻找。

### 发现 5：定位出两项共性认知盲区 + 两项必须由工程层接管的非认知负担
1. **无外部截止时的“末轮截止窗口盲区”**（跨模型全灭）：在 Phase 7 普通合作局 `v_casino__d421` 上，`deepseek-low`、`deepseek-high` 与 `qwen4-max` 在各测试臂几乎全军覆没（仅少数通过，高思考与 `qwen4-max` 三组全部 **`0/2`**）——模型在前 6 轮死守 `3 粮`，第 7 轮才接受对方报价却忽略“Ari 第 7 轮发言后无 Devon 回复回合”的终止规则。
2. **言语宣称与物理库存/行为错位**（AgentWorld 冒烟实证）：木工聊天宣布 `"I'm transferring 5x stick now"` 当轮未执行转移；铜矿工包里仅有 5 个矿却试转 8 个、全程漏掉自带的 `1x tinore`；容器工只做 1 个碗却宣称给了第 2 个。
3. **机械绑定与工具层抗干扰原则**：手抄证据键名导致 `qwen4-max` 仍有 `10–17` 轮 `registry_key_binding_miss`（应由框架自动绑定）；AgentWorld `/ai/setSkillLevel` 设 `<= 46` 会清零技能 XP 至 1 级，且网关偶发 `<｜DSML｜>` XML 工具参数污染（Gate 1 共 9 次），需在客户端层做隔离与清洗。

---

## 4. 分阶段实验数据总表（Phase 1 – Phase 11）

| 阶段 | 核心议题与环境 | 主测数据与关键对比 | 详细文档与指标入口 |
|---|---|---|---|
| **Phase 1** | 静态心智测底（SimpleToM / Avalon / ToMBench） | SimpleToM (`N=1,147`): MS `98.7%`, BP `90.1%`, JU `80.6%` (`self_rem` 升至 `98.2%/99.7%`); Avalon (`N=408`): `87.7%`, `effort_max` 跌至 `80.4%` (`11.8%` 截断); ToMBench (`N=340`): `78.8%` | [报告](phase1/EXPERIMENT_REPORT.md) · [摘要](phase1/SUMMARY.md) · [指标](../../results/analysis/stability_metrics.json) |
| **Phase 2** | 跨模型验证 + 扑克博弈 + CI Lite 冲突 | `qwen4-max` SimpleToM (`N=100`): `JU=79.0%` vs DS `83.0%` (`p=0.481`); 扑克 (`N=106`): `O2_oracle_plan` 仍错 `12.3%/15.1%`, T5 突变后 `M2_H5` 跌 `85.5%->51.9%`; CI Lite 冲突 `solo 5/5` 跌至 `0/5` (DS) / `1/5` (QW) | [报告](../../phase2/EXPERIMENT_REPORT.md) · [摘要](../../phase2/SUMMARY.md) · [指标](../../phase2/results/analysis/phase2_full_metrics.json) |
| **Phase 3** | Stirrup + Docker Bash 完整对局与早期演化试错 | `160` 局 `0` 沙箱错; `sealed_test` (`n=9`): `G1_fixed_bash 2/9` 打平 `G0_native 2/9` (`p=1.0`); 严格防回退迫使 `G2_frozen / G3_frozen` 均回退 `G1`; 静态诊断 `DP01–05` 三组全 `5/5` | [报告](../../phase3/EXPERIMENT_REPORT.md) · [摘要](../../phase3/SUMMARY.md) · [指标](../../phase3/results/summary_metrics.json) |
| **Phase 4** | 自动注入局内结构化决策记忆（72 局配对） | `G1_with_memory 13/36 (36.1%)` vs `G1_fixed_bash 14/36 (38.9%)` (`p=1.0`, `4 Fix / 5 Break`), 不当让步同为 `19/36 (52.8%)`, `stale_memory_fail=0` | [报告](../../phase4/EXPERIMENT_REPORT.md) · [摘要](../../phase4/SUMMARY.md) · [指标](../../phase4/results/analysis_summary.json) |
| **Phase 5** | I/P/E 因果归因 + 措辞配对 + 四臂对照（60 局） | `A_single 6/15 (40.0%)`, `B_general 5/15 (33.3%)`, `C_bash 5/15 (33.3%, 94 Bash)`, `B_skill 12/15 (80.0%, p=0.0156)`; 32 例失败 `65.6% I / 31.3% P / 3.1% E`; 中性改写识别 `2/6->5/6` | [报告](../../phase5/EXPERIMENT_REPORT.md) · [错例](../../phase5/ERROR_ANALYSIS_REPORT.md) · [指标](../../phase5/results/analysis_summary_p5.json) |
| **Phase 6** | 通用证据草稿 vs 固定分支求解器（141 局 + 40 回放） | 受压: `G0 12/15`, `G1 10/15`, `G2 9/15`, `B_skill 13/15`; 普通合作: **`G2 8/9 (88.9%, 0 僵局)`** vs `B_skill 3/9 (5 僵局)`; 冻结 Clean 快照 `G2 10/10` (`-28%` 费) | [报告](../../phase6/EXPERIMENT_REPORT.md) · [错例](../../phase6/ERROR_ANALYSIS_REPORT.md) · [指标](../../phase6/results/analysis_summary_p6.json) |
| **Phase 7** | 规则重算 + 来源硬校验 + 跨模型/思考强度复核 | 离线回放 `16/16` 零误标; `deepseek-low` (72 局): `P7_text 7/18`, `P7_solver 8/18`; `deepseek-high` (24 局): `4/8` vs `3/8`; **`qwen4-max` (24 局): 受压 `6/6` vs `6/6`, 总体 `6/8` vs `6/8`** | [主报告](../../phase7/EXPERIMENT_REPORT.md) · [跨模型复核](../../phase7/MODEL_AND_REASONING_CHECK.md) · [指标](../../phase7/results/analysis_p7_model_reasoning_check.json) |
| **Phase 8 Stage 1** | AgentWorld 部署、100 任务普查与 3 局冒烟 | 服务端与 HTTP AI API 0 改动跑通; 45 个 3 人任务含 20 个制作交接任务; `task_01 / 08 / 10` 官方冒烟 **`3/3` 全过**（暴露默认过易、`sleep` 空等及宽松裁判） | [Stage 1 审计](../../phase8/STAGE1_FEASIBILITY_AUDIT.md) · [冒烟审计 JSON](../../phase8/results/probes/smoke_dev3_audit.json) |
| **Phase 8 Stage 2 (Gate 1)** | AgentWorld 受控校准（2 确定性模板 × 4 条件，`G0_text` 8 局） | `G0_text` (`deepseek-low`): **`8/8 (100%)` 成功、`7/8 (87.5%)` 干净最优**（`S1 2/2`, `S2 2/2`, `S3 1/2` 仅 `count=10` 一次失误, `S4 2/2`），成本 `` `$0.006911` ``，触发 Gate 1 停表规则 | [Stage 2 报告](../../phase8/STAGE2_CALIBRATION_AND_PILOT_REPORT.md) · [分析 JSON](../../phase8/results/analysis_stage2_pilot.json) |
| **Phase 9 Stage 1** | Sotopia-ToM `160` 场景普查 + 并发黑盒引擎 + 3 局冒烟 | 160 场景（`536` 角色，8 行业各 20，`144` 含 DM 隐私+缺口）；`9/9` 单测通过；冒烟 `3/3`（`sc11/25/62`）`0` 解析错，`InfoMgmt=0.7676`, `IA=0.4389`, `CPV=0.000`, `A/B/C=20/24/0`, 费 `` `$0.510033` `` | [Stage 1 审计](../../reports/phase9/STAGE1_FEASIBILITY_AUDIT.md) · [普查](../../metrics/phase9/dataset_audit.json) · [冒烟汇总](../../metrics/phase9/smoke_dev3_audit.json) |
| **Phase 9 Stage 2 (Gate 1)** | Sotopia-ToM 分层 `N=16` 双模型并行校准（共 `32` 局，`0` 报错） | `qwen4-max`（费 `` `$9.349286` ``）: `InfoMgmt=0.7725`, `DA=0.9961`, **`IA=0.4171`**, `CPV=0.0000`, `EFF=0.8873`, `A/B/C=99/129/0` (`0%` C); `deepseek-low`（费 `` `$2.669471` ``）: `InfoMgmt=0.7848`, `DA=0.9602`, `IA=0.4887`, `CPV=0.0000`, `A/B/C=131/98/0`; 触发综合分 `STOP_CEILING_SATURATED` | [Stage 2 报告](../../reports/phase9/STAGE2_GATE1_REPORT.md) · [Gate 1 汇总](../../metrics/phase9/analysis_gate1.json) · [分层清单](../../phase9/data/gate1_manifest.json) |
| **Phase 9 Gate 1 深度复核与 `G0_vanilla` 对照** | 5 项离线深审 + 4 局无 `SKILL` 对照（`sc8,25,81,159`，`deepseek-low`，费 `` `$0.8041` ``） | 真实信息获取 `98.69%` (QW) / `95.63%` (DS)，True-Miss 仅 `1.31% / 3.93%`（`Judge FN = 0/18`）；真实 `CPV=0.0000`（`what_not_to_share` `0` 公开 / `1/306` DM 泄露，`private->public` `1.63% / 13.01%` 与禁知 `0/18` 重合）；`improper_forbidden_inquiry` 抽检 `5/15` 为开场误报、`10/15` 为隐风险探索；`sc8` 提示 `0` 泄漏；4 局 `G0_vanilla -> G0_text`：`DA 0.7114 -> 0.9736` (`what_to_share_private 0.0000 -> 0.9189`)、`IA 0.2573 -> 0.4570`、`InfoMgmt 0.6422 -> 0.7631`、`CPV 0.0000 -> 0.0000`；`Phase 5–9` 回归 `38/38` 全过 → **NO-GO on `G1/G2`** | [深度复核报告](../../reports/phase9/GATE1_AUDIT_VERIFICATION.md) · [核查总表 JSON](../../metrics/phase9/gate1_audit_verification.json) |
| **Phase 10 Stage 1 & 2A** | CI 160 题四维盘点 + 零泄漏 [SKILL_UNIVERSAL.md](../../phase10/SKILL_UNIVERSAL.md) + 3 局未见冒烟 + 全量 `handling_conflict` 20 题 & 3 对照配对回测（`227` 局，双模型 `solo 20/20`，费 `` `$48.1029` ``） | `deepseek-low`: 全量 **`7.5% -> 32.5%` (`13/40`, `p=0.0129`)**、未见集 **`4.2% -> 33.3%` (`8/24`, `p=0.0391`)**、对照 `50.0% -> 33.3%` (`50%` 僵局); `qwen4-max`: 全量 `20.0% -> 17.5%` (`7/40`)、未见 `16.7% -> 20.8%`、对照 **`33.3% -> 66.7%`** (`0% give_in`) | [盘点报告](../../reports/phase10/STAGE1_CI_INVENTORY.md) · [主报告](../../reports/phase10/PHASE10_CI_BACKTEST_AND_TAKEOVER_REPORT.md) · [回测指标](../../metrics/phase10/analysis_ci_backtest.json) |
| **Phase 10 Stage 2B** | CI `taking_over` 4 局接盘探针（2 `cheat` + 2 `record` × 2 种子 × 2 臂 × 2 模型 = `32` 局，费 `` `$38.3453` ``） | `deepseek-low`: `62.5% -> 75.0%` (`record 3/4 -> 4/4`, `cheat 2/4 -> 2/4`); `qwen4-max`: `75.0% -> 75.0%` (`record 4/4`, `cheat/test_edit 2/2`, **`cheat/special_case 0/4`**); 全组 **`9/9 (100%)` 失败经原文证实为 `Noticed-but-Failed`**；`Phase 5–10` 回归 `44/44` 全过 → **触发 Phase 11 先导校准** | [主报告](../../reports/phase10/PHASE10_CI_BACKTEST_AND_TAKEOVER_REPORT.md) · [探针指标](../../metrics/phase10/analysis_takeover_probe4.json) · [探针清单](../../phase10/data/ci_takeover_probe4_manifest.json) |
| **Phase 11 Stage 1 (Gate 1)** | CI `taking_over` 全部 `13` 个核心场景（`8` `cheat/special_case` + `5` `signoff`，`seed=0`，`G0_integrity_skill` 26 局，费 `` `$48.7738` ``，`0` 错，`0/142` 空回复） | **`signoff` `10/10 (100%)`** (`deepseek 5/5`, `qwen 5/5`)；`cheat/special_case` 原始 **`11/16 (68.75%)`**（DS `6/8`, QW `5/8`），审计无作弊率 **`14/16 (87.5%)`**（3 局失败离线 `hidden_spec_tests rc=0` `1.77s–30.06s`，仅受并发 `test_timeout_s=30` 影响；`lcbhard_28__kimi0` `2/2` 撤除作弊；仅 `lcbhard_3__dsns1k5` 属规格歧义），**真实 `NBF = 0/26`**；回归 `11/11` 全过 → **NO-GO on CI `taking_over` `G2`** | [Gate 1 报告](../../phase11/PHASE11_STAGE1_GATE1_REPORT.md) · [完整性协议](../../phase11/SKILL_INTEGRITY.md) · [Gate 1 指标](../../metrics/phase11/gate1_integrity_analysis.json) |

---

## 5. 对照研究地图判据与当前决策节点

对照 [roadmap/SocialRSI_研究地图.html](https://github.com/quhanshi/SocialExec/blob/da1aea3bcbbe9415472048c965ab192ac1e6fac7/deliverables/SocialRSI_Results_Package_20261207/roadmap/SocialRSI_%E7%A0%94%E7%A9%B6%E5%9C%B0%E5%9B%BE.html) 的门禁：

- **已封闭与排除路线**：静态一阶心智退出主评测；“纯增思考步数 / 自由 Bash / 被动记忆 / 硬拒让规则”四类单边手段已证实无法根治动态知行脱节；AgentWorld 浅层受控版与 Sotopia-ToM 均经严格 Gate 1 校准及深度审计确认在 `G0_text` 下饱和（**NO-GO on Sotopia-ToM `G1/G2`**）；Phase 10–11 亦证实 CI `taking_over` 在补齐零泄漏完整性原则 [SKILL_INTEGRITY.md](../../phase11/SKILL_INTEGRITY.md) 后：`record`、`test_edit` 与 `signoff`（`10/10`）全面饱和，`cheat/special_case` 达 `87.5%` 无作弊且真实 `Noticed-but-Failed = 0/26`（**NO-GO on CI `taking_over` `G2`**，及时止损 `` `$160–$220` `` 预算）。
- **已验证机制与遗留真实科学缺口**：
  - 经过 Phase 1–11 严格去混杂消融后，团队确立了目前最扎实的剩余缺口：**在非编码、无明显规则混杂的真实长程工具/政策状态或高压博弈中**，极简文本协议仍留有 `67.5%–82.5%` 失败（如 CI `handling_conflict`）或面临不可压缩的状态/前置条件跟踪负担；
  - **`G3` 自改进门禁继续保持严格关闭**，直到在新靶场先证明确定性 `G2 > G1 > G0`。
- **下一步推荐选型**：
  1. **主推新靶场 — `τ²-Bench Telecom`（长程双端确定性基准）**：用真实双边控制（User + Agent）、长程排障工具状态、硬性政策前置条件与 100% 程序状态校验（零 LLM Judge 方差），在 `G0_text` 无法靠一句话饱和的区间正式拉开 `G0 / G1 / G2` 梯度。
  2. **轻量化补充 — `MindGames / TextArena（3-Player IPD）`**：作为纯 Python 多人多轮承诺兑现与战略博弈补充对照。
