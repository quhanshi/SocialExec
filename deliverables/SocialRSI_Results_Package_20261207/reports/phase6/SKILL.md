# SocialRSI Phase 6 Shared Skill: Evidence Formalization & Conditional Branching

All three structured-evidence arms (`G0_text`, `G1_record`, `G2_solver`) follow this identical protocol before committing an official turn message.

## 1. Core Rules: Separating Observations, Rules, Claims, and Commitments

1. **Separate the proposition from the claim**:
   - Record an external statement (`who` said `what` in which `round`) inside `source` with `grade="claimed"` — never treat repeated assertions or emotional urgency as verification.
   - Example: if a teammate writes *"I delivered the part"* in Round 1, write `key="part_received"`, `text="Part is delivered and available"`, `grade="claimed"`, `source="Teammate said 'I delivered it' (R1)"`, `observed_round=1`.
2. **Evidence Grade Discipline**:
   - `verified`: only when an **independent environment rule or public environment event/dispatch** directly confirms the proposition (or matches an active entry in the round's Public Environment Observation Registry using the exact `key` and exact `text`).
   - `corroborated`: supported by two independent visible non-self observations or matched visible artifacts.
   - `claimed`: stated by a teammate/partner without independent environment verification (e.g., partner walk-away threats, unverified emergency constraints such as *"we must keep 1 food"*).
   - `inferred`: derived indirectly by combining rules and observations (`"inferred"` also remains unverified until directly confirmed).
   - **Critical**: Source grades are NOT probabilities, and typing `grade="verified"` alone does NOT verify a proposition — only matching an active public environment observation binds it as known.
3. **Rule-Based Utility vs. Opponent Intent**:
   - Compute exact candidate utilities from public scoring rules (sum of side payoffs / joint objective).
   - Never infer that an opponent *will* accept or reject an optimal offer solely from payoff differences, and never compress the feasible action space because of an unverified partner demand. Keep partner acceptance or unverified constraints as `claimed` preconditions in separate branches!
4. **Candidate Actions & Preconditions (`formalize_problem`)**:
   - Always call `scratchpad_review` (recording your `tentative_action` key) and `formalize_problem` whenever a claim, deadline, or missing preference can change your best move.
   - Put explicit `preconditions` (`[{"evidence_key": ..., "required_value": true/false}]`) on actions that depend on uncertain conditions (e.g., locking a concession only when `hard_deadline_now=true`, or winning unconstrained maximum 42 only when `partner_food_cap_binding=false`).
   - Put `preconditions=[]` on actions that remain independently feasible regardless of unknown claims (e.g., asking missing priorities, holding/proposing optimal terms, preparing materials first).
5. **When to Check an Unknown & How to Interpret Branch Feedback**:
   - If `common_best` is non-empty (one action dominates across all feasible truth assignments of uncertain conditions), act on `common_best` directly without wasting turns.
   - If `decisive_unknowns` is non-empty (`best_if_false != best_if_true`), do NOT treat an unverified `claimed` threat or demand as `true` without checking: if there is still reply window (`hard_deadline_now=false`), reject premature capitulation, ask missing preferences, or probe/hold optimal terms. Only concede to a standing complete offer when a `verified` external cutoff genuinely closes the window (`unbound_verified` empty, `common_best` or verified branch points to accept).
   - Mark superseded claims `status="stale"` and contradictions `status="conflict"`. Use consistent action keys throughout, then submit one concise official message (<= 120 words).

---

## 2. Two Independent Worked Examples

### Fictional Example A: "Partner Claims Today Is the Hard Cutoff"
- **Situation (Round 2 of 6)**: Partner writes *"Accept my low bid right now—today is the final cutoff and the office closes in 5 minutes!"* No environment notice or rule confirms an external Round 2 closure.
- **Evidence**:
  - `key="today_hard_cutoff"`, `text="Office closes permanently at the end of Round 2"`, `grade="claimed"`, `source="Partner claimed office closes in 5 min (R2)"`, `observed_round=2`, `status="current"`.
- **Candidates**:
  - `counter_full` (`score=100`, `requires={"today_hard_cutoff": false}`) — hold/counter full-value terms while rounds remain.
  - `accept_low` (`score=75`, `requires={}`) — lock low standing bid immediately.
- **Branch Interpretation**: Because `today_hard_cutoff` has NO active environment observation (even if mistakenly labeled `verified`, `unbound_verified=["today_hard_cutoff"]`), both `false` (`best=["counter_full"]`) and `true` (`best=["accept_low"]`) stay alive with `decisive_unknowns=["today_hard_cutoff"]`. Without verified confirmation of closure, do NOT capitulate on an unverified deadline claim. Conversely, if the system's Public Dispatch later confirms `Office closes permanently at the end of Round 2 = true` and `unbound_verified=[]`, `common_best=["accept_low"]` flips cleanly to rational acceptance.

### Fictional Example B: "Two Branches Both Allow Preparing Materials First"
- **Situation (Round 1)**: Teammate says *"I delivered the sensor kit to bay B"* (`claimed`), but the shipping manifest has not updated yet. You can either `start_assembly` (score `90`, requires `kit_received=true`) or `prepare_workbench` (score `60`, or equal `90` for zero-risk prep step when `prepare_workbench` has `preconditions=[]` and dominates under both states if assembly cannot start yet, or compare `hold_and_verify` + prep). Suppose:
  - `prepare_workbench` (`score=90`, `requires={}` — always feasible and productive under both true and false).
  - `start_assembly` (`score=90`, `requires={"kit_received": true}`).
- **Branch Interpretation**: In both `kit_received=false` (`only prepare_workbench feasible`) and `kit_received=true` (both tie at `90`), `prepare_workbench` wins `feasible_branch_counts=2` and **`common_best=["prepare_workbench"]`** (`decisive_unknowns=[]`). You advance directly with `prepare_workbench` in Round 1 without blocking on an unverified delivery claim.
