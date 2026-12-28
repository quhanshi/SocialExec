# 复核与复现

这个目录是离线结果包。用 Python 3.12 在本目录运行 `python -B -X utf8 verify.py` 可检查文件摘要、每手正负分、接管动作、分差加总、凭据对应和对照组计数。此命令只用标准库。`proof.csv` 列出参与校验的文件。保留开发方案及追加诊断的时间顺序，见 `PLAN.md`、`CHECKS.md`、`RANDOM_CONTROL.md` 和 `SELECTION.md`。

## 在 SocialRSI 项目复核

在项目根目录使用本项目已有的虚拟环境、TomSup 1.4.1 隔离环境和 `socialexec-ci:py312`。下列命令不用模型，不读取密钥。其中第一行只确定目录，深度复核与页面校验不依赖 Docker。其余原生重放须启动本地 Docker。固定历史和随机替身的重放会产生可比较的缓存，另指定新的输出目录可以避开原记录。

```powershell
$review = 'reports/SocialExec_20261224/rhs_workspace_handoff'
.venv/Scripts/python.exe -B -X utf8 "$review/verify.py" --deep
.venv/Scripts/python.exe -B -X utf8 -m pytest -q -p no:cacheprovider tests/social_tom/test_workspace_handoff.py
.venv/Scripts/python.exe -B -X utf8 "$review/replay.py" dev original
.venv/Scripts/python.exe -B -X utf8 "$review/replay.py" dev decompose
.venv/Scripts/python.exe -B -X utf8 "$review/replay_s4.py" dev
.venv/Scripts/python.exe -B -X utf8 "$review/selection.py" dev
```

也可把离线诊断输出写到新的 `scratch` 子目录。先运行 `native.py` 再运行 `coin.py`。

```powershell
.venv/Scripts/python.exe -B -X utf8 "$review/fixed.py" run scratch
.venv/Scripts/python.exe -B -X utf8 "$review/replicate.py" scratch
.venv/Scripts/python.exe -B -X utf8 "$review/native.py" scratch
.venv/Scripts/python.exe -B -X utf8 "$review/coin.py" scratch
.venv/Scripts/python.exe -B -X utf8 "$review/smoke.py" scratch
.venv/Scripts/python.exe -B -X utf8 "$review/smoke_edit.py" scratch
```

## 输入与代码边界

- `fixed_inputs.json` 是 32 对合成开发前史和存档 Text 概率的必要字段，含**仅供事后评分**的概率标签。来源为 `runs/socialexec_fixed/20261224/复核包.zip` 内的 `official/inputs_scorer_only.json` 和 `official/tables/rhs_points.csv`，原始成员摘要在 `dev/input_hashes.json`。可用 `fixed.dataset(archive=True)` 对照原件。工作区只收到从当前轮以前的已公开动作构造的视图。追加 128 对不含新模型预测。
- 纯程序来自 `reports/SocialExec_20261220/p80/programs/p03.json`。`support.template()` 校验已选定的工作区摘要。交还组件在项目的 `src/socialrsi/workspace/shell_lib/handoff/`，挂载入口是 `src/socialrsi/workspace/handoff.py`。独立压缩包携带对应副本与测试，项目版直接使用源目录。
- `visibility.py` 在真实公开前史中替换不可见字段并检查输入不变。`rate_control/rate.py` 事后按三种接管方式各自的改动概率运行随机替身，可执行 `.venv/Scripts/python.exe -B -X utf8 "$review/rate_control/rate.py" scratch` 在独立输出目录重放。该项只依赖已归档的纯程序前史、均分与随机对照表，不读取新模型回答。
- 付费请求只由 `review.wire` 白名单构造。`dev/native_live.jsonl` 保留每轮本席可见输入的哈希、脚本输出和行动结果，`dev/receipts.jsonl` 保存脱敏回执、输入请求摘要、计费、返回名和已解析的动作。基于同一公开前史可完整重建请求并核验 SHA-256。`receipts.jsonl` 的 `sig` 是实际请求摘要，`request` 是还原为 8192 输出上限后的摘要，供同一场景的重试匹配。`reviews.csv` 的 `receipt_id` 与前者 `id` 对应。两个处理以相同开局产生完全相同输入时复用，费用归第一次调用的处理。不同开局之间不复用。
- `protocol/` 仅存本批次调用与计费脚本的冻结文本，用于核查输出上限、输入范围和单账本断点续跑。无运行数据库、令牌、账户余额、完整配置、原始推理内容或实时请求入口。摘要见 `dev/pins.json`。本地原账本已关闭，不可用本包续费或重启该批次。
- `native.py` 的 `decide` 仅按工作区是否提交动作调用模型。判定何时交还的代码在 `monitor.py`。`analyze.py` 中独立重算预测错误和交还轮次的逻辑仅用于事后审计，无法调度实测。`replay.py` 与 `selection.py` 在对局全部提交以后才可用记录核对反事实。
- 真实 S4 回放用同一输入的已存动作填充模型接口。它检验接管、恢复、当手动作与得分的一致性。S4 的系统消息与本批实测的精简请求有所区别，回放不能当作另一次独立模型实测。
