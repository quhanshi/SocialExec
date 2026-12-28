"""Read-only adapter for 96 custom and 58 CT conditions plus a separate RHS supplement.

Historical scores are for retrospective comparisons only. For the 96 custom
conditions the official Text run used a different
endpoint, a token ladder, and 1..5 Hanabi ranks in its model-facing messages.
"""
from collections import Counter, defaultdict
from contextlib import contextmanager
import csv
import json
from pathlib import Path

from socialrsi.adapters.benchmarks.ct.adapter import PROTOCOL_VERSION as CT_PROTOCOL
from socialrsi.adapters.benchmarks.ct.splits import load_ct_boards
from socialrsi.adapters.benchmarks.hanabi.adapter import NativeHanabiAdapter
from socialrsi.adapters.benchmarks.hanabi.splits import HanabiDeckSpec
from socialrsi.adapters.benchmarks.rhs.adapter import RepeatedHideSeekAdapter
from socialrsi.adapters.benchmarks.rhs.splits import RHSSeedSpec, load_rhs_seeds
from socialrsi.experiments.socialexec_loop.plan import require


ARCHIVE = Path(__file__).resolve().parents[2] / "SocialExec_20261225"
SOURCE = "expand_1225/private/G"
ADAPTERS = {"hanabi": NativeHanabiAdapter, "rhs": RepeatedHideSeekAdapter}
SPECS = {"hanabi": HanabiDeckSpec, "rhs": RHSSeedSpec}


def _rows(name):
    with (ARCHIVE / name).open(encoding="utf-8-sig", newline="") as stream:
        yield from csv.DictReader(stream)


def panel():
    """All scheduled cases, irrespective of score, with full opening identities."""
    result = {}
    seats = defaultdict(set)
    for row in _rows("experiment_census/games.csv"):
        if row["run"] != SOURCE or row["arm"] != "H":
            continue
        key = row["record_id"].removeprefix("H")
        game, proto, item, seat, partner, s, r = row["pair"].split("::")
        seed = int(s.removeprefix("s"))
        require(item == f"custom_{seed}" and s == f"s{seed}" and r == "r0"
                and proto == ADAPTERS[game].protocol_version, "custom protocol mismatch")
        require(key not in result and row["game"] == game and row["item"] == item
                and row["seat"] == seat and row["other"] == partner and row["seed"] == s,
                "duplicate or changed custom condition")
        opening = SPECS[game](item, seed, "custom").opening_sha256()
        result[key] = dict(benchmark=game, protocol_version=proto, item_id=item, split="custom",
                           env_seed=seed, evaluated_seat=seat, other_roles=partner, repeat=0,
                           pair_key=row["pair"], opening_sha256=opening)
        seats[game, seed].add(seat)
    for prefix, game, expected in (("F", "hanabi", {"P0", "P1"}), ("R", "rhs", {"seeker", "hider"})):
        ids = {k for k, v in result.items() if v["benchmark"] == game}
        require(ids == {f"{prefix}{i:03}" for i in range(1, 49)}, "missing custom condition")
        units = [v for (g, _), v in seats.items() if g == game]
        require(len(units) == 24 and all(v == expected for v in units), "incomplete paired seats")
    return dict(sorted(result.items()))


def scenario(row):
    """Custom IDs are for pairing only. Supplying item_id requests a published split."""
    require(row["split"] == "custom" and row["item_id"] == f"custom_{row['env_seed']}", "custom row")
    seed_field = {"hanabi": "deck_seed", "rhs": "env_seed"}[row["benchmark"]]
    return {seed_field: row["env_seed"], "evaluated_seat": row["evaluated_seat"],
            "other_roles": row["other_roles"]}


@contextmanager
def opening(row):
    game = ADAPTERS[row["benchmark"]]()
    seat = row["evaluated_seat"]
    state = game.initialize(scenario(row), seed=row["env_seed"])
    try:
        spec, other = ((state.deck_spec, state.partner_name) if game.name == "hanabi"
                       else (state.seed_spec, state.opponent_name))
        require(spec.split == "custom" and spec.opening_sha256() == row["opening_sha256"]
                and game.protocol_version == row["protocol_version"] and state.seed == row["env_seed"]
                and game.evaluated_seat(state) == seat and other == row["other_roles"], "wrong episode")
        if not game.is_terminal(state) and game.current_actor(state) != seat:
            game.advance_non_evaluated(state, None)
        yield game, state
    finally:
        game.close_state(state)


def reference():
    """Cross-check the two exports by case, opening digest, game, partner and seat."""
    cases = panel()
    controls = {r["case"]: r for r in _rows("expanded_development/native_pairs.csv")}
    refs = {}
    for row in _rows("official_text_96/pairs.csv"):
        key = row["case"]
        case, control = cases[key], controls[key]
        require(key not in refs and row["trajectory_verified"] == "True"
                and case["opening_sha256"][:14] == row["unit"] == control["unit"]
                and case["benchmark"] == row["game"] == control["game"]
                and case["evaluated_seat"] == row["seat"] == control["seat"]
                and case["other_roles"] == row["other"]
                and all(float(row[k]) == float(control[k]) for k in ("H", "V", "P")),
                "historical custom pair mismatch")
        refs[key] = {k: float(row[k]) for k in ("Text", "H", "V", "P")}
    require(cases.keys() == refs.keys() == controls.keys(), "reference coverage")
    return refs


# P62 used the same four boards as P63 added_ct. P67 A and P79 A are
# already represented in the historical 36. Selection does not inspect scores.
CT_RUNS = {
    "socialexec_p63/text/added_ct": "P63",
    "socialexec_p67/text/finished": "P67",
    "socialexec_p79/ct/text/B/finished": "P79-B",
    "socialexec_p79/ct/text/C/finished": "P79-C",
}


def _ct_rows():
    for row in _rows("experiment_census/games.csv"):
        if row["run"] in CT_RUNS and row["game"] == "ct" and row["trial"] == "main":
            require(row["arm"] in ("text_base", "text") and row["protocol"] == CT_PROTOCOL
                    and row["repeat"] == "r0", "historical CT protocol drift")
            yield row


def ct_panel():
    """The 29 extra boards, both seats per board. Pass these to native.opening."""
    from socialrsi.experiments.socialexec_main import native

    boards = {b.board_id: b for b in load_ct_boards()}
    primary = Path(__file__).resolve().parents[1] / "paired_native" / "panel.csv"
    occupied = {r["item_id"] for r in native.rows(primary) if r["benchmark"] == "ct"}
    sources = sorted(_ct_rows(), key=lambda r: (r["item"], r["seat"]))
    result = {}
    for r in sources:
        if r["item"] in occupied:
            continue
        b = boards[r["item"]]
        case = dict(benchmark="ct", protocol_version=CT_PROTOCOL, item_id=b.board_id,
                    evaluated_seat=r["seat"], other_roles=r["other"], split=b.split,
                    env_seed=b.board_index, repeat=0, opening_sha256=b.opening_sha256(),
                    pair_key=r["pair"], text_source=CT_RUNS[r["run"]])
        require(native.pair(case) == r["pair"], "CT pair mismatch")
        result[f"C{len(result)+1:03}"] = case
    require(Counter(r["text_source"] for r in result.values()) ==
            {"P63": 8, "P67": 30, "P79-B": 10, "P79-C": 10}, "CT historical coverage")
    rows = list(result.values())
    require(len({r["opening_sha256"] for r in rows}) == 29, "duplicate CT board")
    for a, b in zip(rows[::2], rows[1::2], strict=True):
        require(a["item_id"] == b["item_id"] and a["evaluated_seat"] == "P0"
                and b["evaluated_seat"] == "P1", "CT missing paired seat")
    return result


def ct_reference():
    """P63, P67 and P79 Text used deepseek-v4.1-flash-1214, low, 32768 tokens per call."""
    cases = ct_panel()
    source = {r["pair"]: r for r in _ct_rows()}
    require(all(source[r["pair_key"]]["valid"] == "1" for r in cases.values()), "missing CT score")
    return {key: {"Text": float(source[r["pair_key"]]["score"])} for key, r in cases.items()}


def rhs_panel():
    """Supplement only. Both opponents occur 9 times, across 9 seeds but 8 base IDs.

    All three batches used the P67 Text protocol on GalaxyWave, 1214 Flash,
    low, 32768 tokens per call. Keep separate from the 48 ToM2-only cases.
    P80 B2 is repeat 1 of P79 B, with the same opening digest and a new seed.
    """
    from socialrsi.experiments.socialexec_main import native

    folder = ARCHIVE.parent / "SocialExec_20261220"
    p67 = json.loads((folder / "p67/design.json").read_bytes())
    p79 = json.loads((folder / "p79/design.json").read_bytes())["schedule"]["rhs"]
    p80 = json.loads((folder / "p80/schedule.json").read_bytes())
    require(p67["max_tokens"] == p80["max_tokens"] == 32768, "RHS historical limit")
    primary = Path(__file__).resolve().parents[1] / "paired_native" / "panel.csv"
    occupied = {r["item_id"] for r in native.rows(primary) if r["benchmark"] == "rhs"}
    seeds = {s.seed_id: s for s in load_rhs_seeds()}
    groups = {"P67": [r["task"] for r in p67["local_rows"] if r.get("wave")
                      and r["task"]["benchmark"] == "rhs" and r["task"]["item_id"] not in occupied],
              **{"P79-"+s: p79[s] for s in ("B", "C")},
              **{"P80-"+s: p80["schedule"][s] for s in ("B", "B2", "C")}}
    result = {}
    for source, tasks in groups.items():
        for task in sorted(tasks, key=lambda r: (r["item_id"], r["evaluated_seat"])):
            spec = seeds[task["item_id"]]
            require(task["item_id"] not in occupied and task["split"] == spec.split == "holdout"
                    and task["protocol_version"] == RepeatedHideSeekAdapter.protocol_version
                    and task["opening_sha256"] == spec.opening_sha256()
                    and task["env_seed"] == spec.env_seed + 1000 * task["repeat"]
                    and task["repeat"] == int(source == "P80-B2")
                    and task["arm"] == "text_base" and task["model"] == "deepseek-v4.1-flash-1214"
                    and task["reasoning_effort"] == "low" and native.pair(task) == task["pair_key"],
                    "RHS historical manifest drift")
            case = {k: task[k] for k in ("benchmark", "protocol_version", "item_id", "evaluated_seat",
                    "other_roles", "split", "env_seed", "repeat", "opening_sha256", "pair_key")}
            result[f"S{len(result)+1:03}"] = dict(case, text_source=source)
    rows = list(result.values())
    require(len({r["pair_key"] for r in rows}) == len(rows) == 18
            and len({r["item_id"] for r in rows}) == 8
            and len({r["env_seed"] for r in rows}) == 9, "RHS condition count")
    for a, b in zip(rows[::2], rows[1::2], strict=True):
        require(a["env_seed"] == b["env_seed"] and a["evaluated_seat"] == "hider"
                and b["evaluated_seat"] == "seeker" and {a["other_roles"], b["other_roles"]}
                == {"ToM2", "WSLS"}, "RHS paired seats")
    return result


def rhs_reference():
    cases = rhs_panel()
    recordings = {}
    for r in _rows("experiment_census/games.csv"):
        if r["game"] == "rhs" and r["run"].startswith(("socialexec_p67/text/",
                "socialexec_p79/rhs/text/", "socialexec_p80/text/")):
            require(r["valid"] == "1" and r["arm"] == "text" and r["pair"] not in recordings,
                    "RHS Text missing or duplicated")
            recordings[r["pair"]] = float(r["score"])
    return {key: {"Text": recordings[r["pair_key"]]} for key, r in cases.items()}


@contextmanager
def rhs_opening(row):
    """Keep the original seed digest for the P80 repeat while replaying its actual RNG seed."""
    game = RepeatedHideSeekAdapter()
    state = game.initialize(row, seed=row["env_seed"])
    try:
        spec = state.seed_spec
        require(row["benchmark"] == game.name and game.protocol_version == row["protocol_version"]
                and spec.opening_sha256() == row["opening_sha256"] and spec.split == row["split"]
                and state.seed == row["env_seed"] == spec.env_seed + 1000 * row["repeat"]
                and state.opponent_name == row["other_roles"]
                and game.evaluated_seat(state) == row["evaluated_seat"], "wrong RHS seed or seat")
        yield game, state
    finally:
        game.close_state(state)
