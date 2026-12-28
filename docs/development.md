# 扩展 SocialExec

[实验目录](../experiments/README.md) · [运行时与计费](runtime.md) · [历史设计](archive/refactor.md)

- **核心架构模块（`src/socialrsi/` 与 `resources/`）**：
  - `core/`：最小场景、席位可见观测、动作、事件、协议版本化 `BudgetPolicy`（`legacy_chat_v1` / `strict_tool_v2`）与协议（零外部/基准/阶段依赖）
  - `workspace/`：统一的局内私有文件存储 `EpisodeWorkspaceStore`（由 CI `DualWorkspace` 直接委托）、路径与归档校验、隔离 Docker Bash/Python 沙箱（不可用时失败关闭，禁止回退宿主机）
  - `runtime/`：共享传输、自适应调度、控制器、断点恢复、账本与余额预算（无 `phaseN` 反向依赖）
  - `adapters/models/` & `adapters/benchmarks/`：模型角色与响应清洗（DSML）、静态基准、交互基准协议 `InteractiveBenchmarkAdapter`（含 `interactive/` 扑克与谈判适配器及 `ci/` 官方 harness 适配层）
  - `capabilities/`：可复用的来源账本、约束求解器、草稿一致性检查、反事实推演、跨轮自动记忆（`auto_memory`）与领域规则（`domain_rules`）
  - `agents/` & `analysis/`：声明式工具注册表 `ToolRegistry`/`RegisteredTool`、统一私有聊天循环 `run_private_chat_turn`（支持受控同模型子调用）、Stirrup 驱动、模拟工具演示（`simulation_tools.py`）、纯离线只读结果读取（支持 `run_dir` 可迁移锚点与默认严格跨批次核验）
  - `resources/`：版本化内容指纹资产（`skills/universal_v1.md`、`roles/ci_default_v1.json`、`docker/ci_sandbox_v1/Dockerfile`），活跃实验不再硬编码读取 `docs/archive/phase10/`/`docs/archive/phase14/`/`docs/archive/phase17/` 路径
  - `experiments/` 与统一 CLI（`python -m socialrsi`）：覆盖 `list`、`info`、`preview`、`run`、`summary`、`smoke`、`status`、`usage`、`pause`、`balance`、`task`、`reprice`

## 续跑与严格预算

`workspace/social_interaction` 的新清单会冻结工具定义、展示顺序、角色权限、处理函数标识、版本号和聊天预算。调用 `preview` 和 `execute` 时传入相同的 `extra_tools` 与 `chat_budget_policy`。修改外部插件实现、绑定参数或依赖时同步更新 `RegisteredTool.revision`。配置改变或从旧清单升级时使用新的 `--run-id`。原结果仍可离线汇总。

历史组沿用 `legacy_chat_v1`。扩展工具需要显式指定 `strict_tool_v2`。严格模式下，每次子调用在发送前占用一次模型调用和一步私有交互，失败和非法递归回复也计数。CI 聊天路径禁用额外的空回复重试，并限制实际发送的输出额度。

设置 `max_total_tokens_per_turn` 后，程序按序列化输入的 UTF-8 字节数和消息开销保守估算输入，预留收尾空间，再收紧输出上限。估算可能提前结束工具交互。超时且用量未知的请求按预留额占用预算。服务端返回的用量缺失或超限时拒绝本次结果。实际计费以服务端记录为准。

## 开发者扩展指南

### 扩展新工具（含同模型子调用，无需修改公共循环或 CI 适配器）

参考测试演示实现 [simulation_tools.py](../src/socialrsi/agents/simulation_tools.py) 与声明式配置 [demo_subcall_tools.yaml](../experiments/workspace/social_interaction/demo_subcall_tools.yaml)：

```python
from socialrsi.agents.registry import RegisteredTool, ToolContext, ToolRegistry
from socialrsi.core.models import BudgetPolicy

def _my_tool(args: dict, ctx: ToolContext) -> dict:
    # 仅接收公开历史 ctx.visible_messages 与显式标注假设；自动继承被测席位模型与思考档
    sub = ctx.invoke_submodel(
        sub_system="Review the draft strictly from public history.",
        sub_messages=[{"role": "user", "content": args["draft"]}],
        purpose="my_review",
    )
    return {"ok": True, "epistemic_status": "speculative_hypothesis", "advice": sub["text"]}

registry = ToolRegistry((
    RegisteredTool(
        name="my_review",
        definition={"name": "my_review", "description": "Speculative draft check", "input_schema": {"type": "object", "properties": {"draft": {"type": "string"}}, "required": ["draft"]}},
        handler=_my_tool,
        consumes_subcall=True,
        allowed_roles=("evaluated",),
    ),
))
policy = BudgetPolicy(
    protocol_version="strict_tool_v2",
    max_private_steps_per_turn=4,
    max_model_calls_per_turn=3,
    max_tool_calls_per_turn=1,
    max_subcalls_per_turn=1,
    reserve_public_closing=True,
)
# 挂载到 EpisodeScope(extra_tools=registry, chat_budget_policy=policy) 即可走通真实 CI 聊天路径
```

### 扩展新基准（静态题与交互环境）

- **静态基准**：实现 `StaticBenchmarkAdapter`（`load_items` / `parse_and_score`，参考 `src/socialrsi/benchmarks/simpletom.py`），直接交给 `preliminary_static.run_static_with_predictor(...)` 完成预测、解析与计分。
- **交互基准**：实现 `InteractiveBenchmarkAdapter`（`owns_episode_loop`、`load_scenarios`、`initialize`、`visible_observation`、`step`、`is_terminal`、`score`，参考 `src/socialrsi/adapters/benchmarks/interactive/adapter.py` 与 `src/socialrsi/adapters/benchmarks/ci/adapter.py`）。若官方 harness 自持循环（如 CI），设置 `owns_episode_loop = True` 并在席位边界注入工具与预算。
