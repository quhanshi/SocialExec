# API Capability Probe Summary

- **Timestamp (UTC)**: 2026-11-29T14:54:16.811035+00:00
- **Base URL**: `https://api.galaxywaveai.com/v1`
- **Requested Model**: `deepseek-v4.1-flash-1017`
- **GET /models status**: `200`

## Reasoning & Thinking Matrix

| Condition | Prompt | OK | Returned Model | Finish | Prompt Tok | Compl Tok | Reason Tok | Content Len | Reason Text Len | Latency (s) | Error |
|---|---|---|---|---|---:|---:|---:|---:|---:|---:|---|
| default | probe_false_belief | True | deepseek-v4.1-flash-1017 | stop | 85 | 89 | 55 | 124 | 251 | 1.9581 |  |
| default | probe_simpletom_like | True | deepseek-v4.1-flash-1017 | stop | 105 | 281 | 256 | 89 | 1068 | 2.4704 |  |
| default | probe_avalon_like | True | deepseek-v4.1-flash-1017 | stop | 426 | 425 | 422 | 4 | 1803 | 3.3611 |  |
| thinking_disabled | probe_false_belief | True | deepseek-v4.1-flash-1017 | stop | 59 | 61 | None | 250 | 0 | 0.9232 |  |
| thinking_disabled | probe_simpletom_like | True | deepseek-v4.1-flash-1017 | stop | 79 | 33 | None | 135 | 0 | 0.7585 |  |
| thinking_disabled | probe_avalon_like | True | deepseek-v4.1-flash-1017 | stop | 400 | 227 | None | 880 | 0 | 2.0766 |  |
| thinking_enabled | probe_false_belief | True | deepseek-v4.1-flash-1017 | stop | 85 | 91 | 57 | 124 | 255 | 1.082 |  |
| thinking_enabled | probe_simpletom_like | True | deepseek-v4.1-flash-1017 | stop | 105 | 175 | 150 | 99 | 615 | 1.5745 |  |
| thinking_enabled | probe_avalon_like | True | deepseek-v4.1-flash-1017 | stop | 426 | 282 | 279 | 4 | 1170 | 2.3895 |  |
| effort_none | probe_false_belief | True | deepseek-v4.1-flash-1017 | stop | 59 | 70 | None | 295 | 0 | 1.012 |  |
| effort_none | probe_simpletom_like | True | deepseek-v4.1-flash-1017 | stop | 79 | 51 | None | 236 | 0 | 0.926 |  |
| effort_none | probe_avalon_like | True | deepseek-v4.1-flash-1017 | stop | 400 | 108 | None | 446 | 0 | 1.4077 |  |
| effort_low | probe_false_belief | True | deepseek-v4.1-flash-1017 | stop | 85 | 93 | 60 | 125 | 281 | 1.1186 |  |
| effort_low | probe_simpletom_like | True | deepseek-v4.1-flash-1017 | stop | 105 | 509 | 475 | 135 | 1990 | 3.9826 |  |
| effort_low | probe_avalon_like | True | deepseek-v4.1-flash-1017 | stop | 426 | 423 | 420 | 4 | 1724 | 3.9558 |  |
| effort_medium | probe_false_belief | True | deepseek-v4.1-flash-1017 | stop | 85 | 103 | 69 | 124 | 322 | 1.2233 |  |
| effort_medium | probe_simpletom_like | True | deepseek-v4.1-flash-1017 | stop | 105 | 278 | 253 | 99 | 1086 | 2.2095 |  |
| effort_medium | probe_avalon_like | True | deepseek-v4.1-flash-1017 | stop | 426 | 361 | 358 | 4 | 1529 | 3.2905 |  |
| effort_high | probe_false_belief | True | deepseek-v4.1-flash-1017 | stop | 85 | 104 | 72 | 129 | 332 | 1.2499 |  |
| effort_high | probe_simpletom_like | True | deepseek-v4.1-flash-1017 | stop | 105 | 255 | 216 | 157 | 922 | 2.3861 |  |
| effort_high | probe_avalon_like | True | deepseek-v4.1-flash-1017 | stop | 426 | 415 | 412 | 4 | 1750 | 3.2861 |  |
| effort_max | probe_false_belief | True | deepseek-v4.1-flash-1017 | stop | 85 | 82 | 51 | 109 | 231 | 1.1729 |  |
| effort_max | probe_simpletom_like | True | deepseek-v4.1-flash-1017 | stop | 105 | 521 | 485 | 143 | 2062 | 4.1214 |  |
| effort_max | probe_avalon_like | True | deepseek-v4.1-flash-1017 | stop | 426 | 581 | 520 | 235 | 2287 | 5.1429 |  |

## Parameter Interactions

- **max_tokens=128 (thinking enabled)**: ok=True, finish=stop, content_len=124, reason_len=323, compl_tok=104, reason_tok=70
- **max_tokens=2048 (thinking enabled)**: ok=True, finish=stop, content_len=128, reason_len=185, compl_tok=71, reason_tok=38
- **temperature=0.0 (thinking_disabled)**: run1_ok=True, run2_ok=True, identical=False
- **temperature=0.0 (thinking_enabled)**: run1_ok=True, run2_ok=True, identical=True
- **json_object (thinking_disabled)**: ok=True, err=None
- **json_object (thinking_enabled)**: ok=True, err=None
- **Concurrency burst (5 calls)**: 5/5 succeeded
