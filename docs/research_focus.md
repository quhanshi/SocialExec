# Current research objective: executable environments for social and mental-state tasks

See the [research index](research/README.md), [paired evidence](research/workspace.md), [original refactoring plan](archive/refactor.md) and [proposed experiments](research/plan.md). Persistent private notes are part of the workspace. The separate Notes arm measures a subset of its capabilities. See the [report index](reports/README.md) for completed comparisons and the [experiment catalog](../experiments/README.md) for current protocols.

## First research work (current priority)

Establish when and why an executable environment improves social and mental-state task performance compared with matched static SKILL and native-action baselines. This is an environment/harness capability study, not an RSI study. Defer recursive self-improvement, autonomous policy evolution, and automatic feedback-to-code optimization until executable environments demonstrate a robust benefit.

Priorities:
- Correct the measurement layer before interpreting improvements: actual native actions must enter official traces; separate no-action-opportunity, technical capability limits, and checker/spec conflicts from social decision failure.
- Investigate benefits across tasks with long context, changing shared state, private information, evidence reconciliation, commitments and perspective tracking. Include non-coding and genuine mental-state reasoning tasks, not just code repair. Keep official tasks, access permissions and scoring rules intact.
- Improve general-purpose executable affordances and ease of use. Avoid scene-specific solvers, hidden checker access, task-specific answer rules or forced tool adoption. Prefer useful reusable state, analysis, verification and explicit action interfaces.
- Measure paired strict pass and gate-conditioned pass, non-coding strata, tool use, actual actions, input/output tokens, elapsed time and reliability. Compare to strong static SKILL and appropriate non-executable controls; report negative and heterogeneous results. An advantage in efficiency may complement accuracy, but do not claim accuracy improvements from usage alone.
- After debugging on prior scenarios, freeze the environment and evaluate on distinct scenarios/seeds and another model. Report the engineering recheck separately from held-out evidence. Do not tune on evaluation feedback.

## Later research work

Only after the first work establishes a reproducible advantage, investigate RSI as a separate extension for learning or improving the environment/harness/decision mechanisms. No RSI experiments are scheduled by the current stage.
