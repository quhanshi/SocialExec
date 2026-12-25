"""Bind a batch to development inputs, code, native episodes and execution limits."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, replace
from pathlib import Path
from types import SimpleNamespace

from socialrsi.workspace.hanabi_faces import SCHEMA as FACE_SCHEMA

from . import engine, hanabi, rhs
from .common import (
    CONCURRENCY,
    EFFORT,
    MAX_CALLS,
    MAX_TOKENS,
    MAX_TOOLS,
    MODEL,
    ROOT,
    STUDY,
    csv_rows,
    digest,
    file_digest,
    read,
    require,
)

PILOT = ("Text", "Program", "SelfReview", "BothChecks")
SCREEN = PILOT + ("CodeActMemory", "Generic", "ReadOnly")
PROGRAM_ARMS = {"Program", "SelfReview", "BothChecks", "ReadOnly"}
CHECKED = {"BothChecks", "Generic", "ReadOnly"}
SELECTED = ROOT / "reports/SocialExec_20261220/p80/selected.json"
IMAGES = {"guest": "socialexec-ci:py312", "environment": "socialexec-hle:54e7959"}
SUITES = ("rhs", "hanabi", "pilot", "screen", "external")
ALIASES = {
    "ToM-Guide": "T",
    "HypotheticalMinds": "H",
    "CodeAct": "CodeAct",
    "KR": "KR",
    "Structured": "Structured",
    "Sherlock": "Sherlock",
    "CAC": "CAC",
    "CodeActMemory": "CodeActMemory",
}
SPECIAL = {"ct": ("KR",), "rhs": ("Structured",), "hanabi": ("Sherlock", "CAC")}
PACKAGE = Path(__file__).parent


@dataclass(frozen=True)
class Job:
    record_key: str
    arm: str
    scenario: str
    spec: dict
    data: object  # Isolated scorer or native episode. Never used as a model prompt.


def programs(path=SELECTED):
    from socialrsi.workspace.initial import InitialWorkspace

    selected = read(path)
    require(set(selected) == {"rhs", "ct", "hanabi"}, "wrong program list")
    result = {}
    for game, row in selected.items():
        source = ROOT / row["path"]
        require(
            row["benchmark"] == game and file_digest(source) == row["file_sha256"],
            f"file_sha256 mismatch for {game}",
        )
        template = InitialWorkspace.read(source, game)
        require(row["sha256"] == template.sha256, f"workspace sha256 mismatch for {game}")
        result[game] = template
    return selected, result


def native_tasks(rows):
    # The planners select solely from the upstream screen splits. No holdout generation.
    from socialrsi.experiments.social_tom_prefix import BENCHMARKS

    tasks = {}
    for name in sorted({r["benchmark"] for r in rows}):
        others = sorted({r["partner"] for r in rows if r["benchmark"] == name})
        args = SimpleNamespace(
            split="screen",
            arms=["A"],
            model=MODEL,
            effort=EFFORT,
            repeats=[0],
            opponents=others,
            partners=others,
        )
        for t in BENCHMARKS[name].plan(args):
            tasks[name, t.item_id, t.evaluated_seat, t.other_roles] = t
    return tasks


def _development_rows(folder, selected):
    """Rebuild the two default schedules in memory on a clean checkout.

    Preserve explicit inputs and fail on a partial cache. The original P60 opening
    table is tracked and contains no model replies or hidden game state.
    """
    paths = [folder / name for name in ("pilot.csv", "screen.csv")]
    if folder != STUDY or any(p.exists() for p in paths):
        return tuple(csv_rows(p) for p in paths)
    rows = csv_rows(SELECTED.parents[1] / "p60" / "pairs.csv")
    require(len(rows) == 48 and all(r["split"] == "screen" for r in rows), "unexpected P60 panel")
    rows += [{**r, "seat": {"P1": "P0", "P0": "P1"}[r["seat"]]}
             for r in rows if r["benchmark"] == "hanabi"]
    pilot, screen = [], []
    for index, r in enumerate(rows, 1):
        game = r["benchmark"]
        for arm in SCREEN:
            entry = dict(condition=f"D{index:02d}", part="pilot" if index <= 12 else "extension",
                         benchmark=game, protocol=r["protocol_version"], split=r["split"],
                         base_unit=r["item_id"], seat=r["seat"], partner=r["partner"],
                         environment_seed=r["env_seed"], repeat="0",
                         program_sha256=selected[game]["sha256"] if arm in PROGRAM_ARMS else "",
                         arm=arm, online=str(int(arm != "Program")))
            screen.append(entry)
            if index <= 12 and arm in PILOT:
                pilot.append(entry)
    return pilot, screen


def games(suite, folder=STUDY):
    selected, templates = programs()
    pilot, screen = _development_rows(folder, selected)
    require(
        len(pilot) == 48 and len(screen) == 420 and all(r in screen for r in pilot),
        "pilot/screen membership changed",
    )
    rows = pilot if suite == "pilot" else screen
    arms = PILOT if suite == "pilot" else SCREEN
    tasks = native_tasks(rows)
    combinations = defaultdict(set)
    pair_by_condition = {}
    result = []
    for row in rows:
        name, arm, key = row["benchmark"], row["arm"], row["condition"]
        t = tasks.get((name, row["base_unit"], row["seat"], row["partner"]))
        require(
            t is not None
            and t.split == row["split"] == "screen"
            and t.repeat == int(row["repeat"]) == 0
            and row["protocol"] == t.protocol_version
            and t.env_seed == int(row["environment_seed"])
            and t.cluster_key == row["base_unit"],
            f"unrecognized screen condition {key}",
        )
        require(
            pair_by_condition.setdefault(key, t.pair_key) == t.pair_key
            and arm in arms
            and arm not in combinations[key]
            and row["online"] == str(int(arm != "Program")),
            f"bad arm or pairing {key}/{arm}",
        )
        combinations[key].add(arm)
        template = templates[name] if arm in PROGRAM_ARMS else None
        require(row["program_sha256"] == (template.sha256 if template else ""), "program version changed")
        policy = replace(
            t.budget_policy,
            max_model_calls_per_turn=MAX_CALLS,
            max_tool_calls_per_turn=MAX_TOOLS,
            max_private_steps_per_turn=MAX_TOOLS,
            max_tokens_per_call=MAX_TOKENS,
            max_total_tokens_per_turn=None,
        )
        episode = replace(
            t,
            arm=arm,
            arm_alias=arm,
            initial_workspace=template,
            budget_policy=policy,
            run_mode="study_development",
        )
        spec = {
            **row,
            "opening": t.opening_sha256,
            "pair_key": t.pair_key,
            "program_file": selected[name]["file_sha256"] if template else None,
        }
        result.append(Job(f"{key}/{arm}", arm, key, spec, episode))
    require(
        all(v == set(arms) for v in combinations.values())
        and len(set(pair_by_condition.values())) == len(combinations),
        "unpaired or duplicate conditions",
    )
    expected = {"ct": 4, "rhs": 4, "hanabi": 4} if suite == "pilot" else {"ct": 24, "rhs": 12, "hanabi": 24}
    require(Counter(j.spec["benchmark"] for j in result if j.arm == "Text") == expected, "task counts")
    return result


def external_jobs(only, folder):
    # Use the native opening of the Text arm, replacing only the agent.
    source = games("screen" if only else "pilot", folder)
    for job in source:
        if job.arm != "Text" or (only and job.scenario not in only):
            continue
        for arm in ("ToM-Guide", "HypotheticalMinds", "CodeAct", *SPECIAL[job.data.benchmark]):
            episode = replace(job.data, arm=arm, arm_alias=arm)
            yield Job(f"{job.scenario}/{arm}", arm, job.scenario, {**job.spec, "arm": arm}, episode)


def jobs(suite, only=(), folder=STUDY, **engine_options):
    require(suite in SUITES, "unknown suite")
    if suite == "rhs":
        selected = [
            Job(
                f"{a['pair']}/{arm}",
                arm,
                a["pair"],
                dict(
                    pair=a["pair"],
                    arm=arm,
                    noise=a["noise"],
                    input_sha256=digest((a, b)),
                    requests=rhs.request_count(a),
                ),
                (a, b),
            )
            for a, b in rhs.pairs(folder)
            for arm in rhs.ARMS
        ]
    elif suite == "hanabi":
        selected = [
            Job(c["case"], "shared", c["case"], dict(case=c["case"], input_sha256=digest(c), requests=9), c)
            for c in engine.cases(folder, **engine_options)
        ]
    elif suite == "external":
        selected = list(external_jobs(only, folder))
    else:
        selected = games(suite, folder)
    if only:
        require(
            len(only) == len(set(only)) and set(only) <= {j.scenario for j in selected},
            "duplicate or unknown development condition",
        )
        selected = [j for j in selected if j.scenario in only]
    require(len(selected) == len({j.record_key for j in selected}) > 0, "no unique jobs")
    return selected


def environment(jobs):
    """Pin concrete runtimes. Called for execution only, never for preview."""
    from socialrsi.workspace import linux_sandbox
    from socialrsi.experiments.social_tom_suite import _docker_image_id
    from socialrsi.adapters.benchmarks.rhs.tomsup_bridge import tomsup_env_ready

    names = {j.spec.get("benchmark") for j in jobs}
    if linux_sandbox.enabled():
        from socialrsi.adapters.benchmarks.hanabi import linux_hle
        from socialrsi.adapters.benchmarks.rhs.tomsup_bridge import linux_identity
        needs_shell = any(j.arm not in ALIASES and j.arm != "Text" for j in jobs)
        if needs_shell:
            linux_sandbox.check_shell()
        if any(j.arm in ("CodeAct", "CodeActMemory") for j in jobs):
            linux_sandbox.check_python(checked=False)
        ids = {"backend": "linux", "guest": linux_sandbox.identity(shell=needs_shell)}
        if "hanabi" in names:
            ids["environment"] = linux_hle.identity()
        if "rhs" in names:
            ok, version = tomsup_env_ready()
            require(ok, version)
            ids["tomsup"] = linux_identity()
        return ids
    ids = {}
    for key, tag in IMAGES.items():
        if key == "environment" and "hanabi" not in names:
            continue
        ids[key] = _docker_image_id(tag)
        require(ids[key], f"Docker not reachable or {tag} missing")
    if "rhs" in names:
        ok, version = tomsup_env_ready()
        require(ok, version)
        ids["tomsup"] = version
    return ids


def code_hash(suite):
    src = ROOT / "src/socialrsi"
    # Reporting/UI or work on another task must not invalidate an otherwise
    # identical paid run. Include every shared input, prompt, scorer and tool.
    modules = {"common", "calls", "design", "gateway", "journal", "runner"}
    if suite == "rhs":
        modules.add("rhs")
    elif suite == "hanabi":
        modules.update(("hanabi", "engine"))
    else:
        modules.update(("games", "guest", "decision", "statistics", "external"))
    code = {name: file_digest(PACKAGE / (name + ".py")) for name in modules}
    extra = [src / "runtime" / f"{p}.py" for p in ("accounting", "transport", "storage", "billing")]
    extra.extend([src / "env.py", src / "adapters/models/config.py",
                  src / "runtime/reasoning.py", src / "runtime/streaming.py"])
    if suite != "rhs":
        extra.append(src / "workspace" / "hanabi_faces.py")
    if suite == "hanabi":
        code["HLE"] = engine.engine_id()
    elif suite in ("pilot", "screen", "external"):
        for path in (
            "workspace",
            "adapters/benchmarks/ct",
            "adapters/benchmarks/hanabi",
            "adapters/benchmarks/rhs",
            "agents/social_tom",
        ):
            extra.extend((src / path).rglob("*.py"))
        extra.extend(
            src / "experiments" / f"{name}.py"
            for name in ("ct", "rhs", "hanabi", "social_tom_suite", "social_tom_prefix")
        )
        extra.extend(ROOT / f"resources/benchmarks/{name}/splits_v1.json" for name in ("ct", "rhs", "hanabi"))
        extra.append(SELECTED)
        ct = ROOT / "external/Theory-of-Mind-in-LLMs"
        for subdir in ("game", "agents"):
            extra.extend((ct / subdir).rglob("*.py"))
    code.update({p.relative_to(ROOT).as_posix(): file_digest(p) for p in extra})
    return digest(code)


def protocol(suite, mode, images, cap, reserve, *, cap_cny=None):
    from socialrsi.env import DEEPSEEK_BASE
    from .gateway import PEAK_PRICES
    from .journal import CAP_CNY, RESERVE_CNY

    return dict(
        schema="socialexec_development_direct_v3",
        hanabi_ranks=FACE_SCHEMA if suite != "rhs" else None,
        base_url=DEEPSEEK_BASE,
        pricing="DeepSeek Flash peak ceilings per million (hit, miss, output), 2026-12-23",
        peak_prices={unit: list(values) for unit, values in PEAK_PRICES.items()},
        budget_cny=format(CAP_CNY if cap_cny is None else cap_cny, "f"),
        reserve_cny=str(RESERVE_CNY),
        task="games" if suite in ("pilot", "screen", "external") else suite,
        code_sha256=code_hash(suite),
        mode=mode,
        images=images,
        model=MODEL,
        effort=EFFORT,
        max_tokens=MAX_TOKENS,
        concurrency=CONCURRENCY,
        calls_per_turn=MAX_CALLS,
        tools_per_turn=MAX_TOOLS,
        reviews=1,
        budget_usd=str(cap),
        reserve_usd=str(reserve),
    )


def preview(suite, items):
    summary = dict(
        suite=suite,
        development_only=True,
        model=MODEL,
        workers=CONCURRENCY,
        mode="preview",
        units=len({j.scenario for j in items}),
        jobs=len(items),
        new_requests=0,
        code_sha256=code_hash(suite),
    )
    if suite in ("rhs", "hanabi"):
        summary["requests_before_retries"] = sum(j.spec["requests"] for j in items)
        summary["logical_points" if suite == "rhs" else "branches"] = len(items) * (
            24 if suite == "rhs" else 2
        )
    else:
        summary.update(
            online=sum(j.arm != "Program" for j in items),
            arms=dict(Counter(j.arm for j in items)),
            programs={
                name: {k: row[k] for k in ("path", "file_sha256", "sha256")}
                for name, row in read(SELECTED).items()
            },
        )
    return summary
