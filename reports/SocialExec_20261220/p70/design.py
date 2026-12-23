"""Frozen inputs for the P70 retest and the matched, withheld-suggestion branch."""
from pathlib import Path

from reports.SocialExec_20261220.p69 import design as old
from reports.SocialExec_20261220.p69.design import (
    CAP, MAX_CALL, MAX_TOKENS, MODEL, ROOT, canonical, frozen, panel, read, references, save_snapshot,
    sha256_file, suite,
)

HERE = Path(__file__).resolve().parent
RUN = ROOT / "runs/socialexec_p70"
CONCURRENCY = 16
DOCKER_SLOTS = 4
ARMS = ("adaptive", "shadow")


def key(case, arm):
    assert arm in ARMS
    return f"{case.index:02d}_{case.game}_{arm}"


def finished(case, arm, folder=RUN):
    return folder / "finished" / (key(case, arm) + ".json")


def protocol(cases):
    previous = read(old.HERE / "preflight.json")
    assert previous["protocol"] == old.protocol(cases)
    src = ROOT / "src/socialrsi"
    files = [HERE / name for name in ("design.py", "play.py", "run.py", "PLAN.md")]
    files += [src / "agents/tool_loop.py", src / "core/models.py", old.HERE / "preflight.json"]
    files += list((src / "agents/socialexec").rglob("*.py"))
    return dict(study="p70_v1", parent_sha256=canonical(previous["protocol"]), model=MODEL, effort="low",
                cases=previous["protocol"]["cases"], max_tokens=MAX_TOKENS, concurrency=CONCURRENCY,
                docker_slots=DOCKER_SLOTS, cost_limit=str(CAP), reserve=str(MAX_CALL), arms=list(ARMS),
                inputs={p.relative_to(ROOT).as_posix(): sha256_file(p) for p in sorted(files)})
