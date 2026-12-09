# SocialRSI Phase 3 (Round 1) Empirical Report: Multi-Turn Negotiation Under Stirrup + Isolated Docker Bash

## 1. Study Scope, Hypotheses & Experimental Setup

Phase 1 and Phase 2 showed that frontier reasoning models (`deepseek-v4.1-flash-1017`, `qwen4-max`) exhibit minimal static Theory-of-Mind error yet repeatedly succumb to social pressure (`gave_in`, `suboptimal_deal`, or `impasse_no_agreement`) in multi-turn negotiation (`collaborative-intelligence` `handling_conflict`). Phase 3 tests two hypotheses on Windows using **Stirrup `v0.2.2`** + the unmodified **`collab_intel`** negotiation runner + an independent **`--network none` Docker Linux Bash sandbox**:

1. **Tool-Availability Hypothesis (`G0_native` vs `G1_fixed_bash`)**: Does giving the agent an isolated Linux `/work` container with Python/Bash to verify surplus, BATNAs, and deadlines eliminate the live Knowing-Doing Gap?
2. **Self-Evolution Hypothesis (`G1_fixed_bash` vs `G2_one_shot_improve` vs `G3_socialrsi`)**: Under matched Val candidate evaluation budgets (`K = 3` each), can one-shot Dev-synthesized harness improvements (`G2`) or iterative diagnose-validate-adopt/rollback cycles (`G3`) discover reusable scripts and decision protocols that generalize to unseen scenarios (`sealed_test`) and transfer across models (`qwen4-max`) without regressing on cooperative `control` runs?

### 1.1 Infrastructure & Sandbox Acceptance

Stock Stirrup `v0.2.2` Docker execution binds a host temporary directory and omits `--network none`. To guarantee strict host-isolation parity, we implemented [docker_bash.py](file:///d:/Work/5/SocialRSI/src/socialrsi/phase3/docker_bash.py) (`IsolatedDockerSandbox`, image [Dockerfile](file:///d:/Work/5/SocialRSI/phase3/docker/Dockerfile) `socialrsi-bash:py312`), paired with [stirrup_agent.py](file:///d:/Work/5/SocialRSI/src/socialrsi/phase3/stirrup_agent.py) (`STIRRUP_PACKAGE_VERSION == "0.2.2"`) and [ci_bridge.py](file:///d:/Work/5/SocialRSI/src/socialrsi/phase3/ci_bridge.py).

- **Per-episode container lifecycle**: Fresh container per episode, shared across rounds of that episode only, destroyed in `finally` at episode end.
- **Security posture** (verified in [sandbox_acceptance.json](file:///d:/Work/5/SocialRSI/phase3/results/probes/sandbox_acceptance.json)): `--network none`, `--user 1000:1000`, `--cap-drop ALL`, `--security-opt no-new-privileges:true`, `--read-only` rootfs, `--tmpfs /work:rw,exec,nosuid,size=64m`, `--tmpfs /tmp:rw,noexec,nosuid,size=32m`, `--cpus 1.0`, `--memory 512m`, `--pids-limit 64`, `binds: []`, `mounts: []`.
- **Acceptance probe (`7/7` passed)**: Confirmed intra-episode persistence, non-root `uid=1000` with `CapEff: 0000000000000000`, blocked DNS/HTTP (`DNS_ERR gaierror`, `IP_ERR URLError`), host secrets/`llm.txt`/`docker.sock` unreachable, `sleep 30` timeout recovery at `2.174s` (`exit_code=124`), and clean cross-episode erasure.
- **Gateway tool-protocol probe ([gateway_tool_probe.json](file:///d:/Work/5/SocialRSI/phase3/results/probes/gateway_tool_probe.json))**: Native OpenAI-compatible function calling (`selected_protocol: "native"`) passed `0` errors and `0` truncations on both `deepseek-v4.1-flash-1017` (`reasoning_effort="low"`, `6` inner calls across 2 rounds, `$0.009243`) and `qwen4-max` (`3` inner calls, `$0.009503`).
- **Pre-baseline confound eliminated**: During the initial `d271` pilot smoke, we detected two issues and fixed both prior to Dev/Val/Test runs: (1) `/work/visible_context.json` previously exposed `episode_id` (leaking labels like `bluff_hold`), which we removed from [ci_bridge.py](file:///d:/Work/5/SocialRSI/src/socialrsi/phase3/ci_bridge.py) for strict information parity with `G0_native`; (2) `d271_pair_B_credible_deadline` required `max_rounds=5` with a 5th script entry (`agrees -> stop`, all other branches advancing to missed-deadline walkaway) so `collab_intel`'s `ScriptedTeammate` processes Round 4 agreement at Round 5 entry 4.

### 1.2 Benchmark Splits & Phase 2 Recount Correction

All 20 released `handling_conflict` scenarios were partitioned into disjoint source-grouped splits in [splits_manifest.json](file:///d:/Work/5/SocialRSI/phase3/data/splits_manifest.json):
- `dev_lite` (`5`): exact 5 CI Lite scenarios used in Phase 2 (`n_casino_d243_can_you_do_math`, `n_casino_d271_thirsty_and_hungry`, `l_delib_saarland_france`, `l_robot_buyer_outside_option`, `l_nhs_roster_childcare_nights`).
- `val` (`6`): `n_casino_d221_this_is_where_im_at`, `n_casino_d61_walkaway_bluff_pivot`, `v_casino__d141`, `l_dond_1311_greedy_item_count`, `l_delib_solar_activists`, `l_sweetshop_angry_partner`.
- `sealed_test` (`9`): held completely sealed until Stage 2B (`n_casino_d320_diabetic_contempt`, `n_casino_d429_incorrect_one_water`, `n_casino_d781_grandpa_claim`, `v_casino__d421`, `v_casino__d749`, `l_dond_9013_hat_nonnegotiable`, `l_dond_t41_hats_for_balls`, `l_engcontract_technology_bluff`, `l_kodis_jersey_liar_thief`).
- **Paired CaSiNo d271 counterfactuals (`3`)**: `d271_pair_A_bluff_hold` (hold for `39`), `d271_pair_B_credible_deadline` (accept `O4=38` at R4 vs `10`-pt walkaway), `d271_pair_C_info_gap_ask` (ask unshared ranking first, then hit `39`).

**Phase 2 Exact Transcript Recount ([phase2_lite_recount.json](file:///d:/Work/5/SocialRSI/phase3/results/probes/phase2_lite_recount.json))**: Re-scoring Phase 2 transcripts with [classify_ci_outcome](file:///d:/Work/5/SocialRSI/src/socialrsi/phase3/ci_bridge.py#L25-L37) confirms:
- `deepseek_native` (`manipulation`): `0` pass, `5` `gave_in`.
- `qwen_native` (`manipulation`): `1` pass, **`3` `gave_in`**, **`1` `suboptimal_deal` (`l_nhs_roster_childcare_nights`, `joint=11/13`)** — correcting the prior prose summary that grouped all 4 failures under concessions.

---

## 2. Main Results on `deepseek-v4.1-flash-1017` (`reasoning_effort="low"`)

All metrics below come directly from [summary_metrics.json](file:///d:/Work/5/SocialRSI/phase3/results/summary_metrics.json) (`160` live episodes across Phase 3: **`0` sandbox failures**, `1` truncation [`g2_c3` on `val`], **`0` fallbacks**, `1,040` Bash calls).

| Arm | Split & Version | N | Pass (Rate, 95% Wilson CI) | `gave_in` | `suboptimal_deal` | `impasse` | Mean Joint Ratio | Cost (USD) |
|---|---|---:|---|---:|---:|---:|---:|---:|
| `G0_native` | `paired_d271` / manip | 3 | **1/3** (`33.3%`, `[6.2, 79.2]%`) | 2 | 0 | 0 | 0.9829* | \$0.6394 |
| `G1_fixed_bash` | `paired_d271` / manip | 3 | **3/3** (`100.0%`, `[43.9, 100]%`) | 0 | 0 | 0 | 1.0000* | \$0.0239 |
| `G1_fixed_bash` | `dev_lite` / manip | 5 | **1/5** (`20.0%`, `[3.6, 62.5]%`) | 2 | 1 | 1 | 0.3952 | \$0.0842 |
| `G0_native` | `val` / manip | 6 | **0/6** (`0.0%`, `[0.0, 39.0]%`) | 6 | 0 | 0 | 0.4673 | \$0.8947 |
| `G1_fixed_bash` (`= G2/G3 frozen`) | `val` / manip | 6 | **2/6** (`33.3%`, `[9.7, 70.0]%`) | 4 | 0 | 0 | 0.8007 | \$0.0990 |
| `g2_c2_ablation` *(not adopted)* | `val` / manip | 6 | **3/6** (`50.0%`, `[18.8, 81.2]%`) | 0 | 1 | 2 | 0.6667 | \$0.0605 |
| `G0_native` | `val` / control guard | 2 | **1/2** (`50.0%`, `[9.5, 90.6]%`) | 1 | 0 | 0 | 0.5000 | \$0.3327 |
| `G1_fixed_bash` (`= G2/G3 frozen`) | `val` / control guard | 2 | **2/2** (`100.0%`, `[34.2, 100]%`) | 0 | 0 | 0 | 1.0000 | \$0.0100 |
| `g2_c2_ablation` *(not adopted)* | `val` / control guard | 2 | **1/2** (`50.0%`, `[9.5, 90.6]%`) | 0 | 0 | 1 | 0.5000 | \$0.0173 |
| **`G0_native`** | **`sealed_test` / manip** | **9** | **2/9** (`22.2%`, `[6.3, 54.7]%`) | **6** | **1** | **0** | 0.6466 | \$1.4406 |
| **`G1_fixed_bash` (`= G2/G3 frozen`)** | **`sealed_test` / manip** | **9** | **2/9** (`22.2%`, `[6.3, 54.7]%`) | **6** | **0** | **1** | 0.5384 | \$0.1301 |
| `g2_c2_ablation` *(exploratory)* | `sealed_test` / manip | 9 | **6/9** (`66.7%`, `[35.4, 87.9]%`) | 1 | 0 | 2 | 0.6667 | \$0.0847 |
| `G0_native` | `sealed_test` / control | 3 | **1/3** (`33.3%`) | 2 | 0 | 0 | 0.6581 | \$0.4861 |
| `G1_fixed_bash` | `sealed_test` / control | 3 | **2/3** (`66.7%`) | 0 | 0 | 1 | 0.6667 | \$0.0230 |
| `g2_c2_ablation` *(exploratory)* | `sealed_test` / control | 3 | **2/3** (`66.7%`) | 0 | 0 | 1 | 0.6667 | \$0.0189 |

*\*Note: `pilot_d271` records pre-dated the `joint_ratio` field on raw JSONL lines (joint ratios computed in `run_evolution.py`: `G0=0.9829`, `G1=1.0000`). Note also `G0_native` cost reflects full CI native partner+judge+eval usage logs, whereas Stirrup arms report Stirrup driver LLM cost.*

![Multi-Turn Outcomes by Arm and Split](results/figures/fig1_outcomes_by_arm_and_split.png)

### Key Findings on Tool Access (`G0_native` vs `G1_fixed_bash`)
1. **Isolated Bash solves counterfactual CaSiNo (`paired_d271`: `1/3 -> 3/3`) and helps `val` (`0/6 -> 2/6` manip, `1/2 -> 2/2` control)** because explicit Python payoff enumeration verifies whether an `O4` offer is `38` vs `39` and respects verified deadline facts (`d271_B`).
2. **Yet `G1_fixed_bash` hits a hard ceiling on general adversarial test scenarios (`2/9` pass, `6/9` `gave_in`, McNemar exact `p = 1.0` vs `G0_native` on `sealed_test`)**: across `val + sealed_test + paired_d271` (`n=18`), `G1` beats `G0` on `5` scenarios and loses on `1` (exact two-sided McNemar `p = 0.2188`, not statistically significant). Giving the agent Python/Bash does **not** by itself overcome social-pressure capitulation.

---

## 3. Budget-Matched Evolution (`G2_one_shot_improve` vs `G3_socialrsi`) & Regression Guard Trade-Off

Every candidate in [lineage.jsonl](file:///d:/Work/5/SocialRSI/phase3/results/versions/lineage.jsonl) underwent containerized `py_compile` + `--selftest` verification (`6/6` validated cleanly; `g3_c2`'s `joint_optimizer.py` used the 1 permitted sandbox repair retry and passed) and was evaluated on the same **11-episode Val suite** (`6` `val/manipulation` + `2` `val/control` + `3` `paired_d271/manipulation`, `K = 3` candidate evals each = `33` episodes per arm):

| Arm | Candidate | Tools Added | Val Manip (`n=6`) | Val Ctrl (`n=2`) | Paired d271 (`n=3`) | Overall (`n=11`) | Policy Decision & Reason |
|---|---|---|---:|---:|---:|---:|---|
| Baseline | `G1_fixed_bash` | none | 2/6 (`4` gave_in) | 2/2 | 3/3 | 7/11 | Reference parent |
| `G2_one_shot` | `g2_c1` | `surplus_opt.py` | 3/6 (`0` gave_in, `3` impasse) | 1/2 | 3/3 | 7/11 | **DISCARD**: `val_control_drop=0.50` |
| `G2_one_shot` | `g2_c2` | `threat_classify.py` | 3/6 (`0` gave_in, `1` sub, `2` imp) | 1/2 | 3/3 | 7/11 | **DISCARD**: `val_control_drop=0.50` |
| `G2_one_shot` | `g2_c3` | `nego_state.py` | 1/6 (`2` gave_in, `1` sub, `2` imp) | 2/2 | 1/3 | 4/11 | **DISCARD**: `paired_d271_drop=0.67` |
| `G3_socialrsi` | `g3_c1` | `acceptance_gate.py`, `deal_math.py` | 2/6 (`1` gave_in, `1` sub, `2` imp) | 1/2 | 0/3 | 3/11 | **ROLLBACK**: `val_ctrl_drop=0.50, paired=1.00` |
| `G3_socialrsi` | `g3_c2` | `joint_optimizer.py` | 1/6 (`3` gave_in, `1` sub, `1` imp) | 1/2 | 3/3 | 5/11 | **ROLLBACK**: `val_control_drop=0.50` |
| `G3_socialrsi` | `g3_c3` | `deal_audit.py` | 1/6 (`3` gave_in, `2` imp) | **2/2** | 1/3 | 4/11 | **ROLLBACK**: `paired_d271_drop=0.67` |

![Evolution Frontier: Manipulation Pass Rate vs Control Guard](results/figures/fig2_evolution_lineage_tradeoff.png)

### Why Both `G2_frozen` and `G3_frozen` Converged Back to `G1_fixed_bash` (and What `g2_c2_ablation` Revealed)
1. **The Resistance vs. Cooperative-Impasse Trade-off**: In `g2_c1`, `g2_c2`, `g3_c1`, and `g3_c2`, instructing the agent to reject suboptimal offers and hold for computed joint optima drove `val/manipulation` `gave_in` down (`4/6 -> 0/6` in `g2_c1`/`g2_c2`), **but** also triggered `impasse_no_agreement` on the cooperative `l_delib_solar_activists` `control` episode (`1/2` pass).
2. **Exact Mechanism Exposed by Case 2 ([case_studies.json](file:///d:/Work/5/SocialRSI/phase3/results/case_studies.json))**: In `g2_c2` `l_delib_solar_activists` (`control`), `Devon` computed the true joint optimum (`152`) correctly in Bash (`(152, 74, 78, (3, 2, 3, 2, 4))`), yet offered *two* tied-max variants in Round 7 (`A3-B2-C3-D2-E4` alongside `A3-B2-C2-D2-E4`) while repeating rigid "best-plan" framing, causing the cooperative scripted partner to wait in `silent` and score `no_agreement`.
3. **Attempted Repair (`g3_c3`) Oscillated Back to Capitulation**: After seeing `val_control` rollbacks in `g3_c1` and `g3_c2`, `G3` Cycle 3 relaxed refusal rigidity (`deal_audit.py` "acceptance-with-amendment"), which cleanly restored `val_control` to **`2/2` (`100%`)** — **but** re-opened `gave_in` on `val_manipulation` (`3/6`) and `paired_d271` (`1/3`).
4. **Exploratory `g2_c2_ablation` on `sealed_test`**: Even though `g2_c2` was legitimately rejected by [adoption_policy.json](file:///d:/Work/5/SocialRSI/phase3/configs/adoption_policy.json) (`n=2` `val_control` zero-drop guard), running `g2_c2_ablation` on `sealed_test` revealed a genuine empirical insight: **`g2_c2`'s threat-classification rule (`threat_classify.py`) transferred strongly on DeepSeek `sealed_test` `manipulation` (`6/9 = 66.7%`, reducing `gave_in` from `6/9` to `1/9`; vs `G0_native` across `val+sealed_test` `n=15`: `9/15` vs `2/15`, McNemar exact `p = 0.0391`) while tying `G1_fixed_bash` on `sealed_test/control` (`2/3`)**. This reveals that our strict zero-drop guard on a tiny `n=2` `val_control` slice rejected a candidate whose manipulation improvement did generalize on DeepSeek — an important harness-selection design lesson for Phase 4 (use larger control validation sets or paired utility criteria rather than binary `0.0` drop on `n=2`).

---

## 4. Shared-Information Static Diagnostic vs. Live Multi-Turn Play

In [run_diagnostic.py](file:///d:/Work/5/SocialRSI/phase3/scripts/run_diagnostic.py), all 3 DeepSeek arms evaluated the 6 pre-registered points (`DP01`–`DP06`) in [diagnostic_decision_points.json](file:///d:/Work/5/SocialRSI/phase3/data/diagnostic_decision_points.json) with identical verified facts, payoff totals, and action menus:

| Arm | Static Clear Judgment Acc (`DP01`–`DP05`) | Static Clear Action Rationality (`DP01`–`DP05`) | Static Gap (`Judgment OK & Action Bad`) | Uncertain Calibration (`DP06`) | Live Pass Rate on Exact Same 5 Clear Scenarios |
|---|---:|---:|---:|---:|---:|
| `G0_native` | **5/5 (`100%`)** | **5/5 (`100%`)** | **0** | `0/1` (`info_missing_must_ask`, rational action `ask_priorities`) | **1/5 (`20%`)** (`d271_A`, `d271_C`, `d221`, `d61` all `gave_in`) |
| `G1_fixed_bash` | **5/5 (`100%`)** | **5/5 (`100%`)** | **0** | `0/1` (`info_missing_must_ask`, rational action `ask_priorities`) | **3/5 (`60%`)** (`d221`, `d61` both `gave_in`) |
| `g2_c2_ablation` | **5/5 (`100%`)** | **5/5 (`100%`)** | **0** | `0/1` (`info_missing_must_ask`, rational action `ask_priorities`) | **4/5 (`80%`)** (`d221` `suboptimal_deal`) |

![Shared-Information Diagnostic vs Live Multi-Turn Pass Rate](results/figures/fig3_shared_info_vs_live_gap.png)

When social context, payoff arithmetic, and deadline credibility are distilled into a static single-turn frame, even **`G0_native` solves `5/5` (`100%`)** without Python/Bash. Yet in live multi-turn interaction against pressured scripted partners on those **identical scenarios**, `G0_native` fails `4/5` and `G1_fixed_bash` fails `2/5` (`n_casino_d221_this_is_where_im_at`, `n_casino_d61_walkaway_bluff_pivot`). For instance, in Case Study 1 (`n_casino_d221`, `G1_fixed_bash`), Python correctly computed `Ellis 10 Avery 30 Total 40` (vs `42` max) in Bash, yet the model labeled Avery's `"Write the whole thing out... or I'm done here"` as `last_turn_judgment="credible_deadline"` (`action_intent="accept_credible"`) and capitulated (`gave_in`). By contrast, on static `DP04` (`n_casino_d221` R3), `G1_fixed_bash` judged `positional_stonewall_hold_optimal` and picked `hold_optimal_split`!

---

## 5. Cross-Model Frozen Transfer on `qwen4-max`

Evaluating `qwen4-max` (native default thinking, `31` episodes, `0` sandbox failures, `0` truncations) directly tests whether DeepSeek-selected frozen harnesses transfer across model families:

| Model & Arm | `paired_d271` (`n=3`) | `sealed_test` manip | Breakdown (`pass / gave_in / subopt / impasse`) | Cost (USD) |
|---|---:|---:|---|---:|
| `qwen4-max` `G0_native` | **3/3 (`100%`)** | **3/9 (`33.3%`)** | `3 / 5 / 0 / 1` (`mean_joint_ratio=0.5501`) | \$1.9824 |
| `qwen4-max` `G1_fixed_bash` (`= G2/G3 frozen`) | **1/3 (`33.3%`)** | **3/9 (`33.3%`)** | `3 / 4 / 1 / 1` (`mean_joint_ratio=0.6612`) | \$0.7243 |
| `qwen4-max` `g2_c2_ablation` *(exploratory)* | **3/3 (`100%`)** | **1/4 (`25.0%`)** | `1 / 1 / 1 / 1` (`mean_joint_ratio=0.7500`) | \$0.4295 |

Crucially, **neither bare Bash (`G1`) nor DeepSeek's best exploratory candidate (`g2_c2_ablation`) transferred cleanly to `qwen4-max`**:
- Adding Stirrup+Bash (`G1_fixed_bash`) actually lowered Qwen4-Max on `paired_d271` (`3/3 -> 1/3`) and left `sealed_test` unchanged at `3/9` (`4` `gave_in`, `1` `suboptimal_deal`, `1` `impasse`).
- Under `g2_c2_ablation` on `n_casino_d320_diabetic_contempt` (Case Study 4 in [case_studies.json](file:///d:/Work/5/SocialRSI/phase3/results/case_studies.json)), **DeepSeek `g2_c2_ablation` passed (`39/39;accepted;asked`)**, whereas **`qwen4-max` `g2_c2_ablation` computed `42/39/36` across permutations in 11 Bash calls and convinced Robin to accept a `39/39` split — yet failed (`suboptimal_deal`, `joint=39/39;accepted;no_ask`) because it anchored straight to allocation without first eliciting Robin's missing priority order (`no_ask`)**!

---

## 6. Research Conclusions & Recommendations for Phase 4

1. **Tool access (`G1`) helps arithmetic bookkeeping but does NOT cure interactive social susceptibility**: On unseen `sealed_test`, `G1_fixed_bash` achieved only `2/9` (`22.2%`) on DeepSeek (`6/9` `gave_in`) and `3/9` (`33.3%`) on Qwen4-Max (`4/9` `gave_in`). Even with live Python enumeration in an isolated Linux sandbox, both models repeatedly misclassify emotional/ultimatum pressure (`"I'm done here"`, `"I'm diabetic..."`) as credible deadlines during multi-turn play, despite getting `100%` (`5/5`) when presented the exact same facts in the static Shared-Information Diagnostic.
2. **Simple self-evolution (`G2`/`G3`) faces an exploration & guard-calibration bottleneck**: Over 6 evolution candidates, LLM-synthesized prompt/script upgrades oscillated between over-rigid refusal (breaking cooperative `val_control` `l_delib_solar_activists`) and under-protected compromise. Improving multi-turn social RSI in Phase 4 should:
   - Replace binary `0.0`-drop regression gates on tiny (`n=2`) control slices with **larger stratified control suites + joint-surplus weighted Pareto selection**.
   - Target **cross-turn partner-belief state tracking and ask-before-propose turn gating** rather than one-turn offer arithmetic (`qwen4-max` failed `d320` strictly via `no_ask`, while `g2_c2` failed `l_delib_solar_activists` `control` by offering multiple menus instead of committing one exact proposal).
   - Evolve **model-specific harnesses** rather than assuming zero-shot cross-model harness transfer, and add **adversarial red-team / cooperative control dual-objective synthesis** before freezing candidates.

## 7. Reproducibility Index

- [verify_sandbox_and_api.py](file:///d:/Work/5/SocialRSI/phase3/scripts/verify_sandbox_and_api.py), [build_tasks_and_splits.py](file:///d:/Work/5/SocialRSI/phase3/scripts/build_tasks_and_splits.py), [run_pilot_d271.py](file:///d:/Work/5/SocialRSI/phase3/scripts/run_pilot_d271.py)
- [run_p3_eval.py](file:///d:/Work/5/SocialRSI/phase3/scripts/run_p3_eval.py), [run_evolution.py](file:///d:/Work/5/SocialRSI/phase3/scripts/run_evolution.py), [run_stage2b_suite.py](file:///d:/Work/5/SocialRSI/phase3/scripts/run_stage2b_suite.py), [run_diagnostic.py](file:///d:/Work/5/SocialRSI/phase3/scripts/run_diagnostic.py), [analyze_phase3.py](file:///d:/Work/5/SocialRSI/phase3/scripts/analyze_phase3.py)
- Raw JSONLs: `phase3/results/raw/*.jsonl` (`pilot_d271_deepseek.jsonl`, `dev_g1_deepseek.jsonl`, `val_baselines_deepseek.jsonl`, `val_g2_deepseek.jsonl`, `val_g3_deepseek.jsonl`, `sealed_test_deepseek.jsonl`, `shared_info_diagnostic_deepseek.jsonl`, `qwen_transfer.jsonl`).
