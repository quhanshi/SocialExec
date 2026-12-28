"""Evaluator-only checks. None of these inputs, edits or results enter model messages."""
import ast
import json
import zlib

from socialrsi.workspace.policy_file import PolicyFile
from . import offline, revise
from .semantic import ROOT, OUT, BASE, require, sha


def method(src, fn):
    item, = [n for n in ast.parse(src).body[0].body if isinstance(n,ast.FunctionDef) and n.name == fn]
    return "".join(src.splitlines(keepends=True)[item.lineno-1:item.end_lineno])


def replace(src, fn, substitute):
    f = PolicyFile(src)
    f.apply({"edits":[dict(old_string=method(src, fn), new_string=substitute)]})
    return f.source


def stock_test(src, values):
    # Synthetic isolated inputs verify a function's field dependence, not gameplay with new rules.
    test = f"""    def selftest(self):
        colors = 'RYGWB'
        counts = {values!r}
        view = dict(rank_copies=counts[:], fireworks={{k:0 for k in colors}}, discard_pile=[],
                    partner_hand=[], own_card_knowledge=[{{}}])
        got = self._remaining_counts(view, 0)
        assert all(got[c][r] == n for c in colors for r,n in enumerate(counts))
"""
    variant = replace(src,"selftest",test)
    return offline.guest(zlib.compress(b"[]"),variant)["selftest"]


def fallback_test(src):
    data = (revise.ROOT / "inputs/brief_B.z").read_bytes()
    original = (revise.HERE.parent / "task_table/drafts/brief_tableB.py.txt").read_text(encoding="utf8")
    simpler = replace(src, "fallback", method(original, "fallback"))
    model = offline.guest(data,src)
    first = offline.guest(data,simpler)
    require(model["selftest"]=="ok" and len(model["records"])==448, "invalid replay")
    rows = list(zip(model["records"],first["records"],strict=True))
    good = [(a,b) for a,b in rows if "move" in a and "move" in b]
    return dict(paired=len(good), errors=len(rows)-len(good), first_test=first["selftest"],
                fallback_steps=sum(bool(a["fallback"]) for a,b in good),
                multi_candidate=sum(any(n>1 for n in a["fallback"]) for a,b in good),
                changed=sum(a["move"]!=b["move"] for a,b in good),
                trigger_changes=sum(a["fallback"]!=b["fallback"] for a,b in good))


def main():
    results = {}
    initial = (BASE / "drafts/pure_C.py.txt").read_text(encoding="utf8")
    correction = json.loads((BASE / "pure_C_counts_check.json").read_bytes())
    fixed = PolicyFile(initial)
    fixed.apply(correction["command"])
    sources = {"initial": initial, "one_line": fixed.source}
    for arm in ("plain","docs"):
        for key in ("pure_C", "control_C", "brief_B"):
            tag = arm + "_" + key
            file = ROOT / (tag + ".json")
            if not file.exists():
                continue
            entry = json.loads(file.read_bytes())
            require(sha(entry["source"])==entry["sha"], "unexpected source")
            if entry["status"] != "incomplete":
                sources[tag] = entry["source"]
    for tag, src in sources.items():
        if tag.endswith("brief_B"):
            result = fallback_test(src)
        else:
            result = dict(standard=stock_test(src,[3,2,2,2,1]), simulated=stock_test(src,[2,1,3,1,2]))
        print(tag, result, flush=True)
        results[tag] = dict(result, source_sha=sha(src))
    (OUT/"checks.json").write_text(json.dumps(results, indent=2)+"\n", encoding="utf8")


if __name__ == "__main__":
    main()
