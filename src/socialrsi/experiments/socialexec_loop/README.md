# SocialExec 自主授权循环

默认使用 Docker。已有外层隔离的 Linux 机器可按[免 Docker 运行指南](../../../../docs/benchmarks_5tom/Linux沙箱.md)设置 `SOCIALRSI_SANDBOX=linux`。三个任务共用这个开关。

独立开发入口，使用原生 Colored Trails、Hanabi、Repeated Hide and Seek 的 screen 开局，各 12 局。每局分别运行冻结初始程序和可授权版本。原有实验和默认入口保持不变。

## 组件

- `guest/loop_seat.py` 在本席断网容器内维护当前和上一版策略、授权状态、便签。初始策略沿用实验清单锁定的三个工作区。模型可写 `def decide(x)` 条件函数，决定动作、下一可观察事件的概率，或让模型复核。返回 `None` 使用初始策略。函数只能在容器内运行。
- 模型首次或交还时选择本手授权程序执行或自己行动，独立决定下手是否自动。`install` 在当前局面试运行合法才生效，`back` 交换版本，`reset` 恢复初始版。修改在本手出手前生效。未通过校验的回复不消耗游戏回合。每次至多三次模型生成，失败会标记未完成。
- `guest/loop_watch.py` 对同一条实际历史分别记录两版的事前预测。每次自动段连错两手或累计八手后，下一手交还。首次启动、手动续走、主动请求复核、程序异常单独记录。交还后计数重置。更换版本后两版比较窗口重新开始，未换版本保留可比记录。无反馈、条件不一致、无方向的 0.5 预测会断开连错。
- RHS 核对对手同时选择 1，花火核对搭档下一步是否 PLAY，谈判核对对手是否立即接受本方报价。后两项只对实际采取的同一完整动作判分。花火按本方动作类型、谈判按历史提议统计公开响应率，初始概率用 Beta(1,1) 平滑。RHS 使用原策略的方向和历史命中估计，无预测记为 0.5，附按上手动作分组和单次变化的统计供复核。两版跟踪并不模拟另一条对局。
- `prompt.py` 仅序列化可见投影、原生规则、本局运行回执、模型自己的函数和便签。初始程序源码、对手标识、种子、隐藏状态、真实概率和离线评分均不进入请求。`rollout.py` 负责连接原生环境和验证回执。`ledger.py` 管理费用和缓存。

## 复核和运行

新批次 `socialexec_loop_screen_02` 的花火点数和点数提示使用 1 至 5。高度 2 时下一张是 3，槽位从 0 开始。HLE、冻结初始程序和封存重放仍使用 0 至 4。新旧批次分目录运行。

`status` 中 `reasoning_saved` 是已保存推理正文的请求数，`reasoning_tokens_only` 是只返回或只留有推理 token 计数的请求数。可在本机只读打开 `loop.sqlite3`，按局面和回合对照模型返回的推理与最终回答。

```sql
SELECT scenario, turn, trial, id, state, reasoning_content, answer
FROM req
ORDER BY scenario, turn, trial, id;
```

从项目根目录进入原项目虚拟环境。以下命令中的 `$run` 指向同一个私有运行目录。仅 `live` 会发起付费推理，`balance` 只查询余额。不要在其他目录重启同一批次。需要本机已安装的两个断网执行镜像、开发开局和初始程序。

付费路径仅使用 GalaxyWaveAI 的 deepseek-v4.1-flash-1214。优先读取 `GALAXYWAVE_API_KEY`，也可在本机 `llm.toml` 的 `[default]` 或 `[profiles.<名称>]` 中明确配置该模型、GalaxyWaveAI 地址和独立密钥。忽略注释及其他服务的密钥。同一批次的后续请求必须匹配首次绑定的账户。新版本的先旁路入口见[授权实验说明](../socialexec_skill/shadow/README.md)。

```powershell
$module = 'socialrsi.experiments.socialexec_loop'
.venv/Scripts/python.exe -B -m $module baseline $run
.venv/Scripts/python.exe -B -m $module live $run --max-usd 5
.venv/Scripts/python.exe -B -m $module status $run
.venv/Scripts/python.exe -B -m $module replay $run
.venv/Scripts/python.exe -B -m $module balance $run
.venv/Scripts/python.exe -B -m $module seal $run
```

最多 16 个工作线程，三项共用 5 美元。首张回执确认后放开并发。每个在途请求事前预留 0.10 美元，成功后按报价的 125% 向上取整保护。对账同时检查余额变化，遇到计量不明停止。429 会退避降并发。运行目录中放入 `PAUSE` 可停止新请求，移走后使用相同 `live` 命令恢复。已完成的整局跳过，未完成的局按相同前缀在断网工作区重放，逐条校验请求指纹并复用成功响应。进程崩溃留下在途或未知扣费时须先核对，不会直接重发。封账后禁止重新计费。

离线回归测试使用 `.venv/Scripts/python.exe -B -m unittest socialrsi.experiments.socialexec_loop.test_loop`。设置 `$env:LOOP_DOCKER_TESTS='1'` 一并执行真实环境与策略沙盒测试，测试不调用付费模型。私有运行目录含原始响应和余额，分享时只使用已脱敏报告。
