# 用通用 Skill 指导模型维护决策程序

当前的开发版支持[新程序先旁路，再决定是否启用](shadow/README.md)。该入口复用[规则测试](checked/README.md)和[同局回放](history/README.md)。下文说明最初的有无 Skill 对照。

这是专门用于三项原生开发任务的配对入口。项目的默认实验脚本和已完成批次不受影响。

- [对照方案](PLAN.md) 列出研究问题、指标和限制。
- [SKILL.md](SKILL.md) 是提交给受测模型的实际英文文本。它随每次模型决策自动提供，没有引入工具检索步骤。模型自由决定是否采用。
- [protocol.py](protocol.py) 只允许 A、B 两组和 36 个 screen 开局。A 保持原版说明。B 仅在系统消息末尾增加 Skill，用户消息生成逻辑、预加载程序、行动接口、预测核对、触发交还和可用权限一致。
- [study.py](study.py) 复用原生游戏、断网执行器和现有网关账本。每局重新初始化。每张回执均按组别、局号、手数、尝试序号和完整请求指纹校验。每次交还最多三份答复，三次均未通过便记录失败。
- [test_study.py](test_study.py) 用模拟计费服务测试总额、进程重启、在途请求、回执缺失、缓存校验和输入边界。

## 本地核对

在项目根目录使用已安装的虚拟环境。状态查询、单元测试和重放均不需要网络。dry 和 replay 需要已安装且摘要匹配的两个 Docker 镜像。模型生成的函数仅在断网沙盒执行。

```powershell
$mod = 'socialrsi.experiments.socialexec_skill.study'
.venv/Scripts/python.exe -B -m unittest socialrsi.experiments.socialexec_skill.test_study
.venv/Scripts/python.exe -B -m $mod dry $run
.venv/Scripts/python.exe -B -m $mod status $run
.venv/Scripts/python.exe -B -m $mod replay $run
```

这里的 `$run` 是原来那一份私有运行目录的绝对路径。重放要有该目录的 SQLite 账本。只核对已发布的汇总时可直接使用报告内的离线复核脚本，无需持有原始私有记录。

## 运行边界

- 本次入口只实现两组各 36 条原生整局路径，不含单独编程测试、后续询问或正式评测开局。已封账目录不会再次发起生成。
- `game` 是唯一调用外部付费模型的子命令，需要显式指定 `--max-usd 3`。本批的运行和续跑必须使用相同的运行目录。创建新目录会产生独立账本。账本按进程排他加锁，锁内以最多 16 个线程共享总预算。每个请求先预留 0.10 美元，成功时按回执上浮 25% 计入保护额度，余额扣款和在途预留同时核对。
- `PAUSE` 文件会阻止后续发送。重启后已完成的路径不再运行，未完成路径从开局顺序回放，消息完全相同才会复用已结算答复。请求内容漂移、账户变化和未知扣款都会导致停止。
- `balance` 只读取同一绑定账户并核对费用。`seal` 要求回放匹配且计费状态闭合。仅在本地保留原始私有记录，公开报告仅提供脱敏表格。
