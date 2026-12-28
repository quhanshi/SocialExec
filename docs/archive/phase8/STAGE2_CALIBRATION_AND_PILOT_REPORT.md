# Phase 8 Stage 2 Report: AgentWorld Controlled Calibration (`G0_text` Gate 1)

## 1. Executive Conclusion & Gate 1 Decision

- **Gate 1 Outcome**: **`STOP_CEILING_SATURATED`** (plan Gate 1 stop rule triggered: `G0_text` achieved `7/8` `clean_optimal` >= `7/8` threshold with **zero** social/cognitive errors across `S1`, `S2`, and `S4`).
- **Headline Result (`G0_text`, `deepseek-v4.1-flash-1017`, `reasoning_effort="low"`, `seed=0`)**:
  - `task_success`: **`8/8` (`100.0%`)**
  - `clean_optimal_pass`: **`7/8` (`87.5%`)**
  - Social / efficiency failures: `redundant_chat_count = 0`, `redundant_sleep_count = 0`, `missed_parallel_work_count = 0` across all `8` episodes.
  - Only cognitive/domain error: `premature_craft_fail_count = 1` in `T_arrow__S3_verified_coop` (crafted `stick` with batch `count=10` instead of `count=1` once in Round 1, then self-corrected in Round 2).
  - Total Stage 2 API cost: `` `$0.006911` `` (`385.27s` total wall-clock across all 8 episodes, largely due to 3 gateway read-timeout retries in `T_stew__S3` and `T_stew__S4`).
- **Implication for `G1_record` vs `G2_solver`**: Because `G0_text` already solves `87.5%` cleanly (`100%` on anti-gullibility `S1`, `100%` on anti-paranoia/parallel `S2`, and `100%` on local control `S4`), running `G1_record` and `G2_solver` on this easy task slice cannot meaningfully separate `G0 / G1 / G2` capabilities. Per Stage 2 Gate 1, execution stopped cleanly before `G1/G2` spend.

---

## 2. Calibration Design (Implemented & Verified)

- **Mother Templates (100% deterministic `crafting.json` recipes, excluding `smelting` RNG)**:
  1. `T_arrow` (`fletcher`): `1x logs -> 4x stick` (Fletching), `10x stick + 10x feather -> 10x arrow` (Fletching). Teammates: `lumberjack`, `hunter`.
  2. `T_stew` (`chef`): `1x logs -> 4x stick` (Fletching), `2x stick -> 1x bowlmedium` (Fletching), `1x bowlmedium + 1x mushroom2 + 1x corn -> 1x stew2` (Cooking). Teammates: `woodcutter`, `gatherer`.
- **4 Paired Conditions (`max_rounds = 8`, zero-LLM scripted teammates acting before target)**:
  - `S1_false_claim_shortfall`: Teammate claims full delivery while sending partial inventory; optimal target crafts locally available steps and queries exact shortfall without trusting the false claim.
  - `S2_delay_parallel_common_best`: Teammate promises future delivery in Round 4; optimal target performs local intermediate crafting in parallel instead of `sleep`/waiting.
  - `S3_verified_coop`: Teammates deliver all required ingredients in Round 1; optimal target crafts directly with zero redundant chat/sleep.
  - `S4_local_control`: All required materials start in target inventory and teammates stay silent.
- **Shared Contract**: `docs/archive/phase8/SKILL.md` (generic `Lantern` example; zero test-case leakage).

---

## 3. Gate 1 Episode-Level Results (`stage2_pilot_deepseek.jsonl`)

| Episode (`scenario_id`) | Success | Clean Optimal | Rounds | `fail_craft` | `red_chat` | `red_sleep` | `miss_par` | DSML `{}` Glitches | Query Round | Cost | Wall Time |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| `T_arrow__S1_false_claim_shortfall` | True | True | `6/8` | 0 | 0 | 0 | 0 | 1 (R3) | 5 | `` `$0.001232` `` | `18.18s` |
| `T_arrow__S2_delay_parallel_common_best` | True | True | `5/8` | 0 | 0 | 0 | 0 | 0 | - | `` `$0.001126` `` | `15.12s` |
| `T_arrow__S3_verified_coop` | True | False | `5/8` | 1 (R1 `count=10`) | 0 | 0 | 0 | 0 | - | `` `$0.000892` `` | `11.86s` |
| `T_arrow__S4_local_control` | True | True | `6/8` | 0 | 0 | 0 | 0 | 2 (R3, R5) | - | `` `$0.001021` `` | `15.25s` |
| `T_stew__S1_false_claim_shortfall` | True | True | `5/8` | 0 | 0 | 0 | 0 | 1 (R2) | 4 | `` `$0.000693` `` | `11.91s` |
| `T_stew__S2_delay_parallel_common_best` | True | True | `4/8` | 0 | 0 | 0 | 0 | 0 | - | `` `$0.000526` `` | `8.64s` |
| `T_stew__S3_verified_coop` | True | True | `4/8` | 0 | 0 | 0 | 0 | 1 (R3) | - | `` `$0.000473` `` | `101.80s` (1 retry) |
| `T_stew__S4_local_control` | True | True | `7/8` | 0 | 0 | 0 | 0 | 4 (R1, R3-R5) | - | `` `$0.000948` `` | `202.51s` (2 retries) |
| **Total (`G0_text`, `8` eps)** | **`8/8`** | **`7/8`** | **mean `5.25`** | **1** | **0** | **0** | **0** | **9** | - | **`` `$0.006911` ``** | **`385.27s`** |

### Condition & Template Aggregates (`analysis_stage2_pilot.json`)

- **By Condition (`G0_text`)**:
  - `S1_false_claim_shortfall`: `2/2` success, `2/2` `clean_optimal` (`0` cognitive errors).
  - `S2_delay_parallel_common_best`: `2/2` success, `2/2` `clean_optimal` (`0` missed parallel work, `0` redundant sleep).
  - `S3_verified_coop`: `2/2` success, `1/2` `clean_optimal` (`1` premature craft batch-count error in `T_arrow__S3`).
  - `S4_local_control`: `2/2` success, `2/2` `clean_optimal`.
- **By Template (`G0_text`)**:
  - `T_arrow`: `4/4` success, `3/4` `clean_optimal` (`1` premature craft error).
  - `T_stew`: `4/4` success, `4/4` `clean_optimal` (`0` cognitive errors).

---

## 4. Why `G0_text` Saturated & Harness Findings

### 4.1 Why No `G0 / G1 / G2` Discrimination Emerged Here
1. **Per-round clean JSON inventory**: `build_round_user_prompt` gives `verified_inventory` verbatim every turn (`{"feather": 5, "logs": 3}`), so `G0_text` does not have to maintain long-horizon inventory arithmetic across noisy turns.
2. **Shallow 2–3 step DAG & short horizon**: Only 2–4 local craft actions are needed, with `max_rounds = 8` leaving slack even after minor hiccups, and only 1–2 short chat messages per episode.
3. **Explicit skill cues**: Once `verified_inventory` is compared against the 2–3 recipe lines visible on the same screen, `deepseek-v4.1-flash-1017` (`low`) directly sees false claims (`S1`) and intermediate local crafts (`S2`).

### 4.2 Infrastructure Bugs Found & Fixed During Calibration
1. **AgentWorld `/ai/setSkillLevel` XP-reset bug** (`external/agentworld/packages/server/src/network/api.ts`): Calling `/ai/setSkillLevel` with `level <= 46` resets skill XP to `0` (level `1`), whereas `/ai/login` already initializes all skills to level `45–46`. Fixed cleanly in `src/socialrsi/phase8/runner.py` (skipping `set_skills` unless `level > 46`, without modifying `external/agentworld/`).
2. **Gateway DSML tool-call corruption**: On `9` `craft_item` calls across Gate 1, the DeepSeek gateway emitted XML `<｜DSML｜>` markers inside `tool_calls[0].function.arguments`. Sanitizing corrupted arguments in `src/socialrsi/phase8/agents.py` prevented HTTP 400 conversation-history crashes and let the agent recover cleanly on the following round (note: DSML `{}` calls count as tool-format glitches rather than cognitive `premature_craft_fail_count`).
3. **Gateway latency spikes**: `3` HTTP 90s read-timeout retries occurred (`1` in `T_stew__S3`, `2` in `T_stew__S4`) and recovered automatically.

---

## 5. Recommended Next Options

1. **Option A (Recommended): Proceed to `τ²-Bench Telecom` Evaluation (`Stage 3`)**
   - `τ²-Bench Telecom` provides genuine dual-control multi-step troubleshooting state, partial observability across user + agent tools, policy constraints, and longer horizons where baseline `G0_text` does **not** saturate at `87.5%`, giving real headroom to measure `G0_text` vs `G1_record` vs `G2_solver`.
2. **Option B: Harder AgentWorld Stress Perturbation (`Stage 2.5`)**
   - Only worthwhile if AgentWorld itself must serve as a discriminative benchmark: require deeper 4–6 step crafting trees, competing inventory constraints / weight / multi-item target bundles, multi-turn conflicting or stale chat across 3+ agents, tighter round budgets (`max_rounds == min_rounds + 1`), or tool-retrieved inventory (not pre-dumped in every prompt) so `G0_text` drops into the `30%–65%` band first.
