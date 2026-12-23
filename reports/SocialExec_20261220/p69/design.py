"""P69 uses only the P68 pilot conditions, never the running baseline results."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from reports.SocialExec_20261220.p66.core import canonical, frozen, read, save_snapshot, sha256_file, work
from reports.SocialExec_20261220.p67 import design as p67
from reports.SocialExec_20261220.p67.meter import CAP, MAX_CALL
from reports.SocialExec_20261220.p68 import plan
from socialrsi.experiments import social_tom_suite as suite
from socialrsi.runtime.storage import read_jsonl

HERE = Path(__file__).resolve().parent
ROOT = plan.ROOT
RUN = ROOT / "runs/socialexec_p69"
ARMS = ("read", "edit")
CONCURRENCY = 2
MODEL = "deepseek-v4.1-flash-1214"
MAX_TOKENS = 32768
# Start both seats of the first CT board, both roles of the first RHS seed and the first Hanabi deck.
# Extensions are ordered by the P67 registration index. Admission depends only on remaining funds.
ORDER = (("ct", 0), ("rhs", 0), ("hanabi", 0), ("ct", 1), ("ct", 2), ("ct", 3), ("ct", 4),
         ("hanabi", 1), ("hanabi", 2))
MINIMUM = {"ct": "0.12", "rhs": "0.42", "hanabi": "0.68"}


@dataclass(frozen=True)
class Case:
    index: int
    task: object
    template: object
    image: str

    @property
    def game(self):
        return self.task.benchmark

    @property
    def pair(self):
        return self.task.pair_key

    def key(self, arm):
        assert arm in ARMS
        return f"{self.index:02d}_{self.game}_{arm}"


def panel():
    if not __debug__:
        raise RuntimeError("Checks must remain enabled")
    assert CAP == 3 and str(MAX_CALL) == "0.06"
    design = read(plan.P67 / "design.json")
    pilot = plan.schedule()[:plan.PILOT]
    tasks = {t.pair_key: t for t in pilot}
    assert len(tasks) == 15 and all(t.model == MODEL and t.effort == "low" for t in pilot)
    templates = {g: work(name) for g, name in p67.STRATEGIES.items()}
    assert all(t.sha256 == design["strategies"][g]["p66"] for g, t in templates.items())
    images = read(plan.P67 / "local_lock.json")["images"]
    cases = []
    for game, index in ORDER:
        for row in design["local_rows"]:
            spec = row["task"]
            if not row["wave"] or row["index"] != index or spec["benchmark"] != game:
                continue
            t = tasks[spec["pair_key"]]
            assert t.budget_policy.max_tokens_per_call == MAX_TOKENS
            cases.append(Case(len(cases) + 1, t, templates[game], images["guest"]))
    assert len(cases) == 15 and {c.pair for c in cases} == set(tasks)
    return cases


def references(cases):
    """Only for local validation and scoring. Never part of the actor's inputs."""
    wanted = {c.pair: c for c in cases}
    rows = {}
    for r in read_jsonl(plan.P67 / "episodes.jsonl"):
        pair, arm = r["pair"], r["arm"]
        if pair in wanted and arm in ("p66", "text"):
            assert r["opening"] == wanted[pair].task.opening_sha256 and (pair, arm) not in rows
            assert r["moves_sha256"] == canonical(r["moves"]) and r["score"] is not None
            rows[pair, arm] = r
    assert len(rows) == len(cases) * 2
    return rows


def protocol(cases):
    assert all(mod.check_deps()["ready"] for mod in p67.MODULES.values())
    images = read(plan.P67 / "local_lock.json")["images"]
    assert suite._docker_image_id("socialexec-ci:py312") == images["guest"]
    assert p67.MODULES["hanabi"].hle_image_id("socialexec-hle:54e7959") == images["environment"]
    src = ROOT / "src/socialrsi"
    files = [HERE / name for name in ("design.py", "workspace.py", "play.py", "run.py", "PLAN.md")]
    files += [plan.P67 / name for name in ("design.py", "world.py", "meter.py")]
    files += [plan.P67.parent / "p68/plan.py", src / "experiments/social_tom_suite.py",
              src / "adapters/models/tool_chat.py", src / "runtime/transport.py", src / "runtime/accounting.py"]
    for folder in ("workspace", "agents/social_tom", "adapters/benchmarks/ct",
                   "adapters/benchmarks/rhs", "adapters/benchmarks/hanabi"):
        files.extend((src / folder).rglob("*.py"))
    return dict(study="p69_v1", export=plan.EXPORT, model=MODEL, effort="low", images=images,
                max_tokens=MAX_TOKENS, concurrency=CONCURRENCY, cost_limit=str(CAP),
                reserve=str(MAX_CALL), minimum=MINIMUM, arms=list(ARMS),
                inputs={p.relative_to(ROOT).as_posix(): sha256_file(p) for p in sorted(files)},
                cases=[dict(index=c.index, pair=c.pair, opening=c.task.opening_sha256,
                            template=c.template.sha256) for c in cases])
