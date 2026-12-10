# SocialExec quickstart

Use one Session per run_python call. No sys.path, pip or source reading needed.

    from socialexec import Session
    s = Session()
    s.state().show()

Every convenience result is a dict: use .show() for short output (excerpts),
or index the full fields for computations. Only record actual visible evidence.

## State
    s.record(kind="offer", actor="Partner", subject="meeting", key="slot",
             value="15:00", source="M0001").show()
    s.state(kind="offer").show()
    # s.revise("E0001", op="withdraw", source="M0002").show()

Kinds: fact, offer, commitment, constraint, assumption, open_question.
Use real message/entry IDs. Source None does not verify a claim.
Raw state_query and state_update remain available.

## Allocation
    s.solve_allocation(items={"A":3,"B":2}, self_values={"A":5,"B":1},
                       partner_values={"A":2,"B":4}, objective="max_joint",
                       candidates=[{"A":2,"B":0}], reuse_cached=False).show()

Values are per unit; candidate numbers are own allocation, or [own,other].
Optional min_self, min_other, bounds={"A":[1,3]}. Unknown values are not zero.

## Choices
    s.solve_choices(issues={"slot":{"AM":[10,8],"PM":[4,12]}},
                    candidates=[{"slot":"AM"}], reuse_cached=False).show()

Pairs are [own,other]. Objectives: max_joint, max_self, max_other.
Optional min_self, min_other, forbidden, required_options.

## Schedule
    s.solve_schedule(start_place="Hub", start_time="09:00",
                     travel_minutes={"Hub":{"P":10}},
                     tasks=[{"name":"T","place":"P","window":["09:00","10:00"],
                             "duration_min":20,"required":True}],
                     candidates=[["T"]], reuse_cached=False).show()

Travel matrix is directed; missing edges are unknown, not zero.
Optional precedence=[["T1","T2"]], min_count. Check missing fields and search_status.
Inspect optimal_schedules and candidate_comparisons when relevant.

## Review
    s.review("Please confirm 15:00.", planned_action="ask").show()

Optional planned_terms, public_totals, required_tags, referenced_entry_ids.
A clean check is not proof the decision is correct. Never auto-submits.

## Conditional branches
    s.compare(actions=[{"name":"ask","kind":"ask_and_wait","standing_payoff":8}],
              hypotheses=[{"hypothesis_id":"H1","partner_reaction":"counter",
                           "reaction_payoff":6}]).show()

Hypotheses are assumptions, not predictions. Do not invent probabilities,
payoffs or source IDs. Unknown probabilities remain unknown.

Solver calls reuse cached inputs in the same mode by default. Set
reuse_cached=False for a fresh problem; True for deliberate incremental patches.
All examples above use synthetic data, not task facts. Replace with real inputs.
For one-off state inspection, run_python(script_path="@library/examples/inspect_state.py").
For synthetic solver examples, read @library/examples/demo_solvers.py.
