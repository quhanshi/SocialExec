# RHS 并发负载

一条 P6 样本在 Docker 回存工作区时报告 Go 运行时无法分配内存。同机负载较高时，33 个 RHS 对局的 TomSup 进程及其启动器合计有约 51.4 GiB 私有提交内存，系统可提交余量一度只剩 4.15 GiB。那时仍有约 35 GiB 空闲物理内存。这解释了为什么只看物理内存或网关并发容易漏掉这类风险。没有证据表明该条样本是模型动作解析失败。

## 同机进程对照

使用同一隔离解释器和同一 TomSup 1.4.1 原生 worker，在导入后取得进程统计。单位为 MiB，按 1,048,576 字节计算。每项各测一次，线程数包括导入过程中其他库的线程。

| 设置 | 私有提交 | 工作集 | 进程线程数 |
|---|---:|---:|---:|
| [默认](default.json) | 1,595.0 | 148.7 | 55 |
| [限制数值库线程](one.json) | 117.9 | 147.4 | 9 |

提交内存降低约 92.6%，工作集基本不变。限制单个对局的数值库线程数，同时保留多局并行。仅设置 TomSup 的两个子进程入口，环境检查和实际对局。没有更改系统设置或原来的随机种子。单次加载耗时有波动，不能据此宣称运行加速。

## 输出一致性

在单线程配置下逐局重置相同的角色、种子和对手，输入每手原本已落下的本座行动。检查 P3 48 局、Fix 17 局、P4 28 局、P5 33 局、P7 8 局，共 134 局、6,700 轮。每轮对手动作、双方收益、环境记录的两项概率或空值都与原始记录完全相同。样本取自当时已完成的记录。只是不变性验证，不是在重复检验哪种方法得分更高。

在项目根目录运行[核验脚本](threads.py)。以下命令只在新建的当前 PowerShell 会话中临时设定变量，退出会话即可恢复。第二条复核会纳入后来完成的局。

```powershell
$python = '.cache/rhs_tomsup_141/Scripts/python.exe'
$probe = 'reports/SocialExec_20261220/rhs_diagnostic/threads.py'
& $python -I -X utf8 -B $probe
$env:OPENBLAS_NUM_THREADS = '1'
$env:OMP_NUM_THREADS = '1'
$env:MKL_NUM_THREADS = '1'
& $python -I -X utf8 -B $probe --runs runs/rhs/rhs_as012_screen_p3 runs/rhs/rhs_s12_fixed_screen_v1 runs/rhs/rhs_as01234_screen_p4 runs/rhs/rhs_s0456_screen_p5 runs/rhs/rhs_s047_screen_p7
```
