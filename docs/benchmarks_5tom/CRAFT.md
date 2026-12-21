# CRAFT Builder reliability and candidate controls

Use `craft_all3_fixed_perm_v3` for new runs. Give each run a fresh ID when
changing protocol. Keep v1, v2 and v3 results separate. The main protocol
gives each Director one turn in a seeded order each round. The alternate
`craft_upstream_resample_v3` samples three seats with replacement.

## What v3 changes

Pinned CRAFT revision `04238f3cef6ccf125c63ece5fc301adb188d919d` validates a
normalized coordinate but passes the original string to the board mutation.
For example, placing a block at `(1, 0)` can create a tenth cell alongside
`(1,0)`. The simulator can report success while the progress tracker scores
the original empty cell. Validation also rewrites the recorded move, so an
apparently canonical coordinate in a saved event cannot rule this out.

Before execution, v3 removes whitespace from well-formed, in-bounds
`position` and `span_to` fields in text and JSON actions. Both A and C use
the same Builder parser. It retains v2 support for a bare endpoint or a
literal `span_to:` label and colons in the confirmation. Simulator diagnostics
remain redirected to logging to avoid GBK print failures during validation.
The adapter never substitutes a candidate for an unknown block code or a
failed parse. A failed parse makes the episode unscorable. A move rejected
by CRAFT consumes the turn and counts as a failed move.

The board starts empty. Each Director receives its own target view, the
current board and the previous rounds' public history. The Builder gets the
current board, up to five upstream candidates and this round's discussion.
The Builder has no simulation tools. The progress tracker and placement
correctness flags stay out of the prompts. CRAFT's `overall_progress` is the
mean of IoU, completion fraction and position accuracy. Play ends at the
upstream completion threshold of 0.95 or after 20 rounds.

## Offline checks

Run from the repository root in PowerShell.

```powershell
.venv\Scripts\python.exe -X utf8 -m pytest -q tests/social_tom/test_craft.py tests/social_tom/test_protocol_regressions.py::test_no_implicit_oracle_move_and_no_judge_feedback
.venv\Scripts\python.exe -X utf8 scripts/audit_craft_candidates.py --split screen --out runs/offline_verify/craft_candidates_v3.csv
.venv\Scripts\python.exe -X utf8 -m socialrsi craft preview --split screen --limit 1 --seats D1 --arms A C --repeats 0
```

The three screen openings have 13 candidates, including four spans. The
coordinate regression adds a space after the comma in the starting cell,
the endpoint or both, yielding 21 cases. Feeding these spaced payloads
directly to the pinned simulator, as v2 did, produced 21 successful moves
with extra board keys and 21 incorrect progress values. Parsing them with
v3 reproduced the canonical board, spans and progress in all 21 cases.
These are synthetic formatting tests. They do not estimate the frequency of
such formatting in model responses.

In the archived UTF-8 v1 pair on `structure_008`, D1, seed 700, the Builder
failed to parse at round 16 for A and round 6 for C. Replaying the 15 and 5
earlier completed rounds reproduced each recorded move outcome and progress.
Both failing strings used the explicit span label. The saved prefix of each
response contained the full action fields. Both actions matched offered
candidates and executed after parsing. In the separate original v1 run,
the round 11 A response used the unknown block code `gm`. The new parser
preserved it and the simulator rejected it. These replays do not supply
missing model turns or create new scored episodes.

## Interpretation

The offline control withholds Director messages from the Builder. It selects
from the same visible candidates, requesting clarification when the list
is empty. The random column averages ten seeds. Empty rounds and blocked
target spans are counts for the first-candidate policy.

| Screen item | First | Last | Random mean | Empty rounds | Target spans touching prohibited cells |
|---|---:|---:|---:|---:|---:|
| structure_008 | 0.9848 | 0.9848 | 0.9985 | 0 | 0 |
| structure_013 | 0.3324 | 0.3324 | 0.3324 | 12 | 4 |
| structure_020 | 0.8038 | 0.8038 | 0.8038 | 3 | 2 |

Candidate selection alone reaches the completion threshold on the first
screen item. On the other two items, upstream rules forbid large blocks
touching certain target cells. Treat A/C results here as diagnostics.
High progress alone cannot establish a contribution from Director reasoning.

The [offline screen audit](../../reports/SocialExec_20261220/craft_screen/README.md)
also checks the official Director renderings and legal placement limits.
Even all three target views together can match different valid structures.
The Builder's menu can distinguish some of these structures.

Under the fixed v3 empty-board rules, the [exact score ceilings](../../reports/SocialExec_20261220/craft_screen/CEILINGS.md)
depend on the allowed actions. The Builder prompt asks for a listed candidate
or a clarification. The simulator also accepts legal placements outside the list.

| Screen item | Following the prompt | Simulator with unrestricted legal placements |
|---|---:|---:|
| structure_008 | 1.000000 | 1.000000 |
| structure_013 | 0.332407 | 0.691852 |
| structure_020 | 0.803850 | 0.835283 |

A single post-hoc rule using only the visible structure and candidates reached
all three prompt-constrained maxima in replay. The screen gives this strong
silent baseline zero room for improvement from messages. A weaker Builder
could still benefit from communication. Keep native progress, silent controls
and synthetic tests separate. No holdout was used to choose or verify the rule.
