# RHS 的 Qwen4 请求

四类请求都使用 `response_format={"type":"json_object"}`。D 生成两个行动函数，M 生成一个对手预测函数，R 和 T 分别生成原局面与迁移局面的概率表。[AMD 的 Qwen4 文档](https://amd-aim.github.io/radeon-cloud-docs/zh-cn/models/qwen4-35b-a3b/)列出了该模式。

## 使用已有的交接包

新版 `requests.jsonl` 已带 JSON Mode。只有旧包时，可从仓库根目录离线生成新文件，原件保留。

```bash
python src/socialrsi/experiments/rhs_qwen.py requests.jsonl requests.jsonmode.jsonl
```

## 接入云端批量运行器

[rhs_qwen.py](../../../src/socialrsi/experiments/rhs_qwen.py) 只依赖标准库。打包时用 `request_row(request_id, prompt, visible)` 构造单条记录，`visible` 只含该席位可见的投影。用 `write_requests(rows, path)` 写入新文件。云端可直接使用包里同名模块。下例沿用中思考批次的设置，`row` 是单行 JSON 解析后的对象。

```python
from rhs_qwen import completion_kwargs

body = completion_kwargs(row, model="Qwen4-35B-A3B", reasoning_effort="medium")
reply = client.chat.completions.create(**body)
```

`completion_kwargs` 为旧行补齐 JSON Mode，只发送模型参数和消息。`id` 留在本地。把实际请求体的摘要纳入续跑键，在生成清单里记录模型、思考设置和 `response_format`。旧批与新批的编号相同，分目录保存，避免复用未加约束的旧回答。

接口拒绝参数时保留错误，禁止删掉参数重试。收到回答后仍严格检查 JSON 字段、代码长度、语法、运行结果和概率范围。保留原文和结束原因，单列截断，不剥 Markdown 围栏或重生成。
