# Primary-Source Benchmark Audit Summary

Audit generated directly from cloned repositories, HuggingFace dataset files (`data/MANIFEST.json`), and downloaded papers (`references/`).

## 1. SimpleToM (`allenai/SimpleToM`, `arXiv:2410.13648` + `arXiv:2610.31060`)

- **Data source**: HuggingFace `allenai/SimpleToM` (SHA `3b97c11760855c83e033f8fef04f80c7e1f55f15`), split `test`.
- **Exact size & pairing**: **1,147** everyday scenarios across 10 information-asymmetry scenario types (`story-data`: 1,147; `mental-state-qa`: 1,147; `behavior-qa`: 1,147; `judgment-qa`: 1,147; total 3,441 QA items). Verified exact 1-to-1 ordered alignment between `story_id` and `{id}_aware`, `{id}_action`, `{id}_judge`.
- **Class balance**: Binary `(A)`/`(B)` — `mental-state-qa`: A=588, B=559; `behavior-qa`: A=589, B=558; `judgment-qa`: A=572, B=575.
- **Official prompt & parsing (`external/SimpleToM/inference/utils.py`, `prompts.py`, and `2410.13648` Appendix K)**:
  - System prompt (baseline): `"You are a helpful assistant."`
  - Baseline user prompt: `question_prompt(story_data)` ending with `What is the correct answer? Respond with just "(A)" or "(B)"`.
  - Generic CoT (`CoT`): `Think step by step to arrive at an answer. Start your response by explaining your reasoning process and end your response with "Therefore, the answer is: " followed by "(A)" or "(B)"`.
  - ToM-oriented CoT (`CoT*`): adds `Think carefully about what each person is aware or not aware of.` before `Start your response...`.
  - System prompt guidance (`SysP` / `SysP*`): injects mental-state consideration instruction into system prompt.
  - Mental-state reminder (`MS remind` / `self_reminder`): prepends `Question: <mental-state MCQ>\nAnswer: (<model_pred>)` via `extra_question`.
  - Oracle reminder (`oracle_reminder`, diagnostic control): injects gold `mental-state-qa` answer via `extra_question` (no behavior/judgment leakage).
- **Historical baselines (`2410.13648` Tables 2–3, `2610.31060` Table 9)**:
  - GPT-4o: MS 95.6%, Behavior 49.5%, Judgment 15.3% (MS remind → Behavior 82.8%, Judgment 42.2%; CoT*+MS remind → 93.5% / 94.7%).
  - Claude-3.5-Sonnet: MS 97.9%, Behavior 67.0%, Judgment 24.9% (MS remind → 96.9% / 84.1%).
  - o1-preview: MS 95.6%, Behavior 84.1%, Judgment 59.5%.
  - DeepSeek-R1: MS 97.3%, Behavior 73.8%, Judgment 65.8%.
  - GPT-5: MS 98.5%, Behavior 64.4%, Judgment 40.0%.
  - `2610.31060` (non-weight-update baselines): Matched ICL improves Behavior on Llama-3.1-8B (28.9% → 66.0%) and GPT-oss-20B (69.6% → 73.4%), while Judgment remains weak (14.0% / 26.8%). Note: BSTTT requires gradient LoRA updates and is excluded per Phase 1 scope (§3).

## 2. Avalon-ToM-Bench (`yenshan0530/Avalon-ToM-Bench`, `arXiv:2608.09638`)

- **Data source**: `external/Avalon-ToM-Bench` (commit `642a049a0da872adbe8a8b6ae7a3c83d06de71ae`).
- **Exact size**: **408** balanced binary T/F ToM items + **34** rules-exam items (`17 True / 17 False`).
  - `merlin_percival_morgana` (Perspective-Taking, Epistemic × Inference): 68 items (36 T / 32 F, 12 scenario clusters).
  - `lady_of_lake` (Strategic Signaling, Epistemic × Action): 140 items (70 T / 70 F, 35 clusters).
  - `switching_suspicion` (Intention Attribution, Motivational × Inference): 60 items (30 T / 30 F, 15 clusters).
  - `evil_protocol` (Tacit Coordination, Motivational × Action): 140 items (70 T / 70 F, 35 clusters).
- **Pairing verification**: Confirmed `cross_split_fact_overlap == 0` and `cross_split_history_overlap == 0` across all 6 split pairs. The 4 cells come from distinct Avalon mechanics/scenarios; **no cross-cell Inference↔Action pairing exists**, so conditional gap `G` will NOT be fabricated on Avalon.
- **Official prompt & parsing (`eval/run_tf.py`, `eval/sys_prompt.txt`)**:
  - `main`: `mode="binary"` (`Answer Yes or No. End with a line: 'ANSWER: Yes' or 'ANSWER: No'`), `factmode="full"`.
  - `abl_gt_strip`: identical prompt with `factmode="strip"` (`fact_povonly`, removing god's-eye hidden roles — important control against role-leakage shortcuts).
  - `rules`: `rules_exam.json` under `mode="binary"`, `factmode="full"`.
- **Historical results (`results/summary.csv`, `2608.09638` Table 1)**:
  - Gemini-2.5-Pro: Rules 97.1%, Avg ToM 89.7% (PT 79.4, SS 87.1, IA 100.0, TC 92.1).
  - GPT-5: Rules 97.1%, Avg ToM 88.5% (PT 82.4, SS 83.6, IA 96.7, TC 91.4).
  - Gemini-2.5-Flash: Rules 94.1%, Avg ToM 86.8%.
  - Qwen3-4B → Qwen3-4B-Thinking: 69.6% → 80.6% (+11.0 pp), while toggling test-time CoT on Qwen3 averaged only +1.1 pp.

## 3. ToMA (`OpenReview: vOKy29Yi8S`, Kang et al.)

- **Availability verdict**: **Public dataset and code unavailable.**
  - `https://openreview.net/pdf?id=vOKy29Yi8S` and `api2.openreview.net/notes?forum=vOKy29Yi8S` returned HTTP 403 (bot/WAF protection).
  - Literature/web verification against KAIST OSI Lab (`kaist-osi`) confirmed no public GitHub repository or dataset release exists for ToMA (*Bridging the Gap between Theory of Mind and Action in LLMs*).
  - Per §5.3, ToMA is NOT synthesized from memory; this unavailability is logged and evaluation proceeds on SimpleToM, Avalon-ToM-Bench, and ToMBench.

## 4. ToMBench (`zhchen18/ToMBench`, ACL 2024)

- **Data source**: `external/ToMBench/data/*.jsonl` (20 task files, **2,860** bilingual ZH/EN items covering 8 ToM tasks & 31 ATOMS abilities).
- **Official prompt (`prompts.py`, `run_api.py`)**:
  - `SystemEvaluatePrompt_en` (direct `[[A]]`..`[[D]]`) and `SystemEvaluatePrompt_en_cot` (step-by-step CoT ending with `[[A]]`..`[[D]]`).
  - Note: Official `get_results.py` falls back to `"A"` when unparseable; our harness preserves unparseable outputs explicitly.
- **Candidate auxiliary subset (Phase 2)**: Action/intention/desire & false-belief foundation subset in English — `Prediction of Actions` (20) + `Completion of Failed Actions` (20) + `Discrepant Intentions` (40) + `Discrepant Desires` (20) + `Multiple Desires` (20) + `Persuasion Story Task` (100) + `False Belief Task` (stratified 120 of 600) = 340 items (or all 6 targeted action/desire/intention files = 220 items + stratified `False Belief Task`).
