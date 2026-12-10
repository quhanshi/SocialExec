# SocialExec read-only library

The loaded input includes only the current seat's visible messages and its own accumulated library state. Programs can compose the same five operations as the native social tools. Use one Session per execution; keep any additional notes/scripts you choose under /work.

```python
import sys
sys.path.insert(0, "/opt/socialexec/library")
from socialexec_library.session import Session

s = Session()
print(s.state_query(kind="commitment"))
```

- state_update(updates): classify and update entries tied to visible message IDs.
- state_query(**filters): search entries, open questions, conflicts and reply windows.
- solve_options(mode=..., params=..., scenarios=..., candidate_plans=..., objective=..., reuse_cached=...): options, integer_split or schedule.
- check_draft(draft_message=..., planned_action=..., planned_terms=..., public_totals=..., required_tags=..., referenced_entry_ids=...): advisory only.
- simulate_branches(actions=..., hypotheses=...): deterministic conditional comparison, not a prediction of what the partner will do.

Examples and signatures can be inspected from /opt/socialexec/library. Imported library code is immutable. Python processes do not survive calls. Only /work files and supported library updates may persist. Reserved _phase16_* files are experiment infrastructure. Nothing here sends a message: use the outer submit_message tool.
