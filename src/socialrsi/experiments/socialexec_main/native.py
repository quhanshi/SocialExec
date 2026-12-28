"""Native public adapters. No recommendation, policy feature or hidden label is returned."""
import csv
import json
from contextlib import contextmanager
from pathlib import Path

from socialrsi.adapters.benchmarks.hanabi.adapter import NativeHanabiAdapter
from socialrsi.adapters.benchmarks.hanabi.splits import HanabiDeckSpec
from socialrsi.experiments.social_tom_prefix import ADAPTERS
from socialrsi.experiments.socialexec_loop import plan, prompt
from socialrsi.experiments.socialexec_loop.plan import require, dump, sha
from socialrsi.experiments.socialexec_study import decision, games

HISTORY = Path("reports/SocialExec_20261227")
OUT = HISTORY/"main"
TASKS = ("hanabi", "ct", "rhs")
# An adapter fact about the measured event. A simultaneous actor cannot observe the draft.
AFTER_MOVE = {"hanabi": True, "ct": True, "rhs": False}
DOCS = ("rules.md", "schema.json", "example.json")
FILES = ("rules.py", "tests.py")


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def read(folder, names=FILES):
    return {k: (folder/k).read_text(encoding="utf8") for k in names}


def save(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    text = data if isinstance(data, str) else dump(data)
    if path.exists():
        require(path.read_text(encoding="utf8") == text, "changed frozen input " + str(path))
    else:
        tmp = path.with_suffix(path.suffix + ".partial")
        tmp.write_bytes(text.encode())
        tmp.replace(path)


def pair(r):
    return "::".join([r["benchmark"], r["protocol_version"], r["item_id"], r["evaluated_seat"],
                      r["other_roles"], "s"+str(r["env_seed"]), "r"+str(r["repeat"])])


def panel():
    items = {}
    for r in rows(HISTORY/"paired_native/panel.csv"):
        g = r["benchmark"]
        r.update(env_seed=int(r["env_seed"]), repeat=int(r["repeat"]), split=r["original_split"])
        require((r["model"], r["reasoning_effort"], r["max_tokens"]) == (plan.MODEL, "low", "32768"), "model")
        require(pair(r) == r["pair_key"], "historical pair mismatch")
        key = g + str(1 + sum(v["benchmark"] == g for v in items.values())).zfill(2)
        items[key] = r
    require(len(items) == len(set(r["pair_key"] for r in items.values())) == 36, "wrong panel")
    return items


def custom_hanabi(seed, seat, partner):
    spec = HanabiDeckSpec(f"custom_{seed}", seed, "custom")
    row = dict(benchmark="hanabi", item_id=spec.deck_id, env_seed=seed,
               protocol_version=NativeHanabiAdapter.protocol_version, evaluated_seat=seat,
               other_roles=partner, split="custom", repeat=0, opening_sha256=spec.opening_sha256())
    return dict(row, pair_key=pair(row))


def screen():
    paired = {(r["benchmark"], r["env_seed"]) for r in panel().values()}
    items = {}
    for j in plan.jobs():
        r = j.data.manifest_entry()
        if (r["benchmark"], r["env_seed"]) not in paired:
            items[j.scenario] = r
    # Same number of conditions for each task. Replace overlapping decks with fresh ones.
    for i in range(8):
        seed = 130_000_000 + int(sha("main/screen/v1/"+str(i))[:10], 16) % 10_000_000
        items[f"Dnew{i}"] = custom_hanabi(seed, "P"+str(i//4), ("iggi", "internal", "outer", "piers")[i%4])
    require(not paired.intersection((v["benchmark"], v["env_seed"]) for v in items.values()), "screen overlap")
    require(all(sum(r["benchmark"] == g for r in items.values()) == 12 for g in TASKS), "screen count")
    return items


def extended_rhs():
    from socialrsi.experiments.socialexec_skill.shadow.panel import panel as source
    return {job.scenario: dict(job.data.manifest_entry(), split="custom") for _, job in source()}


@contextmanager
def opening(row):
    game, seat = row["benchmark"], row["evaluated_seat"]
    env = NativeHanabiAdapter() if game == "hanabi" else ADAPTERS[game]()
    seed = row["env_seed"]
    ref = row
    if row["split"] == "custom":
        ref = dict(env_seed=seed, deck_seed=seed, evaluated_seat=seat, other_roles=row["other_roles"])
    state = env.initialize(ref, seed=seed)
    try:
        spec = getattr(state, {"hanabi": "deck_spec", "ct": "board_spec", "rhs": "seed_spec"}[game])
        original = getattr(spec, {"ct": "board_index", "rhs": "env_seed", "hanabi": "deck_seed"}[game])
        other = getattr(state, {"ct": "opponent_type", "rhs": "opponent_name", "hanabi": "partner_name"}[game])
        repeated = game == "rhs" and row["repeat"] == 1 and row["item_id"] == "rhs_s07"
        require(env.protocol_version == row["protocol_version"] and spec.split == row["split"]
                and spec.opening_sha256() == row["opening_sha256"] and state.seed == seed
                and ((row["repeat"] == 0 and original == seed) or (repeated and original + 1000 == seed))
                and other == row["other_roles"] and env.evaluated_seat(state) == seat
                and pair(row) == row["pair_key"], "native opening mismatch")
        if not env.is_terminal(state) and env.current_actor(state) != seat:
            env.advance_non_evaluated(state, None)
        yield env, state
    finally:
        if hasattr(env, "close_state"):
            env.close_state(state)


def inputs(game, obs):
    v = obs["state"]
    if game == "ct":
        space = {k: v[k] for k in ("total_chip_pool", "can_accept")}
        candidates = None
    else:
        space = v["legal_moves"] if game == "hanabi" else [{"action": i} for i in (0, 1)]
        candidates = space
    events = [["event", str(e.get("id", e.get("round"))), e, {}] for e in obs["history"]]
    return dict(view=v, history=events, step=v["round"], space=space, actions=candidates)


def check_submission(game, seat, move, feedback):
    """Score a conditional prediction only after confirming the realized action from the public log."""
    require(bool(feedback), "missing feedback for submitted action")
    event = feedback[0]
    if game == "rhs":
        actual = {"action":event["my_choice"]}
    else:
        require(event["player"] == seat, "wrong actor in public log")
        if game == "hanabi":
            actual = event["move"]
        elif game == "ct":
            # The public log labels the outcome. Offering exactly one's initial or incoming
            # holdings resolves immediately to a withdrawal or acceptance, respectively.
            if move["action"] == "propose":
                require(event["action"] in ("propose","withdraw","accept"), "invalid outcome")
                actual = {"action":"propose", "offer":event["offer_for_actor"]}
            else:
                actual = {"action":event["action"]}
        else:
            raise ValueError("unknown action interface")
    require(actual == move, "submitted and observed actions differ")


def update_references(game, seat, plan, feedback):
    """Translate only publicly observed changes in object positions. No recommendations."""
    if game != "hanabi":
        return
    for event in feedback:
        move = event["move"]
        if move["action_type"] not in ("DISCARD", "PLAY"):
            continue
        idx = move["card_index"]
        if event["player"] == seat:
            kept = []
            for action in plan["acceptable"]:
                slot = action.get("card_index")
                if type(slot) is int:
                    if slot == idx:
                        plan["lost"] = True
                        continue
                    action["card_index"] = slot - int(slot > idx)
                kept.append(action)
            plan["acceptable"] = kept
        target = plan.get("target")
        if isinstance(target, dict) and target.get("seat") == event["player"]:
            slot = target.get("card_index")
            if type(slot) is int:
                if slot == idx:
                    target["card_index"] = None
                    plan["lost"] = True
                else:
                    target["card_index"] = slot - int(slot > idx)


def materials():
    dev = screen()
    for game in TASKS:
        base = (HISTORY/"task_initial/repeat/r1/workspaces/files/brief_C" if game == "hanabi"
                else HISTORY/"paired_native/materials"/game)
        rule = (base/"rules.md").read_text(encoding="utf8").strip()
        schema = json.loads((base/"schema.json").read_bytes())
        r = next(v for v in dev.values() if v["benchmark"] == game)
        with opening(r) as (env, state):
            observation = prompt.observation(env, state, r["evaluated_seat"], 1)
        sample = inputs(game, observation)
        actions = sample["actions"]
        if actions is None:
            # These are interface examples only. No candidate or ordering is given to a live CT agent.
            actions = [{"action": "withdraw"}, {"action": "propose", "offer": list(sample["view"]["total_chip_pool"])}]
            schema["example_rows"] = "Illustration of the proposal interface only. Actual candidates all come from your propose."
        require(all(decision.legal(game, sample["view"], a) for a in actions), "sample action")
        sample["rows"] = [dict(action=a) for a in actions]
        schema.update(event=decision.EVENTS[game], native_action=decision.MOVE[game],
                      rows="Each row wraps ONE native action object. Return row['action'], never the row.",
                      history_format="c.history is a tuple of ('event', id string, public event dict, {}) tuples.",
                      **{"example.json": "Visible pre-action input with the exact row format. No answer is given."})
        prompt.public_only(sample)
        for name, value in zip(DOCS, (rule, dump(schema), dump(sample))):
            save(OUT/"materials"/game/name, value)
        print(game, "input", len(dump(sample).encode()), "bytes", flush=True)
    return dict(screen=len(dev), paired=len(panel()), extended=len(extended_rhs()))
