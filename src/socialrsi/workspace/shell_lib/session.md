# Private workspace

Use one Bash call to save and test a recurring calculation.

    cat >auto.py <<'PY'
    # Check observation windows
    from w import c, moves, new_moves, trials, note, notes
    print(len(moves), len(new_moves), len(trials))
    PY
    python auto.py

Only auto.py runs before each later decision. Edit it or rename it to stop.
After an error, fix it and run python auto.py. Output is evidence for you.
Read changing values from c. A trial pairs a past c with moves until your
next decision, including your own move. Initially new_moves contains all moves.

Use note(hypothesis="...", fact="...", question="...") to update any subset
of notes. Each field holds 160 characters. Clear one with an empty string.

Optional Python helpers take your own assumptions.

* w.pool.allocations(bounds, total=None) enumerates bounded nonnegative tuples.
* w.pool.marginals(counts, allowed) assumes uniform draws without replacement.
* w.decision.evaluate(actions, scenarios, score) calls score(action, scenario)
  for each named scenario. regret(rows) uses higher scores as better.
* w.replay, w.bounded_search, w.compare and w.sensitivity have Python docstrings.
