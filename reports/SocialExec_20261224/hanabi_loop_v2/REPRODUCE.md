# 花火工作区 · 复核与范围

## 不用 Docker 核对报告

在本报告目录运行 `python -B tools/recheck.py`。只使用标准库，核对文件清单、方向错误、Brier 误差、同局面配对差值和展示数据。直接打开 [index.html](index.html) 即可离线查看。

## 本次使用的版本

- 原冻结程序沿用三项对照版本。新工作区将提示模拟、公开牌计数与局内学习放在 `src/socialrsi/experiments/socialexec_loop_hanabi/guest` 下。席位逻辑沿用第一版的版本槽、断网求值和交还计数。
- 观察包括本席的合法动作、烟花进度、自己的提示约束、可见的搭档手牌与提示、弃牌和公开历史。牌组编号、发牌种子和搭档策略标识只用于运行与分组评价。对方当前手牌按规则可见，本席真实牌面不进入工作区。引擎仍按原生规则结算。
- 每个动作在提交前生成带条件的预测。随后只核对实际执行动作对应的公开回应。无下一手时跳过，0.5 参加概率误差，但不产生方向，也会中断连错。新旧算法的共同手数是二者在同一动作上都给出方向的次数。Brier 误差使用所有有回应的动作。
- 条件组的平滑先验为 Beta(2,1) 或 Beta(1,2)。能确定有牌可出时，两个解释都从偏向出牌开始。在不能确定时，合并解释偏向不出，拆分解释在有提示时偏向出、无提示时偏向不出。初始两种解释等权，按实际回应的似然更新。尚不能判定归类时只更新解释权重。每局重新开始，不在不同开局之间训练。
- 原 12 局与其余 12 个 screen 开局复用 6 副牌。另用 offline_dev 的 4 副牌、两个席位，常规搭档 iggi、conservative_safe，压力搭档 flawed、hle_simple。三批用于开发。最终版本固定后，原生规划器使用重复索引 40、41 另外生成 8 个不同发牌种子。每个种子 2 席 × 4 搭档。实测取值见 [games.csv](data/games.csv)。这 64 局是追加的开发验证，没有动用 holdout。
- 对每个新种子组，搭档相对固定且同一副牌重复用于多个条件。方向统计以手为分母，不作独立同分布假设。按种子分别汇总见 [seeds.csv](data/seeds.csv)。压力组短局较多，覆盖与常规组不同。
- 逐手检查重新推导每个搭档牌位的正反提示。初始入口与项目安装入口的全部 120 局重放文件逐字节相同。安装前额外加强了对未来新增嵌套字段的拒绝检查，未改预测算法。原版与新版测试共 19 项通过。已有 Docker 桥接代码在单元测试时会提示流关闭警告，测试结束后已确认无运行中的容器。

## 运行原生检验

在项目根目录，使用项目虚拟环境和已安装的断网镜像。以下命令不需要密钥。`$work` 是新的本地验证目录。两个输出目录用于比较两次运行的一致性，不会覆盖原实验。

```powershell
$work = 'runs/hanabi_v2_reproduction'
$report = 'reports/SocialExec_20261224/hanabi_loop_v2'
$module = 'socialrsi.experiments.socialexec_loop_hanabi'
$env:HANABI_GUEST_TESTS = '1'
$env:LOOP_DOCKER_TESTS = '1'
.venv/Scripts/python.exe -B -m unittest "$module.test_hanabi" socialrsi.experiments.socialexec_loop.test_loop
.venv/Scripts/python.exe -B -m $module "$work/confirm" --fresh --workers 8
.venv/Scripts/python.exe -B -m $module "$work/release" --fresh --workers 8
```

若要复现原轨迹及分支，需要已有三项实验的私有回执目录。该目录保留在原机器，原始模型文本和密钥不进入本报告。脚本从原局开始在断网环境逐手还原，核对旧观察和反馈，生成仅含本席可见信息与动作的输入记录。

```powershell
$archive = 'C:\Users\ASUS\Documents\Codex\2026-12-23\docs-research-md-monitor-3-16\work\unified_1224\run01'
.venv/Scripts/python.exe -B -X utf8 "$report/tools/recover_prefix.py" $archive "$work/past"
.venv/Scripts/python.exe -B -X utf8 "$report/tools/branches.py" "$work/past" "$work/branches"
.venv/Scripts/python.exe -B -X utf8 "$report/tools/branches.py" "$work/past" "$work/verified_branches"
.venv/Scripts/python.exe -B -X utf8 "$report/tools/summarize.py" $work "$work/recomputed"
```

分支脚本只取原轨迹中模型选 PLAY、且和同局面程序建议不同的全部 18 处。每处先重现相同历史，一侧保留记录动作，另一侧按初始程序出手。为重现原动作，测试脚本收到必错警告时明确确认一次。这个确认是测试操作，不代表模型接受过警告。分歧后两边均自动执行冻结程序，未在变化后的局面挪用旧回复。新旧算法比较和分支得分均为离线诊断，不能用于替代模型的独立整局验证。
