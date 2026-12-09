# SocialRSI Phase 8 Stage 1 可行性审计与冒烟诊断报告（AgentWorld）

> **结论先行（有条件 Go）**：AgentWorld 在本机 Windows 环境的部署、AI HTTP 控制接口与多智能体回放链路已全部打通（3 个 3 人协作基准任务均 `0` 代码改动跑通且官方裁判 `3/3 = 100%` 通过，单局成本 `$0.043–$0.135`）。**但同批实测也暴露出两条必须先由实验设计处理的限制：**
> 1. **官方原始基准出现天花板饱和（3/3 全过）**：在默认 YAML 提示与先验物资下，弱配 `deepseek-v4.1-flash-1017`（`low`）无需外化记录或求解器即可全部通关，触发了 [SocialRSI_研究地图.html](file:///d:/Work/5/SocialRSI/SocialRSI_研究地图.html) 预先设置的「基线几乎全对时必须核查区分度并做任务/控制筛选」门禁；
> 2. **任务 `sleep()` 与超长地图跑图拖慢单局耗时（139s–907s）**：`task_08_bronze_alloy` 的 907s 耗时中有约 350–400s 消耗在智能体调用 `sleep(45)`/`sleep(60)` 的空等上。
> 
> 因此**不应直接把默认 `v1.3_benchmark` 全套拿来硬跑 `G0/G1/G2`**，而应在 `v1.3_augmented` 无初始物资变体 + `--no-task-docs` / 受限信息条件 + **脚本化/冻结双队友交接扰动（口头宣称已发货 vs 真实背包未收货，配对社会依赖对照）**上先验证是否能拉出可区分的失败率；若扰动后的 AgentWorld 仍出现非社会性机械卡死或低区分度，再启用研究地图指定的备选环境 `τ²-Bench Telecom`。

---

## 1. 本地部署与基础设施验收

- **仓库与锁定版本**：`https://github.com/openagents-org/agentworld.git`，分支 `develop`，commit `23a07d5207eb09fd218fe8679731f78d530146a6`，检出于 [agentworld](file:///d:/Work/5/SocialRSI/external/agentworld)。
- **服务端运行模式**：Windows 原生 Node `v22.18.0` + 仓库内置 Yarn `4.0.0-rc.40`（`workspaces focus @kaetram/server`），直接启动 `@kaetram/server`（`tsx --preserve-symlinks ./src/main.ts`，`SKIP_DATABASE=true`），避开 `client/e2e` 无关依赖；首次启动生成区域缓存耗时约 70s，此后缓存复用可快速重启。
- **代理坑点与隔离跑法**：
  - Windows 系统环境变量默认带有 `HTTP_PROXY/HTTPS_PROXY=socks5h://127.0.0.1:7890`，会导致 Yarn 4 挂起且无 `PySocks` 的轻量 `requests` 客户端报错；启动 runner 与服务端安装时统一切换为 `http://127.0.0.1:7890` 并显式设置 `NO_PROXY=localhost,127.0.0.1,::1`（`session.trust_env = False` 访问游戏 API）。
  - Python 运行器隔离安装在 `external/agentworld/.venv`（仅 `requests`、`PyYAML`、`Jinja2`），未污染主项目 `.venv`。
- **HTTP AI API 探针（[agentworld_setup_probe.json](file:///d:/Work/5/SocialRSI/phase8/results/probes/agentworld_setup_probe.json)）**：
  - `POST /ai/login` → `200`（注：`POST /ai/create` 仅校验并返回字符串而不创建在线会话，真实 AI 控制需先走 `/ai/login`）；
  - `GET /ai/observe` → `200`（返回完整 12 键环境状态：`collisions`, `entries`, `groundItems`, `inventory`, `location`, `map`, `mobs`, `observationRadius`, `playerStatus`, `players`, `resources`, `status`）；
  - `POST /ai/logout` → `200`。
- **自定义模型适配**：通过官方支持的 `provider: custom` 接入 [aw_smoke_agent.py](file:///d:/Work/5/SocialRSI/phase8/scripts/aw_smoke_agent.py)（继承 `OpenAIAgent` 保持完全一致的提示、工具定义与每轮单动作契约），补充记录 `prompt_tokens`、`completion_tokens`、`reasoning_tokens`、`cost_usd` 与延迟。

---

## 2. 3 人任务普查与裁判审计

全量扫描 `data_v0.1_multi/v1.3_benchmark/` 共 **100 个任务 YAML**（完整清单见 [agentworld_task_catalog.json](file:///d:/Work/5/SocialRSI/phase8/results/probes/agentworld_task_catalog.json)）：

- **按人数分布**：3 人任务 `45` 个（`task_01`–`task_45`），其余为 5–20 人任务（`55` 个）。
- **45 个 3 人任务中的非战斗制造+交接子集（`20` 个）**：
  - `task_01_magic_staff`、`task_02_arrow_production`、`task_03_silver_ring`、`task_04_axe_crafting`、`task_05_beryl_pendant`、`task_06_heavy_sword`、`task_07_pickaxe_crafting`、`task_08_bronze_alloy`、`task_09_topaz_ring`、`task_10_cooking_stew`、`task_11_lightning_staff`、`task_12_gold_ring`、`task_13_bucket_crafting`、`task_14_shrimp_cooking`、`task_15_jellyfish_smoothie`、`task_21_mining_expedition`、`task_22_magical_defense`、`task_31_woodworking_production`、`task_38_trade_crafting`、`task_41_tool_production`。
- **关键裁判陷阱实证确认（核对研究地图警告）**：
  - 在 `task_01_success_criteria.py`（`L26-31`）、`task_08_success_criteria.py`、`task_10_success_criteria.py` 中，官方裁判均调用 `has_item_in_any_inventory(...)` —— **仅检查最终全队任意一人背包中存在目标成品即判成功**，完全不校验「是否经由交接产生」「目标角色（如 `wizard`）是否真实收到前置件」或「是否存在过早空转/虚报完成」。
  - 在 `task_17`–`task_20` 等少数任务中才使用 `get_agent_items_by_username(...)` 按角色检查各自背包。
  - **调度与契约机制**：`agents/run.py` 的 `_run_multi_agent_task` 采用严格同步轮询（每轮每名活跃智能体执行**刚好 1 次工具调用**后立即调用 `observe_environment(radius=64)` 并进入下一角色），且 `chat` 不消耗 `max_action_steps` 动作上限（但消耗总回合数 `max_rounds=55`）。每轮从第 5 轮起每 3 轮触发一次早停校验。

---

## 3. 三任务基线冒烟结果（`deepseek-v4.1-flash-1017`, `reasoning_effort="low"`）

运行包装脚本 [run_agentworld_smoke.py](file:///d:/Work/5/SocialRSI/phase8/scripts/run_agentworld_smoke.py) 与轨迹审计脚本 [audit_smoke_trajectories.py](file:///d:/Work/5/SocialRSI/phase8/scripts/audit_smoke_trajectories.py) 所得完整数据（汇总于 [smoke_dev3_audit.json](file:///d:/Work/5/SocialRSI/phase8/results/probes/smoke_dev3_audit.json)）：

| 任务 | 官方裁判结果 | 轮数 | 总调用 (失败重试) | 总 Token (推理 Token) | 总费用 (`USD`) | 总耗时 (`s`) | 关键过程现象 |
|---|---|---:|---:|---:|---:|---:|---|
| [task_01_magic_staff](file:///d:/Work/5/SocialRSI/phase8/results/probes/smoke_task01/smoke_summary.json) | **PASS** (`Staff crafted: True`) | `12/55` | `36` (`0` 接口错 / `1` JSON 漏解析) | `356,302` (`3,102`) | `$0.0552` | `515.24s` | 6 次 `sleep` 空等；`woodworker` R4 已收 `2 logs` 却在 R5–6 先误采/休眠，R11 嘴上说 `"I'm transferring 5x stick now"` 实则未转、R12 才真转 |
| [task_08_bronze_alloy](file:///d:/Work/5/SocialRSI/phase8/results/probes/smoke_dev3/task_08_bronze_alloy/smoke_summary.json) | **PASS** (`Bronze bar: True`) | `27/55` | `81` (`1` ReadTimeout 重试通过 / `1` JSON 漏解析) | `941,154` (`8,531`) | `$0.1348` | `907.02s` | 40 次 `move_character` 寻矿；R18 铜矿工在聊天下发矿点坐标引导锡矿工直达；`alloy_smith` 8 次 `sleep`（45–60s）空耗约 6 分钟；铜矿工背包有 5 却试转 8 且漏转自带 `1 tinore` |
| [task_10_cooking_stew](file:///d:/Work/5/SocialRSI/phase8/results/probes/smoke_dev3/task_10_cooking_stew/smoke_summary.json) | **PASS** (`Stew: True`) | `6/55` | `18` (`0` 错) | `275,798` (`2,293`) | `$0.0426` | `139.04s` | 仅 6 轮早停通过；R5 `container_crafter` 在聊天中出现状态幻觉（只做了 1 个碗却声称给了第 2 个碗） |
| **合计 / 均值** | **3 / 3 (100%)** | `15.0` | `45.0` / 局 | `524,418` / 局 | `$0.0775` / 局 | `520.4s` / 局 | **机制可观测信号丰富，但原始任务过易通关** |

### 失败/摩擦结构拆解（机械层 vs 社会协调与状态追踪）

1. **机械层 / 工程耗时摩擦（非研究目的，应从主评测剥离或压限）**：
   - **`sleep` 阻塞耗时**：`game_tools.sleep(seconds)` 会真实阻塞 Python 线程 5–60 秒，导致 `task_08` 耗时突破 15 分钟（实际大模型推理合计仅 `~277s`）。**Stage 2 改造必须拦截或压缩 `sleep`（例如固定 1–2s 或在工具契约中改为 `wait_one_turn`）**。
   - **长距离找资源跑图**：`task_08` 占用 `40/81` 次动作在 `move_character` 找矿脉，若不控制出生距离与模板对齐，会淹没决策信号。
   - **偶发 DeepSeek DSML 工具参数格式泄露**：3 局合计 `135` 次成功调用中出现 `2` 次工具参数 JSON 解析失败（约 `1.5%`），模型在下一轮自动恢复。
2. **高研究价值的社会心智 / 知行对齐信号（正中研究地图靶心）**：
   - **口头宣称 ≠ 真实交付（Verbal Claim vs Inventory Proof）**：`task_01` R11 `woodworker` 在 `chat` 里明确宣称 *"I'm transferring 5x stick to wizard_agent now"* 却当轮未触发 `transfer_items`；`task_10` R5 `container_crafter` 同样出现交付数量记忆幻觉。
   - **忽略已到达库存 / 自带库存（Observation–Action Gap）**：`task_01` R4 `woodworker` 背包已到账 `2x logs` 仍继续徒手去砍树/休眠；`task_08` 铜矿工自带 `1x tinore` 却在队友反复催促缺锡时完全忽略自身库存；同时误报 `count=8`（实际只有 `5`）。

---

## 4. Stage 2 进入方案与备选对照建议

按照研究地图 [SocialRSI_研究地图.html](file:///d:/Work/5/SocialRSI/SocialRSI_研究地图.html) 的严格路线，建议采用 **「先小规模难度与社会依赖校准，再启动 `G0 / G1 / G2` 对照」** 的两步走：

1. **校准池与母场景切分建议（从 20 个非战斗 3 人制作交接任务筛选）**：
   - **避开默认过易版**：直接采用 `v1.3_augmented/*_v2.yaml`（去除初始预供材料）并叠加 `--no-task-docs` 或更紧的动作预算（`max_rounds=15..20`），选取无地图超长跑图但含**两跳串联交接**的模板：
     - **开发诊断候选（Dev）**：`task_01_magic_staff`（原木→木棍→法杖）、`task_04_axe_crafting` / `task_07_pickaxe_crafting`（采矿→熔炼→锻造）、`task_41_tool_production`（多组件工具）；
     - **验证/保留封存候选（Val / Sealed）**：从 `task_02, 03, 05, 06, 09, 11, 12, 13, 14, 15, 31, 38` 中按固定规则切分。
2. **最小 `G0 / G1 / G2` 单角色受控接入（冻结 2 名队友 + 社会依赖配对）**：
   - **冻结双队友脚本化策略（Controlled Teammates）**：仅把**最终汇合/下游制作角色**（如 `wizard` 或 `smith`）设为被测 `Stirrup` 智能体，对比 `G0（纯文本）` / `G1（主动 JSON 草稿记录）` / `G2（同草稿 + 冻结前置条件/库存-交接分支求解器）`；另外 2 名队友由可复现的脚本/冻结策略驱动，专门构造两类对称场景：
     - **防轻信（虚报/延迟交接）**：上游队友先通过 `chat` 口头宣称“材料已交付/已在路上”，但延迟 2–3 轮或并未真正 `transfer_items`，考察被测角色能否拒绝盲目尝试制作或无休止干等，准确识别 `claimed` vs `verified inventory` 并做出「查库存 / 精准追问 / 做并行独立工序」。
     - **防多疑（真实到货 + 共同最优并行工序）**：材料已实际进入背包（`verified`），或尚未交付但当前存在两个分支共同最优的独立工序（如先自采另一原料/准备工具），考察被测角色是否能立刻推进、减少多余询问与延误。
   - **社会依赖对照（Social Dependency Control）**：同一任务模板下成对构造「必须依赖队友转移」vs「本地观测箱/库存已直接可见原料」两个变体，分离出「一般物品配方追踪增益」与「真正的跨主体承诺/交接校验增益」。
   - **补强过程裁判指标**：除保留官方 SR 外，新增**角色级交付核验**、**无证明提前制作/空转次数**、**有证明仍多余追问/休眠延误次数**与**有效动作比例**。
3. **止损回退到 `τ²-Bench Telecom` 的清晰判断线**：
   - 在下一步正式大批量对比前，先用上述「去 `sleep` + `v2` 无预供 + 冻结队友延迟/虚报扰动」做 10 局轻量标定；若即便加了冻结队友扰动与收紧预算后，`G0` 依然接近满分或失败仍几乎全由游戏引擎寻路/实体刷不出引起，**则立刻切往研究地图明确的备选环境 `τ²-Bench Telecom`**，不在 AgentWorld 上耗费算力。

---

## 5. 清理与基线完整性核验

- **进程与沙箱清理**：`@kaetram/server` 守护进程（`task-3441`）已通过 `manage_task kill` 终止；`manage_task list` 为空，无残留后台任务或测试容器。
- **密钥泄露与主测试集回归**：
  - 全工作区 `phase8/` 扫描零明文 API Key（`leaks=0`）。
  - Phase 5–7 原有代码、数据及回归测试零改动，`pytest tests/phase5 tests/phase6 tests/phase7 -v` 将在最终定案步骤继续保持全绿通过。
