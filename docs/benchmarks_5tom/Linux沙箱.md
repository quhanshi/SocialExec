# 在已有 Linux 沙箱中运行 SocialExec

从仓库根目录执行。未设置 `SOCIALRSI_SANDBOX` 时使用 Docker。选择 `linux` 后，即使依赖不全也不会切回 Docker 或在主进程里运行模型提交的程序。

## 先跑 RHS

```bash
bash scripts/setup_socialexec_linux.sh rhs
```

[准备脚本](../../scripts/setup_socialexec_linux.sh)优先使用 uv，也支持已有的 `python3.12 -m venv` 和 pip。它只在 `.cache/socialrsi-linux/` 下建立主程序和对手的独立虚拟环境。安装需要能从包源获取依赖，准备好之后演练不需要外网。已有软件包缓存时可用 `UV_OFFLINE=1`。若所在网络访问 PyPI 较慢，可在调用脚本前指定项目锁文件使用的镜像。

```bash
export UV_DEFAULT_INDEX=https://mirrors.tuna.tsinghua.edu.cn/pypi/web/simple/
```

脚本最后运行 4 局固定回答的 RHS 演练，覆盖两个席位的直接授权和先旁路。检查输出中的 `backend=linux`、`model_calls=0`、`paths=4` 和 `turns=200`。无需 API key，不会启动付费实验。

之后每次打开新终端，在仓库根目录执行以下命令。可以用自己已有的 Python 3.12 环境替代第一行。若已经有独立的 tomsup 环境，将第三行改为它的绝对解释器路径。没有显式指定时沿用 `.cache/rhs_tomsup_141/bin/python`。

```bash
source .cache/socialrsi-linux/host/bin/activate
export SOCIALRSI_SANDBOX=linux PYTHONPATH="$PWD/src"
export SOCIALRSI_TOMSUP_PYTHON="$PWD/.cache/socialrsi-linux/rhs/bin/python"
mod=socialrsi.experiments.socialexec_skill.shadow
python -B -m "$mod" preview --mode paired --seeds 24
python -B -m "$mod" dry
```

## 加上 CT 和花火

已有上游副本时保留自己的改动，先核对版本。只在对应目录缺失时克隆。脚本不会替换上游源码。

```bash
git clone https://github.com/petervdbempt/Theory-of-Mind-in-LLMs.git external/Theory-of-Mind-in-LLMs
git -C external/Theory-of-Mind-in-LLMs checkout --detach 21fcdb90aed7d1d2c950c808b07c80eb45d84bc5
git clone https://github.com/google-deepmind/hanabi-learning-environment.git external/hanabi-learning-environment
git -C external/hanabi-learning-environment checkout --detach 54e79594f4b6fb40ebb3004289c6db0e34a8b5fb
bash scripts/setup_socialexec_linux.sh all
```

`all` 会用 g++ 将固定的 HLE 源码编译为本机动态库，再用原有的 `hle_worker.py` 推进游戏。CT 直接使用上游规则。RHS 使用 tomsup 1.4.1 和单独锁定的 NumPy、SciPy 及 pandas 版本。也可以把 `all` 换成 `ct` 或 `hanabi` 只准备一个任务。仓库里的 `resources/benchmarks/`、`resources/docker/hle_54e7959/hle_worker.py` 和 `reports/SocialExec_20261220/` 下的冻结初始程序与开局清单要随源码一起保留。

完成准备并按上节激活后，可重复以下离线检查。

```bash
python -B -m socialrsi ct deps
python -B -m socialrsi hanabi deps
python -B -m socialrsi rhs deps
python -B -m socialrsi.experiments.socialexec_skill.shadow dry --benchmark all
LOOP_LINUX_TESTS=1 python -B -m pytest -q tests/social_tom/test_linux_sandbox.py tests/social_tom/test_shadow_first.py
```

整局演练使用预制回答和原生游戏，三个任务合计 8 局。它验证授权、复测、切换和回退。评价方法表现仍需独立的模型实验。

| 输出 | 跨机器核对方法 |
| --- | --- |
| `scores`、`turns` | 比较各路径终局得分和总手数 |
| `interactions` | 比较请求摘要、动作、预测、版本、可见反馈和得分。只排除 RHS 评分端的 `offline_q` |
| `trajectories` | 对完整原始记录计算摘要，保留全部浮点数。不同系统的数值库可能使 `offline_q` 末位变化 |

## 隔离与恢复

- 仅在已有外层隔离和资源配额的 Linux 环境中启用。工作区支持 x86-64、AArch64，实际测试平台为 x86-64。主方法的 Python 子进程要求内核支持 [Landlock](https://docs.kernel.org/userspace-api/landlock.html) ABI 3 或以上，并可加载 [libseccomp.so.2](https://man7.org/linux/man-pages/man3/seccomp_init.3.html)。Python 工作区无需创建新的用户或挂载命名空间。
- 每局独立创建临时目录。工作进程使用单独的环境变量清单和管道，只给工作区与本局临时目录写权限，限制网络、CPU、内存及单文件大小。普通编程工作区不能启动外部程序。规则测试流程允许独立的 Python 子进程运行 pytest。外层沙箱仍需提供整体的磁盘、进程与并发配额。模型调用由主程序负责，在线实验需要主程序能访问模型服务。
- 仅旧式任意 Bash 工作区还需要 [Bubblewrap](https://manpages.debian.org/bookworm/bubblewrap/bwrap.1.en.html) 和可用的用户、网络与 PID 命名空间。缺少这些能力时，当前先旁路流程仍可独立运行。系统不支持内核过滤时，请使用支持这些能力的沙箱或保留原来的 Docker 后端。
- [先旁路入口](../../src/socialrsi/experiments/socialexec_skill/shadow/README.md)的付费 `game` 仍只接受 RHS 开局。旧的 `socialexec_loop`、`socialexec_skill` 及 `socialexec_study` 原生整局路径共用后端开关。其他项目命令仍按各自的环境说明运行。
- 给新后端使用独立的运行目录。同一批续跑要求后端、代码、依赖指纹及实验参数匹配。保留 `PAUSE`、`CLOSED` 和预算账本。只读 `replay` 仍严格核对原始记录，演练中的交互摘要不会放宽验收条件。使用 `unset SOCIALRSI_SANDBOX` 可恢复默认 Docker 路径。
