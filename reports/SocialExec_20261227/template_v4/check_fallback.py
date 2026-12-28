"""Offline integration check with fixture replies, the real guest and local development records."""
import json
from pathlib import Path

from . import local, native, study
from .test_fallback import FIRST, LAST


def fixture(source):
    def ask(*_):
        return json.dumps({"variants": [source]})
    return local.generate_fallback(ask)


def native_check(job):
    old = json.loads((study.ROOT / "pure" / "V010_v4.json").read_bytes())
    for label, src in (("first_eligible", FIRST), ("last_eligible", LAST)):
        files = local.initial_files(job.data, reviewed=True, fallback=fixture(src))
        result = native.play(job, label, files)
        def actions(r):
            return [(t["observation_sha256"], t["move"], t["public_feedback"]) for t in r["turns"]]
        if src == FIRST:
            assert actions(old) == actions(result) and old["score"] == result["score"]
        else:
            assert actions(old) != actions(result)
        print("native", label, len(result["turns"]), result["score"], flush=True)


def snapshots():
    from ..v4_generality import audit
    # The policy receives only a visible state. Keep old actions and branch labels on the host.
    with audit.HLE(Path(".cache/v4-generality-20261227")) as engine:
        for arm in ("sibling", "v4"):
            rows = []
            for mode in ("pure", "replication"):
                for file in sorted((study.ROOT / mode).glob("*_" + arm + ".json")):
                    for state, turn in audit.frames(json.loads(file.read_bytes()), engine):
                        action, branch, _, _ = audit.propose(state, arm == "v4")
                        assert action == turn["move"]
                        rows.append((state, branch, action))
            yield arm, rows


def check_hooks(task):
    from base64 import b64encode
    from zlib import compress
    total = changed = controls = 0
    for arm, rows in snapshots():
        workspace = local.workspace if arm == "sibling" else local.reviewed_workspace
        with workspace(task, fallback=fixture(LAST)) as ws:
            ws.run("""import strategy, generated, base64, zlib
original = generated.Rules.fallback
calls = []
def probe(self, c, rows):
    calls.append(len(rows))
    return original(self, c, rows)
generated.Rules.fallback = probe
def check(state):
    calls.clear()
    action = strategy.advise(state, [], {})[0]
    return [action, calls.copy()]
print('true')""")
            for offset in range(0, len(rows), 24):
                if offset % 1200 == 0:
                    print("checked", arm, offset, "/", len(rows), flush=True)
                batch = rows[offset:offset+24]
                blob = b64encode(compress(study.dump([s for s, _, _ in batch]).encode())).decode()
                got = ws.run(f"states=json.loads(zlib.decompress(base64.b64decode({blob!r})))\n"
                             "print(json.dumps([check(s) for s in states]))")
                for (state, branch, old), (action, calls) in zip(batch, got, strict=True):
                    if branch != "fallback":
                        assert not calls and action == old
                        controls += 1
                        continue
                    eligible = [a for a in state["legal_moves"] if a["action_type"] != "PLAY"]
                    assert calls == [len(eligible)] and action == eligible[-1] and old == eligible[0]
                    total += 1
                    changed += int(old != action)
    assert total == changed == 293 and controls == 10182
    print("fallback", total, "changed", changed, "unchanged controls", controls)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions are required")
    study.plan.check_images(benchmarks=("hanabi",))
    job = study.cases()["V010"]
    native_check(job)
    check_hooks(job.data)
