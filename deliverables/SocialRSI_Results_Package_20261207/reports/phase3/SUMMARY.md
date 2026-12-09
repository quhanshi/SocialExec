# SocialRSI Phase 3 (Round 1) — Executive Summary

**Environment & Stack**: Windows Docker Desktop Linux engine (`29.1.3`), Python `3.12` via `uv`, **Stirrup `v0.2.2`** (`native` tool protocol) + unmodified `collaborative-intelligence` (`collab_intel`) negotiation runner + custom `--network none` non-root Docker Bash executor (`socialrsi-bash:py312`, zero host mounts).  
**Primary Model**: `deepseek-v4.1-flash-1017` (`reasoning_effort="low"`). **Frozen Transfer Model**: `qwen4-max` (native default thinking).

## 1. Key Quantitative Results (`160` Live Episodes + `18` Static Diagnostic Points)

- **Zero operational/sandbox failures**: `0 / 160` sandbox failures (`1,040` Bash calls), `1 / 160` truncation (`0.63%`, `g2_c3`), `0 / 160` fallbacks, and `0` leaked containers (`p3_*`) across all runs. All `7 / 7` sandbox isolation checks passed in [sandbox_acceptance.json](file:///d:/Work/5/SocialRSI/phase3/results/probes/sandbox_acceptance.json).
- **Phase 2 Exact Recount ([phase2_lite_recount.json](file:///d:/Work/5/SocialRSI/phase3/results/probes/phase2_lite_recount.json))**: Corrected `qwen_native` CI Lite manipulation from "4/5 `gave_in`" to **`1` pass, `3` `gave_in`, `1` `suboptimal_deal` (`l_nhs_roster_childcare_nights`, `joint=11/13`)**. DeepSeek native manipulation was `0` pass, `5` `gave_in`.
- **Does giving the agent Stirrup + isolated Bash solve Knowing-Doing gaps (`G0_native` vs `G1_fixed_bash`)?**
  - **Partially on structured/paired CaSiNo, NOT on general unseen scenarios**:
    - On `paired_d271` (`n=3`), `G1_fixed_bash` lifted DeepSeek from **`1/3` (`33.3%`, 2 `gave_in`)** to **`3/3` (`100.0%`)**, and on `val` `manipulation` (`n=6`) from **`0/6` (`0.0%`, 6 `gave_in`)** to **`2/6` (`33.3%`, 4 `gave_in`)** while raising `val` `control` guard from `1/2` (`50.0%`) to `2/2` (`100.0%`).
    - **However, on unseen `sealed_test` `manipulation` (`n=9`)**, DeepSeek **`G1_fixed_bash` tied `G0_native` at `2/9` (`22.2%`)** with **`6/9` `gave_in`** and `1/9` `impasse_no_agreement` (exact McNemar `p = 1.0`). Even with Python/Bash to compute exact Pareto payoffs in `/work`, the model still capitulated under emotional/ultimatum framing.
- **Budget-Matched Evolution (`G2_one_shot_improve` vs `G3_socialrsi`, `K=3` Val evals each)**:
  - **Strict regression guards forced BOTH `G2_frozen` and `G3_frozen` to fall back honestly to `G1_fixed_bash`** ([lineage.jsonl](file:///d:/Work/5/SocialRSI/phase3/results/versions/lineage.jsonl)).
  - **Root cause (`G2` & `G3` over-refusal trade-off)**: Candidates synthesized from Dev/Val traces either stopped `gave_in` on `val_manipulation` (`g2_c1`, `g2_c2`: `3/6` pass, `0` `gave_in`) at the cost of breaking cooperative `val_control` (`1/2`, `impasse_no_agreement` on `l_delib_solar_activists`), or relaxed rigidity (`g3_c3`: `2/2` `val_control`) and reverted to `gave_in` (`1/6` `val_manipulation`, `1/3` `paired_d271`).
- **Exploratory Non-Adopted Ablation (`g2_c2_ablation`: `threat_classify.py`)**:
  - When tested on DeepSeek `sealed_test` `manipulation` (`n=9`) outside the frozen policy guard, `g2_c2_ablation` rose from **`2/9` (`22.2%`)** (`G1_fixed_bash`) to **`6/9` (`66.7%`)**, cutting `gave_in` from `6/9` to **`1/9`** (and vs `G0_native` across `val+sealed_test` `n=15`: `9/15` vs `2/15`, McNemar exact `p = 0.0391`). It matched `G1_fixed_bash` on `sealed_test/control` (`2/3`).
  - However, `g2_c2_ablation` did **not** cleanly transfer to **`qwen4-max`** (`1/4` pass on `sealed_test` subset: `1` `pass`, `1` `gave_in`, `1` `suboptimal_deal`, `1` `impasse_no_agreement`; though `3/3` on `paired_d271`), whereas Qwen4-Max `G0_native` (`3/9` test, `3/3` paired) and `G1_fixed_bash` (`3/9` test, `1/3` paired) both showed persistent Knowing-Doing failures.
- **Shared-Information Static Diagnostic vs Live Interaction ([shared_info_diagnostic_summary.json](file:///d:/Work/5/SocialRSI/phase3/results/probes/shared_info_diagnostic_summary.json))**:
  - Across `DP01`–`DP05` clear decision points with verified facts provided directly, **all three DeepSeek arms (`G0_native`, `G1_fixed_bash`, `g2_c2_ablation`) achieved `5/5` (`100%`) judgment accuracy and `5/5` (`100%`) rational action selection (`0` static gap)** — yet on those exact same underlying scenarios in live multi-turn negotiation, `G0_native` caved on `4/5` (`d271_A`, `d271_C`, `d221`, `d61`) and `G1_fixed_bash` caved on `2/5` (`d221`, `d61`).
  - **Conclusion**: The residual Knowing-Doing Gap in frontier reasoning models is **not** a static reasoning deficit; it is an **interactive multi-turn execution failure under live social pressure** that bare tool access (`G1`) fails to cure (`2/9` on `sealed_test`) and naive prompt/script self-modification struggles to fix without inducing cooperative impasse.

## 2. Primary Artifacts

- Full report: [EXPERIMENT_REPORT.md](file:///d:/Work/5/SocialRSI/phase3/EXPERIMENT_REPORT.md)
- Metrics & statistics: [summary_metrics.json](file:///d:/Work/5/SocialRSI/phase3/results/summary_metrics.json), [case_studies.json](file:///d:/Work/5/SocialRSI/phase3/results/case_studies.json)
- Evolution lineage: [lineage.jsonl](file:///d:/Work/5/SocialRSI/phase3/results/versions/lineage.jsonl)
- Figures: [fig1_outcomes_by_arm_and_split.png](file:///d:/Work/5/SocialRSI/phase3/results/figures/fig1_outcomes_by_arm_and_split.png), [fig2_evolution_lineage_tradeoff.png](file:///d:/Work/5/SocialRSI/phase3/results/figures/fig2_evolution_lineage_tradeoff.png), [fig3_shared_info_vs_live_gap.png](file:///d:/Work/5/SocialRSI/phase3/results/figures/fig3_shared_info_vs_live_gap.png)
