"""Semi-formal native games, paired within each server. No paid calls here."""
from __future__ import annotations

from collections import Counter
from dataclasses import replace

from socialrsi.adapters.benchmarks.ct.splits import load_ct_boards
from socialrsi.adapters.benchmarks.hanabi.partners import PARTNER_POOLS
from socialrsi.adapters.benchmarks.hanabi.splits import HanabiDeckSpec
from socialrsi.adapters.benchmarks.rhs.splits import RHSSeedSpec
from socialrsi.experiments import ct, rhs
from socialrsi.experiments.social_tom_prefix import ADAPTERS
from socialrsi.experiments.social_tom_suite import SOCIAL_TOM_BUDGET_POLICY, SocialTomEpisode

from . import design
from .common import MAX_CALLS, MAX_TOKENS, MAX_TOOLS, ROOT, csv_rows, digest, file_digest, read, require

MAIN = "HistoryReplay"  # H in the replay study. In the baseline registry H means Hypothetical Minds.
SHARED = ("Text", "Program", "Generic", "CodeAct", "CodeActMemory", "ToM-Guide", "HypotheticalMinds", MAIN)
OTHERS = {"ct": ct.ALL_OPPONENTS, "rhs": rhs.ALL_OPPONENTS,
          "hanabi": PARTNER_POOLS["screen"] + PARTNER_POOLS["holdout"]}
# Previously exposed boards only. Within each stratum take the first 12/9/3
# by sha256("qwen4-full-v1/" + board_id), independently of model outcomes.
BOARDS = (44, 13, 31, 22, 23, 14, 49, 37, 21, 0, 5, 1, 32, 35, 24, 9, 7, 46, 12, 15, 39, 19, 16, 30)
MODE = "qwen4_full_development"


def units(name):
    if name == "ct":
        boards = {b.board_index: b for b in load_ct_boards()}
        for i in BOARDS:
            yield boards[i], boards[i].board_id, i, {"board_index": i}
    else:
        for i in range(24):
            seed = (360_000_000 if name == "rhs" else 690_000_000) + int(digest([MODE, name, i])[:7], 16) % 90_000_000
            unit = f"custom_{seed}"
            if name == "rhs":
                yield RHSSeedSpec(unit, seed, "custom"), unit, seed, {"env_seed": seed}
            else:
                yield HanabiDeckSpec(unit, seed, "custom"), unit, seed, {"deck_seed": seed}


def panel(shard, model, effort):
    require(shard in ("A", "B"), "choose shard A or B")
    selected, templates = design.programs()
    policy = replace(SOCIAL_TOM_BUDGET_POLICY, max_model_calls_per_turn=MAX_CALLS,
                     max_tool_calls_per_turn=MAX_TOOLS, max_private_steps_per_turn=MAX_TOOLS,
                     max_tokens_per_call=MAX_TOKENS, max_total_tokens_per_turn=None)
    jobs = []
    for name, opponents in OTHERS.items():
        seats = rhs.ROLES if name == "rhs" else ct.SEATS
        arms = SHARED + design.SPECIAL[name]
        for i, (source, unit, seed, payload) in enumerate(units(name)):
            # Every machine sees every start once. Reverse the seat across keys
            # and rotate the counterpart. Each seat x counterpart cell is balanced.
            side = (i // len(opponents) + int(shard == "B")) % 2
            seat, partner = seats[side], opponents[(i + side) % len(opponents)]
            case = f"{name[0].upper()}{2*i + side + 1:03d}"
            for arm in arms:
                template = templates[name] if arm in ("Program", MAIN) else None
                t = SocialTomEpisode(
                    benchmark=name, protocol_version=ADAPTERS[name].protocol_version,
                    split=source.split, item_id=unit, cluster_key=unit, evaluated_seat=seat,
                    other_roles=partner, env_seed=seed, repeat=0, arm=arm, arm_alias=arm,
                    model=model, effort=effort, run_mode=MODE, opening_sha256=source.opening_sha256(),
                    item_payload=payload, initial_workspace=template, budget_policy=policy,
                )
                # As in skill.shadow, "screen" is the study's development gate.
                # Keep the actual source split and identity for each native opening.
                spec = dict(condition=case, part="semi_formal", split="screen", native_split=t.split,
                            benchmark=name, protocol=t.protocol_version, base_unit=unit, seat=seat,
                            partner=partner, environment_seed=str(seed), repeat="0", arm=arm,
                            online=str(int(arm != "Program")), opening=t.opening_sha256, pair_key=t.pair_key,
                            program_sha256=template.sha256 if template else "",
                            program_file=selected[name]["file_sha256"] if template else None)
                jobs.append(design.Job(f"{case}/{arm}", arm, case, spec, t))
    counts = Counter(j.data.benchmark for j in jobs)
    require(counts == {"ct": 216, "rhs": 216, "hanabi": 240}
            and len({j.data.record_key for j in jobs}) == len(jobs)
            and len({j.data.item_id for j in jobs}) == 72, "unexpected full panel")
    # Approximate requests per episode from the earlier development runs.
    turns = {"ct": 2, "rhs": 50, "hanabi": 36}
    weight = {"HypotheticalMinds": 2.6, "ToM-Guide": 2, "Generic": 2, "KR": 2,
              "CAC": 2.4, "CodeActMemory": 1.25, "CodeAct": 1.1, MAIN: 0.5, "Program": 0}
    # Exercise every method once early, then drain the longest queues first.
    return sorted(jobs, key=lambda j: (j.scenario[1:] not in ("001", "002"),
                                       -turns[j.data.benchmark] * weight.get(j.arm, 1), j.scenario))


def history_hash():
    home = ROOT / "src/socialrsi/experiments"
    sources = [home / "socialexec_study/qwen4_full.py", home / "socialexec_skill/protocol.py",
               home / "socialexec_skill/SKILL.md"]
    for directory in ("socialexec_loop", "socialexec_skill/checked", "socialexec_skill/history"):
        sources.extend((home / directory).rglob("*.py"))
        sources.extend((home / directory).rglob("SKILL.md"))
    return digest({p.relative_to(home).as_posix(): file_digest(p) for p in sources})


def history(job, session):
    """Use the existing H guest and messages verbatim, with this batch's transport."""
    from socialrsi.experiments.socialexec_skill.history import runtime
    from .external import NativePrompt

    def request(scenario, turn, trial, messages, eligible):
        prompt = NativePrompt(messages[0]["content"], messages[1:], MAIN, None)
        reply = session(f"turn/{turn}/{trial+1}", prompt, lambda r: bool(r["text"].strip()), turn=turn)
        return reply["text"] if reply else ""

    def boundary(turn, row):
        session.checkpoint()
        session.cache(f"boundary/{turn}", digest(row), lambda: row["move"])

    try:
        return runtime.episode(job, request, show=True, event=boundary)
    except runtime.NoDecision as exc:
        return dict(score=None, failure="invalid_decision", turn=exc.turn, attempts=exc.attempts)


def merge(directories, model, effort):
    """Recompute across both seats without copying private requests or turn logs."""
    from .statistics import summarize

    jobs, results, protocols = {}, {}, []
    for shard, folder in zip("AB", directories, strict=True):
        spec = read(folder / "manifest.json")
        p = spec["protocol"]
        require(p["schema"] == "socialexec_qwen4_full_v1" and p["shard"] == shard
                and p["model"] == model and p["effort"] == effort and p["mode"] == "live",
                f"wrong run for shard {shard}")
        expected = {j.record_key: j.spec for j in panel(shard, model, effort)}
        require(spec["jobs"] == expected, f"panel mismatch for shard {shard}")
        protocols.append(p)
        jobs.update(expected)
        for row in csv_rows(folder / "games.csv"):
            key = f"{row['condition']}/{row['arm']}"
            require(key in expected and key not in results and row["failure"] != "unfinished"
                    and all(row[k] == expected[key][k] for k in ("benchmark", "base_unit", "seat", "partner"))
                    and bool(row["score"]) != bool(row["failure"]), f"invalid or duplicate row {key}")
            results[key] = dict(score=float(row["score"]) if row["score"] else None, failure=row["failure"])
    require(protocols[0]["code_sha256"] == protocols[1]["code_sha256"], "different experiment code")
    require(results.keys() == jobs.keys(), "incomplete merged panel")
    return dict(development_only=True, protocols=protocols, jobs=len(jobs),
                tables=summarize(list(jobs.values()), results, details=False))
