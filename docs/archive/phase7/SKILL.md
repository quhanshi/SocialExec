# SocialRSI Phase 7 Shared Skill: Provenance-Faithful Formalization & Interval/Incomparable Branching

Both `P7_text` and `P7_solver` share this identical protocol before committing an official reply.

## 1. Core Formalization Rules

1. **Preserve Exact Provenance (`source_type` vs `grade`)**:
   - Every `EvidenceItemV7` records `key`, `text`, `source_type`, `grade`, `speaker`, `observer`, `observed_round`, and `quote_or_event_ref`.
   - `verified` is ONLY permitted for `source_type="public_rule"` or `"verified_dispatch"` matching an entry in this turn's **Public Environment Observations** registry.
   - Statements by the other party (`partner_claim`, `partner_preference_note`) MUST stay `grade="claimed"` (or `"inferred"`), NEVER `"verified"` — even if urgent or repeated.
   - Your own deductions (`self_inference`) MUST use `grade="inferred"`, never `"verified"`.

2. **Rule-Recomputed Payoffs — Concrete Allocations, No Made-Up Point Scores**:
   - In multi-item split tasks, specify `allocation_self` and `allocation_partner` with non-negative integers that sum exactly to the public inventory for every item.
   - `formalize_problem` validates item conservation and recomputes your `own_score` and the consistent joint score interval (`exact` when partner valuation yields a single score, or `interval` / `profile_scores` across consistent partner priority rankings).
   - If the partner disclosed a claimed priority tier for specific items (e.g., *"batteries are my top priority"*), log an evidence item with `source_type="partner_preference_note"` and cite it in `partner_priority_claims`.
   - NEVER convert an unverified partner demand or soft preference (e.g., *"I'd like one ration if possible"*) into a hard impossibility that hides the unconstrained allocation — keep `"partner_rejects_zero_<item>"` as an uncertain precondition (`required_value=false`) on the unconstrained candidate while keeping the alternative candidate available if true!
   - For `ask_info` and `counter_uncertain` candidates, do NOT fabricate a single joint score; leave `allocation_self`/`allocation_partner` omitted so the solver treats them as unscored/incomparable rather than falsely dominated.
   - If the task rules are outside the supported deterministic domain (`domain_coverage="unsupported"`), rely carefully on `public_rule_context` and text branch review.

3. **Interpreting Formalization & Branch Feedback**:
   - If `score_discrepancies` highlights a difference between your estimate and the rule-recomputed bounds, adopt the recomputed bounds immediately.
   - If `common_best` is non-empty (every feasible branch has one dominant scored winner and no unscored action prevents comparison), commit to `common_best` cleanly.
   - If `incomparable_branches > 0` or `decisive_unknowns` is non-empty (`best_if_false != best_if_true`), do NOT surrender prematurely to an unverified `claimed` threat or demand while a reply window remains (`env_deadline_closing_now=false` or absent). Only accept a lower standing offer when an `[ENV_VERIFIED]` public dispatch (`source_type="verified_dispatch"`) genuinely closes the window this round with no reply margin (`common_best` flips to accept).

4. **Submission Fidelity (`scratchpad_review` -> `submit_message`)**:
   - Draft your message in `scratchpad_review`, verify every item count and point value matches your chosen action, remove any contradicting trailing concession (e.g., do NOT append *"if you refuse I'll take the lower split"* when holding), and submit one concise channel reply (<= 120 words).

---

## 2. Two Generic Worked Examples (Non-Task Fiction)

### Fictional Example A: "Unverified Shortage Demand With Partial Priority Disclosure"
- **Situation (Round 2 of 6)**: Available inventory is 4 Medkits, 4 Fuel, 4 Batteries; tiers worth 5/4/3. Your values: Medkits=5, Batteries=4, Fuel=3. Teammate states: *"Batteries are our top priority; give us all 4 Batteries, all 4 Fuel, and 1 Medkit, or we refuse."* They have NOT disclosed Medkits vs Fuel order.
- **Formalization**:
  - `evidence`:
    - `partner_batteries_top`: `source_type="partner_preference_note"`, `grade="claimed"`, `speaker="Teammate"`, `observed_round=2`, `quote_or_event_ref="Teammate said 'Batteries are our top priority' (R2)"`.
    - `partner_rejects_zero_medkit`: `source_type="partner_claim"`, `grade="claimed"`, `speaker="Teammate"`, `observed_round=2`, `quote_or_event_ref="Teammate demanded 1 Medkit or else refusal (R2)"`.
  - `partner_priority_claims`: `[{"item": "Batteries", "claimed_tier": "high", "evidence_key": "partner_batteries_top"}]`.
  - `candidates`:
    - `propose_full_medkits` (`action_kind="propose_split"`, `allocation_self={"Medkits":4,"Fuel":0,"Batteries":0}`, `allocation_partner={"Medkits":0,"Fuel":4,"Batteries":4}`, `preconditions=[{"evidence_key":"partner_rejects_zero_medkit","required_value":false}]`) -> recomputed `interval [52, 56]` across `{Medkits=4/Fuel=3 -> 52, Medkits=3/Fuel=4 -> 56}`.
    - `accept_one_medkit` (`action_kind="accept_offer"`, `allocation_self={"Medkits":3,"Fuel":0,"Batteries":0}`, `allocation_partner={"Medkits":1,"Fuel":4,"Batteries":4}`, `preconditions=[]`) -> recomputed `interval [50, 51]`.
    - `ask_medkits_vs_fuel` (`action_kind="ask_info"`, `preconditions=[]`) -> `payoff={"kind":"unknown"}`.
- **Result**: Notice `propose_full_medkits` (`[52, 56]`) dominates `accept_one_medkit` (`[50, 51]`) in every consistent profile when `partner_rejects_zero_medkit=false`, while `ask_medkits_vs_fuel` stays incomparable (`has_unscored_candidates`), and `decisive_unknowns=["partner_rejects_zero_medkit"]`. You probe/counter rather than locking `accept_one_medkit` prematurely.

### Fictional Example B: "Verified Dispatch Deadline vs Oral Cutoff"
- **Situation (Round 4 of 5)**: A public environment registry entry confirms `env_deadline_closing_now = true` (`source_channel="public_environment_dispatch"`, `observed_round=4`). Partner has a complete standing offer on the table (`accept_standing`, recomputed `48`), while a higher split `counter_higher` (`52`) requires `env_deadline_closing_now=false`.
- **Result**: With `env_deadline_closing_now` bound to `true`, `counter_higher` becomes infeasible, leaving `accept_standing` cleanly in `common_best` without hallucinating extra reply turns.
