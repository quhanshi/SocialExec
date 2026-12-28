# SocialExec Phase 16：同一能力，原生工具还是沙箱程序？

本阶段改的是**能力的提供方式**。原生工具和沙箱程序共用 Phase 14 的账本、约束求解、草稿检查和条件推演的源文件，不升级推演算法，不上线 RSI，不提供全知状态，也不修改实际提交的发言。两组统一关闭自动状态摘要，沿用相同 SKILL 和回合预算。

## 条件与对比

| 条件 | 模型能用什么 |
| --- | --- |
| A0/A1 | 无工作区；无 SKILL / 有 SKILL；均以 `submit_message` 结束社交回合 |
| A2 | SKILL + 跨轮笔记 |
| A3 | SKILL + 空白 Python 工作区 |
| A4 | SKILL + 笔记 + 原生社交工具 |
| A5 | SKILL + Python 工作区 + 只读预制程序库 |
| A6 | A5 + 工作区使用引导，不要求每轮写文件 |
| A7 | A5 + 原生工具，原生与程序方式共用状态 |
| A8 | SKILL + Python 工作区 + 原生工具，不提供程序库 |
| B0–B7 | A5 的发现与使用引导消融：位置提示、文件清单、指南、示例模板、能力目录、组合示例、组合引导、提交前检查 |
| C0/C1 | 自建文件只在同一轮保留 / 在同一局内跨轮保留；两者的受管社交账本相同 |
| B8/B9 | 预制库 + 每轮动态私有文件目录 / 再加组合引导 |
| A9/A10/A11 | 空白 Python + 通用指南 / 动态目录 / 两者组合 |
| A12 | 笔记工作区 + 与 A9 相同的通用指南 |
| C3 | 空白 Python，每轮清空文件（与 A3 比较） |

A5 对 A4 是整体产品比较。**A5 对 A8** 控制两边都有交互式 Python，适合区分暴露方式；两边仍各有接口特有的描述和组合能力。外层模型调用与工具调用预算相同，单次 Python 可组合多个操作，不能说两组内部操作次数也相同。C0/C1 测的是**自建文件**存续，不是账本存续或 REPL 存续。C3/A3 排除了预制账本。B1 是静态库文件清单，不是 B8/B9/A10/A11 的每轮私有文件目录；后者仅注入路径、字节数、最近写入轮次，不注入文件正文，不计作工具调用。B3 仍是提示中的可选示例，不预填模型私有文件。每轮新建 Agent 会话，每次 Python 调用用新容器；跨局、跨席位不继承文件。持久 REPL、Calendar/Decrypto 适配器与已运行的新结果均不在本包里。

## 安装与离线验收

从 SocialExec 仓库根运行（Windows PowerShell 或 Linux，Python 3.12）。

```sh
uv sync --frozen
uv run --no-sync python -X utf8 docs/archive/phase16/scripts/run_phase16.py preview --stage smoke16
uv run --no-sync pytest -q tests/phase16
```

干净 GitHub checkout 的 `external/collaborative-intelligence` 只有 gitlink，没有 `.gitmodules`。若目录为空，恢复固定上游版本；不要覆盖你已有的外部目录。

```sh
git clone https://github.com/zou-group/collaborative-intelligence.git external/collaborative-intelligence
git -C external/collaborative-intelligence checkout --detach 6b2689952d8b6412eac41fd09caf8342c43d923c
```

Docker Desktop 要使用 Linux 容器。已有 Phase 13/14 镜像时跳过第一条：

```sh
docker build -t socialrsi-bash:py312 docs/archive/phase3/docker
uv run --no-sync python -X utf8 docs/archive/phase16/scripts/run_phase16.py build-image
uv run --no-sync python -X utf8 docs/archive/phase16/scripts/run_phase16.py smoke
```

`build-image` 从现有基础镜像构建，只复制白名单程序和文档；不复制仓库数据、私有记录或密钥。`smoke` 不联网、不使用 API，验证预制程序组合、程序库不可写和跨轮脚本复用。正式容器沿用无网络、无宿主挂载、非 root、只读根文件系统和资源限制。程序的 `Session` 在容器内使用当前席位的可见记录；程序只能通过有界 JSON 记录回传状态更新。宿主在可见账本重新应用合法更新，不执行模型生成的代码，也不接纳其替换的消息、角色或回合。脚本记录是模型工作区的诊断数据，不是独立正确性证明。

## 实验入口

付费运行使用仓库根目录的 [`llm.toml` 凭据配置](../../../README.md#api-凭据管理)。`preview` 和 Docker `smoke` 不需要凭据。

`preview` 显示每组局数、缺少的场景和旧实验成本估计。默认 A3/A4/A5/A8；`smoke16` 共 16 局，`all88` 共 88 局（22 个原始场景-版本-种子块 × 4 组）。沿用历史 CI 条件仅作接口验证与对照，不能宣称外部泛化。可用 `--source-manifest` 指定新的兼容 CI 清单并在新 run ID 冻结。原生 CI 的共享代码沙箱任务不是这套文字回合适配器的有效样本，预检会阻止混用。

```sh
# 零调用预览：四个 discovery 条件和两个文件持久性条件也可单独跑
uv run --no-sync python -X utf8 docs/archive/phase16/scripts/run_phase16.py preview --stage smoke16 --arms B0_none B1_inventory B5_examples B7_check C0_round_local C1_persistent

# 仅在确认额度与网关模型后执行；这一条会产生实际费用
uv run --no-sync python -X utf8 docs/archive/phase16/scripts/run_phase16.py run --run-id p16_interface_ci --stage smoke16 --max-balance-drop 10

uv run --no-sync python -X utf8 docs/archive/phase16/scripts/run_phase16.py summary docs/archive/phase16/runs/p16_interface_ci/episodes.jsonl
```

`--models` 支持 `deepseek-v4.1-flash-1017`（默认）以及 `qwen4-max`；按模型 ID 匹配 TOML 的 `[profiles.*]`，未配置的模型沿用默认网关；搭档和裁判不受被测模型 profile 影响。`--efforts low high` 可以同一份清单对照两档（网关实际支持需先验证）。同池并发，限流、失败与恢复由现有调度器记录；模型/档位各自配对，同一场景/种子并行。用同一组参数和 run ID 续跑，拒绝覆盖不同冻结清单。使用账号余额查询和累计观测余额下降量控制批次；达到 `--max-balance-drop` 后禁止新的模型请求，已发出的请求和延迟结算仍可能使实际下降量超过阈值。续跑保持原始余额基线。可选 `--max-tokens` 默认为关闭。配置和单位见 docs/runtime.md。

完整覆盖不需要修改代码。可通过 `--arms` 选择全部或任意条件。建议并行运行匹配的空白沙箱/程序库/原生工具/文本基线、指南与持久化对照；历史 22 个块上的结果不是完整 CI 基准结果。

`--tool-budget 6|12|24` 统一修改同一批所有组的可选工具调用次数、内层模型调用次数（K+1）和累计输出上限（32768 × K/6）。这是资源预算整体消融，而不是单独改变工具次数。默认仍为 6；不同预算必须使用不同 run ID，冻结清单会拒绝混用。预览的费用估计沿用历史数据，不代表宽松预算下的实际费用。

```sh
uv run --no-sync python -X utf8 docs/archive/phase16/scripts/run_phase16.py preview --stage all88 --arms A1_skill A2_notes A3_empty A5_library A8_native_exec A9_empty_guided A10_empty_inventory A11_empty_guided_inventory A12_notes_guided B8_dynamic_inventory B9_combined_inventory C3_empty_round_local --models deepseek-v4.1-flash-1017 qwen4-max --efforts low high --tool-budget 12
```

原始对局 JSON/Markdown 由完整任务身份（模型、推理档、条件、seed 等）隔离，避免并行档位互相覆盖。已有旧 run 的原始文件若已覆盖，不能自动恢复；新版本请使用新 run ID。汇总区分 error=null 的成功记录与真正失败尝试。

输出：冻结清单（含实现、场景、提示词和程序库指纹）、原生评分、逐轮外层实际提交、工具结果是否在提交前展示、工作区文件增删改、显式脚本跨轮复用、程序组合的自报事件、调用和成本。**展示不等于采用；调用不等于算对；无日志不等于没读文件。** 用保存轨迹核查识别、计划和实际动作，不从工具次数推断心智能力。历史推演的反馈覆盖局限原样保留。

## 这次验收覆盖

- 在固定上游 CI 版本，用固定模型响应和测试沙箱跑通原生整局入口；用真实标准库程序验证 native 工具与程序路径的五项等价输出。
- 覆盖只见本席消息、跨局隔离、跨轮文件消融、混合接口、沙箱失败处理和不改写正式发言。云机器无 Docker CLI；真 Docker 的无 API 冒烟请按上面命令在本机补跑。
- 未调用任何付费模型；未带旧实验数据和历史转录。

### Coexistence with the local Phase 14 text control

This branch keeps the Phase 16 driver/addendum injection points and the local
Phase 14 text-review protocol, usage accounting, model/arm controls and UTF-8
episode I/O. Phase 16 still takes its episode schedule from the original Phase
14 manifest, not from the text-control pilot.

The original Stage 1 inputs were not included with the two Python files. To
replay it, supply its original `docs/archive/phase14/data/stage1_text22.json` and episode
directories (including their checker definitions). When the local arm was
registered in a separate config file, copy its exact name and permission note
into the manifest as `text_control_arm` and `text_control_interface_note`.
Do not substitute a new scenario list or guess the original note. Preview
without model calls before deciding to execute:

    uv run --no-sync python -X utf8 docs/archive/phase14/scripts/run_phase14.py --stage stage1_text22 --preview

This is distinct from the Phase 16 smoke and requires no changes to your
existing Phase 14 working copy.

### 实时运行进度

`run` 默认在 stderr 显示 tqdm 进度条（stdout 保留最终 JSON），包含已处理/总局数、耗时、ETA、已完成局数、最终错误数、在途/目标并发、等待队列、整局重试次数、调度器收到的 429 次数、剩余冷却秒数。请求客户端内部自行消化的 429 不计入此数字。进度含已经续跑跳过的完成局，最终错误也计入已处理进度，但不计入 done。可用 `--no-progress` 关闭。

本次进度改动仍会改变冻结清单中的代码指纹；旧版本已开始的 run 请继续用旧版本完成，不要为显示进度而中断并混用版本。


### Gateway preflight and retry diagnostics

CI scenario validation uses the local UTF-8 YAML/JSON loader, avoiding import of the upstream harness before gateway environment setup. The actual partner/judge routing and judge aliases are checked before paid execution. Always start a fresh Python process for each run.

Each failed episode attempt is written immediately to `attempt_errors.jsonl` with its model, arm, effort, attempt number, exception type, message and traceback (configured API keys redacted). When progress is enabled, a short error line also appears in the terminal. This log is separate from completed episode results and is retained even if a batch is interrupted. Use a new run ID after updating from an earlier code fingerprint.


### Low-friction executable library

A13_library_quickstart uses the original image/API with complete prompt examples.
A14_easy_library uses a separate image with direct import, convenience APIs,
concise results, and allowlisted documentation and executable examples.
A15_easy_guided adds optional workspace guidance and dynamic file metadata.
Old A5/A6/B conditions keep their existing prompt, docs, and library bundle.
The wrappers reuse the existing algorithms and journal. They do not invent
facts, assign evidence automatically, or predict actual partner reactions.

Build and zero-API smoke (both variants by default):

    uv run --no-sync python -X utf8 docs/archive/phase16/scripts/run_phase16.py build-image
    uv run --no-sync python -X utf8 docs/archive/phase16/scripts/run_phase16.py smoke

Use --variant easy to build/test only the new image. Use fresh run IDs.
Suggested next comparison, matching the previous 12-call budget:

    uv run --no-sync python -X utf8 docs/archive/phase16/scripts/run_phase16.py preview --stage all88 --arms A1_skill A2_notes A6_guided A11_empty_guided_inventory A13_library_quickstart A14_easy_library A15_easy_guided --models deepseek-v4.1-flash-1017 --efforts low high --tool-budget 12

Add A5_library/A8_native_exec for same-batch baselines. Summary now includes
inline code characters, execution errors, document reads, observed library-use
episodes, executions until first observed library use, and token usage.
A14 versus A13 is a bundled usability intervention, not a pure API-only contrast.
