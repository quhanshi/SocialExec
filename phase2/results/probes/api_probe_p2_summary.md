# Phase 2 Dual-Model API Probe Summary

- **Timestamp (UTC)**: 2026-12-01T11:29:07.008330+00:00
- **Base URL**: `https://api.galaxywaveai.com/v1`
- **GET /models status**: `200`
- **Verified Target IDs**: `['deepseek-v4.1-flash-1017', 'qwen4-max']`

| Model | Condition | Prompt | OK | Returned Model | Finish | PromptTok | ComplTok | ReasonTok | ContentLen | ReasonLen | Latency(s) | JSONValid | Error |
|---|---|---|---|---|---|---:|---:|---:|---:|---:|---:|---|---|
| `deepseek-v4.1-flash-1017` | `default` | `leduc_action` | True | `deepseek-v4.1-flash-1017` | `length` | 105 | 2048 | 2048 | 0 | 8045 | 16.9746 | False |  |
| `deepseek-v4.1-flash-1017` | `default` | `belief_dist` | True | `deepseek-v4.1-flash-1017` | `length` | 113 | 2048 | 2048 | 0 | 8764 | 15.5695 | False |  |
| `deepseek-v4.1-flash-1017` | `effort_high` | `leduc_action` | True | `deepseek-v4.1-flash-1017` | `stop` | 105 | 206 | 199 | 18 | 715 | 2.1389 | True |  |
| `deepseek-v4.1-flash-1017` | `effort_high` | `belief_dist` | True | `deepseek-v4.1-flash-1017` | `stop` | 113 | 2584 | 2558 | 30 | 10319 | 18.0113 | True |  |
| `deepseek-v4.1-flash-1017` | `effort_max` | `leduc_action` | True | `deepseek-v4.1-flash-1017` | `length` | 105 | 4096 | 4096 | 0 | 15879 | 32.275 | False |  |
| `deepseek-v4.1-flash-1017` | `effort_max` | `belief_dist` | True | `deepseek-v4.1-flash-1017` | `stop` | 113 | 1908 | 1882 | 33 | 7343 | 13.2165 | True |  |
| `deepseek-v4.1-flash-1017` | `thinking_disabled` | `leduc_action` | True | `deepseek-v4.1-flash-1017` | `stop` | 79 | 7 | None | 19 | 0 | 0.5476 | True |  |
| `deepseek-v4.1-flash-1017` | `thinking_disabled` | `belief_dist` | True | `deepseek-v4.1-flash-1017` | `stop` | 87 | 25 | None | 35 | 0 | 0.6693 | True |  |
| `deepseek-v4.1-flash-1017` | `json_object_default` | `leduc_action` | True | `deepseek-v4.1-flash-1017` | `length` | 105 | 2048 | 2048 | 0 | 7685 | 15.829 | False |  |
| `deepseek-v4.1-flash-1017` | `json_object_default` | `belief_dist` | True | `deepseek-v4.1-flash-1017` | `length` | 113 | 2048 | 2048 | 0 | 8656 | 15.3093 | False |  |
| `qwen4-max` | `default` | `leduc_action` | True | `qwen4-max` | `stop` | 98 | 144 | 136 | 19 | 499 | 3.1819 | True |  |
| `qwen4-max` | `default` | `belief_dist` | True | `qwen4-max` | `stop` | 105 | 296 | 267 | 33 | 765 | 3.9555 | True |  |
| `qwen4-max` | `effort_low` | `leduc_action` | True | `qwen4-max` | `stop` | 98 | 116 | 108 | 19 | 392 | 2.7763 | True |  |
| `qwen4-max` | `effort_low` | `belief_dist` | True | `qwen4-max` | `stop` | 105 | 432 | 403 | 33 | 1038 | 5.3884 | True |  |
| `qwen4-max` | `effort_high` | `leduc_action` | True | `qwen4-max` | `stop` | 98 | 144 | 136 | 19 | 499 | 3.0927 | True |  |
| `qwen4-max` | `effort_high` | `belief_dist` | True | `qwen4-max` | `stop` | 105 | 307 | 278 | 33 | 819 | 4.5247 | True |  |
| `qwen4-max` | `effort_max` | `leduc_action` | True | `qwen4-max` | `stop` | 99 | 324 | 316 | 19 | 1222 | 5.7631 | True |  |
| `qwen4-max` | `effort_max` | `belief_dist` | True | `qwen4-max` | `stop` | 106 | 478 | 450 | 32 | 1144 | 5.9985 | True |  |
| `qwen4-max` | `enable_thinking_true` | `leduc_action` | True | `qwen4-max` | `stop` | 98 | 144 | 136 | 19 | 499 | 2.9844 | True |  |
| `qwen4-max` | `enable_thinking_true` | `belief_dist` | True | `qwen4-max` | `stop` | 105 | 348 | 319 | 33 | 834 | 4.2587 | True |  |
| `qwen4-max` | `enable_thinking_false` | `leduc_action` | True | `qwen4-max` | `stop` | 99 | 7 | None | 19 | 0 | 1.6117 | True |  |
| `qwen4-max` | `enable_thinking_false` | `belief_dist` | True | `qwen4-max` | `stop` | 106 | 27 | None | 32 | 0 | 1.3936 | True |  |
| `qwen4-max` | `thinking_enabled` | `leduc_action` | True | `qwen4-max` | `stop` | 98 | 94 | 86 | 19 | 294 | 2.3577 | True |  |
| `qwen4-max` | `thinking_enabled` | `belief_dist` | True | `qwen4-max` | `stop` | 105 | 293 | 264 | 33 | 825 | 4.5292 | True |  |
| `qwen4-max` | `thinking_disabled` | `leduc_action` | True | `qwen4-max` | `stop` | 99 | 7 | None | 19 | 0 | 1.5487 | True |  |
| `qwen4-max` | `thinking_disabled` | `belief_dist` | True | `qwen4-max` | `stop` | 106 | 28 | None | 33 | 0 | 2.0084 | True |  |
| `qwen4-max` | `json_object_default` | `leduc_action` | True | `qwen4-max` | `stop` | 98 | 144 | 136 | 19 | 499 | 3.2629 | True |  |
| `qwen4-max` | `json_object_default` | `belief_dist` | True | `qwen4-max` | `stop` | 105 | 296 | 267 | 33 | 765 | 4.7887 | True |  |
