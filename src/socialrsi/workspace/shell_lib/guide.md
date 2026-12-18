# Work with the visible history

```python
from w import *
print(messages[-2:])  # e.g. [{'id': 7, 'kind': 'message', 'speaker': 'Jo', 'text': 'Ready?'}]
```

Every new Python process loads **all visible records to date** from `events.jsonl`.
Use `messages` for raw chat, `actions` for receipts, `events` for both.
IDs survive filtering. `context` has the seat, round and visible names.
`history` holds message bodies and may omit speakers. Read `task.md` for instructions,
`transcript.txt` for visible records in prompt format, and `context.json` for public
parameters. A message's `speaker` is separate from `text`. Source code lives in `lib/w/`.

## Bind your judgments to chat

Read the actual wording and source. A question, a denial and a confirmation can
contain the same word. You assign meaning. The library never classifies text.

```python
print(unreviewed())       # inspect new messages, then use their actual ids
mark(7, ready=None)       # Jo asked a question. True confirms, False denies, None means unknown
print(evidence())         # latest per condition, with value, id, speaker and original text
print(confirmed("ready")) # False
```

Keep one-off marks separate from the reusable check. Rerun the check on new
inputs, then review and mark new messages. `mark(8, ready=True, signed=False)`
replaces all judgments for #8. `mark(9)` explicitly marks #9 irrelevant.
`confirmed("ready", "signed")` requires every message reviewed and the latest
judgment for each condition True. A new message blocks confirmation until reviewed.
Judgments are your interpretation, saved in `.evidence.json` at the workspace
root even when running from a subdirectory. If an annotated source changes,
move the file aside and review again.

## Find receipts

```python
hits = matching_entries(people.olivia, rooms.main_hall, after=2)
print([e["id"] for e in hits])   # only successful entries after event 2
```

`entered(person, room, after=2)` gives a bool. Entry does not imply current location.
List handles with `list(people)`. Use `rooms["Main Hall"]` for an exact name if
aliases collide. `objects` and `containers` work the same way.
`expect_entry(person, room)` registers a future entry in `.entries.json`.
`pending()` lists plans lacking a later success. `drop_entry(person, room)` cancels one.

## Replay and search

`replay(initial, records, transition)` applies `transition(state, record)` in order.

```python
def expand(n):
    yield "add", n + 1
    yield "double", 2 * n
print(bounded_search(2, expand, lambda n: n == 5, max_depth=3, max_states=20,
                     key=int, return_actions=True))  # ('double', 'add')
```

With `return_actions=True`, an empty tuple means already done. Without it,
yield successor states and get a state path including the start. Both return
`None` if no path was found within the limits. `key(state)` skips repeats.
The state budget counts the start and each yielded successor.

## Test your assumptions

```python
print(overlap(go=["ok", "done"], wait=["ok"]))  # {'same_reply': 'ok', 'choices': ['go', 'wait']}
table = distinguish([0, 1], ["ask"], lambda world, action: ["ok"], bool)
print(table["ask"])  # {'pairs': 1, 'conflicts': 1, 'unknown': 0, 'witnesses': [(0, 1, 'ok')]}
print(coverage(table))  # text explaining limits of those counts
```

Labels are hypothetical and matched exactly. `compare(candidates, assumptions, evaluate)`
tabulates `evaluate(candidate, assumption)`. `sensitivity` deletes each key or list item
for the `without` runs. Handle missing inputs with `.get()`. Replacements use keys or indices.

```python
print(sensitivity({"ok": True}, lambda d: d.get("ok") is True, {"ok": False}))
# {'baseline': True, 'without': {'ok': False}, 'replaced': {'ok': False}}
```

More examples in `lib/examples/` under `/work` or the portable export.
