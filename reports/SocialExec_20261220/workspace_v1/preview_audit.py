"""Render P4 manual S4 receipts two ways, without executing any recorded command."""
from collections import Counter
import hashlib
import json

from socialrsi.adapters.benchmarks.ct import ColoredTrailsAdapter
from socialrsi.agents.social_tom import build_social_tom_agent
from socialrsi.experiments.resources import ROOT
from socialrsi.runtime.storage import read_jsonl
from socialrsi.workspace.shell import legacy_receipt
from socialrsi.workspace.unified import receipt, repeated_read


def opening_bytes():
    """Measure the local first-request representation before any model or shell work."""
    adapter = ColoredTrailsAdapter()
    state = adapter.initialize({"item_id": "ct_b01", "evaluated_seat": "P0", "other_roles": "ToM0"})

    def size(*parts):
        return len(json.dumps(parts, ensure_ascii=False, separators=(",", ":")).encode())

    base = size(*adapter.render_turn_prompt(state, "P0"), None)
    overhead = {}
    for alias in ("C1", "C2", "F4", "S4", "SocialExec"):
        def scripted(model, system, messages, tools, **kwargs):
            assert alias not in overhead
            overhead[alias] = size(system, messages, tools) - base
            return {"text": '{"action":"withdraw"}', "usage": {"input_tokens": 1, "output_tokens": 1}}

        agent = build_social_tom_agent(method_id=alias, benchmark="ct", episode_key="offline",
                                       seat_name="P0", call_model=scripted, model="scripted")
        agent.decide_turn(adapter=adapter, state=state, seat_name="P0", turn_idx=1, tag_prefix="offline")
    return overhead


def audit(benchmark):
    run = ROOT / "runs" / benchmark / f"{benchmark}_as01234_screen_p4"
    manifest = json.loads((run / "frozen_manifest.json").read_bytes())
    assert manifest["split"] == "screen" and manifest["benchmark"] == benchmark
    expected = {t["record_key"] for t in manifest["tasks"] if t["arm_alias"] == "S4"}
    counts = Counter()
    for row in read_jsonl(run / "episodes.jsonl"):
        if row["arm_alias"] != "S4":
            continue
        key = row["record_key"]
        expected.remove(key)
        path = run / "transcripts" / (hashlib.sha256(key.encode()).hexdigest()[:20] + ".json")
        trace = json.loads(path.read_bytes())
        assert trace["record_key"] == key
        counts["episodes"] += 1
        for turn in trace["turns"]:
            seen = []
            for entry in turn["audit"]["bash_audit"]:
                if entry.get("policy_event"):
                    continue
                counts["manual"] += 1
                counts["backend_cap"] += int(entry["truncated"])
                counts["repeat"] += int(repeated_read({"command": entry["command"]}, seen) is not None)
                seen.append(entry)
                old_clip = len(entry["stdout"]) > 1600 or len(entry["stderr"]) > 960
                counts["old_chars"] += len(legacy_receipt(entry))
                counts["new_chars"] += len(receipt(entry, ""))
                counts["old_clips"] += old_clip
                counts["new_clips"] += entry["preview_clipped"]
                counts["new_only_clips"] += entry["preview_clipped"] and not old_clip
    assert counts["episodes"] and not expected
    return counts


if __name__ == "__main__":
    data = {name: audit(name) for name in ("ct", "hanabi", "rhs")}
    data["total"] = {k: sum(v[k] for v in data.values()) for k in data["ct"]}
    data["ct_opening_extra_bytes"] = opening_bytes()
    print(json.dumps(data, indent=2))
