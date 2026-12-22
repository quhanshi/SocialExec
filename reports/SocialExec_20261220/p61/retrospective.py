"""Check R16 eligibility on fixed P60 logs. No code supplied by the model is executed."""
from collections import Counter

from reports.SocialExec_20261220.p60.diagnosis.rhs_diagnostics import inspect_install
from reports.SocialExec_20261220.p60.verify import STUDY, ROOT, check, read, p, sha256_file, write
from reports.SocialExec_20261220.p61.run import HERE
from socialrsi.agents.social_tom.deliberation import conflicts
from socialrsi.agents.social_tom.deliberation.reuse import looks_one_off, static_comparison

BACKUP = ROOT / "runs/socialexec_r15_sources"
OLD_POLICY = {"src/socialrsi/agents/social_tom/" + name for name in ("__init__.py", "workspace_c.py")}


def verified_old(stage):
    folder = STUDY / f"stage{stage}"
    m = read(folder / "frozen_manifest.json")
    check(m == read(folder / "preview_manifest.json"), "Old inputs changed")
    for name, expected in m["hashes"].items():
        file = (BACKUP if name in OLD_POLICY else ROOT) / name
        check(sha256_file(file) == expected, f"Missing or changed R15 source {name}")
    rows = list(p.read_jsonl(folder / "episodes.jsonl"))
    check(Counter(r["record_key"] for r in rows) == Counter(t["record_key"] for t in m["tasks"]),
          "Incomplete P60 stage")
    for r in sorted(rows, key=lambda x:x["record_key"]):
        if r["arm"] == "socialexec":
            yield r, read(folder / r["trace"])


def analyze():
    installs = {}
    other = Counter()
    changes = Counter()
    for stage in (1, 2):
        for row, trace in verified_old(stage):
            g = row["benchmark"]
            for turn in trace["turns"]:
                audit = turn["audit"]
                bash = audit["bash_audit"]
                decision = audit["decision_review"]
                if g != "rhs":
                    check(not audit.get("action_comparison") and not conflicts(bash), "Inspect a signal manually")
                    other[g] += 1
                    changes[g] += int(decision["changed"])
                    continue
                for b in bash:
                    if "compare.py" in b.get("changed", {}):
                        version = b["changed"]["compare.py"]
                        var, value = inspect_install(b["command"], version)
                        source = b["command"].strip().split("\n", 1)[1][:-2].encode()
                        check(version not in installs, "Duplicate source requires per-episode accounting")
                        # Compare S1's original lexical cue and the comment-aware version introduced at SD1.
                        installs[version] = dict(item=row["item_id"], seat=row["evaluated_seat"], version=version,
                                                 installed=turn["turn_idx"], variable=var, value=value,
                                                 flagged=looks_one_off(source), ignoring_comments=static_comparison(source),
                                                 auto_reuse=0, first_reuse=None)
                    if b.get("scheduled_check") and b.get("comparison"):
                        obs = installs[b["comparison"]["version"]]
                        obs["auto_reuse"] += 1
                        if obs["first_reuse"] is None:
                            obs["first_reuse"] = turn["turn_idx"]
    return list(installs.values()), other, changes


if __name__ == "__main__":
    versions, turns, revisions = analyze()
    print("Static cue", sum(x["flagged"] for x in versions), "of", len(versions),
          "prior automatic uses", sum(x["auto_reuse"] for x in versions))
    print("No fresh conflict signal in original logs", dict(turns), "prior revisions", dict(revisions))
    write(HERE / "r15_static_check.csv", versions)
