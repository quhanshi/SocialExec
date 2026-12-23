# Load the seat's current view, request advice and update only this episode's private memory.
import json
import random
from pathlib import Path

import w
import strategy


def main():
    path = Path("memory.json")
    state = json.loads(path.read_text()) if path.exists() else {}
    turn = w.c["round"]
    # Retesting an edit on the same turn must not consume the observation twice.
    before = state.get("before" if state.get("turn") == turn else "after", {})
    memory = json.loads(json.dumps(before))
    random.seed(json.dumps(w.c, sort_keys=True, separators=(",", ":")))
    move, evidence = strategy.advise(w.c, w.moves, memory)
    if not isinstance(move, dict) or not isinstance(evidence, dict):
        raise ValueError("Expected (native move dict, evidence dict)")
    record = json.dumps({"move": move, "evidence": evidence}, allow_nan=False, separators=(",", ":"))
    data = json.dumps({"turn": turn, "before": before, "after": memory}, allow_nan=False)
    if len(data.encode()) > 65536:
        raise ValueError("Keep memory.json below 64 KiB")
    path.write_text(data)
    print(record)


if __name__ == "__main__":
    main()
