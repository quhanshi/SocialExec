"""Construct anonymous first-action pairs from sealed pre-action packets only."""
from pathlib import Path

from ..ct_downside.inputs import TAGS, dump, sha, native, read, require, save, load
from ..ct_downside.study import TASK, author, budget, gateway

HERE = Path(__file__).parent
ROOT = Path("runs/socialexec_ct_blind_pair_20261228")
SOURCES = ("fresh", *TAGS)
NAMES = ("program", "draft")
ORDERS = ("first", "swap")
INSTRUCTION = """Estimate the forecast event for each candidate in the same current situation. The two actions are alternatives, not consecutive actions. Apply the same assumptions about the other participant and the same probability scale to both. Use only information available before the action. No action has been submitted.
Return only JSON with exactly two fields "A" and "B". For each candidate with forecast_required=true give a numeric probability in [0,1] conditional on taking that action. These probabilities need not sum to one. Use null if forecast_required=false. Do not choose an action."""


def candidate(x):
    move = x["move"]
    require(set(move) == ({"action", "offer"} if move["action"] == "propose" else {"action"}),
            "unexpected action metadata")
    return dict(move=move, forecast_required=x["failure_net"] is not None)


def anonymous(req):
    view, history = req["view"], req["history"]
    require(set(view) == set(native.prompt.STATE["ct"].split()) | {"seat","round","people"},
            "unexpected context")
    require(all(set(r) == set(native.prompt.FIELDS["ct"].split()) for r in history), "unexpected history")
    actions = [candidate(req[n]) for n in NAMES]
    require(actions[0]["move"] != actions[1]["move"] and any(a["forecast_required"] for a in actions),
            "no uncertain alternative")
    require(all(native.decision.legal("ct", view, a["move"]) for a in actions), "illegal candidate")
    data = dict(view=view, history=history, candidates=actions)
    native.prompt.public_only(data)
    return data


def collect():
    pool, index = {}, {}
    for tag in SOURCES:
        for key, entry in read(tag).items():
            if entry["status"] == "same":
                continue
            require(entry["status"] in ("pass","review"), "unexpected prior status")
            data = anonymous(entry["request"])
            uid = sha(dump([key, data]))[:16]
            # Repetitions of the same situation and choices use one blind estimate per order.
            if uid in pool:
                require(pool[uid]["key"] == key and pool[uid]["data"] == data, "pair collision")
            else:
                pool[uid] = dict(key=key, data=data, group="fresh" if tag=="fresh" else "extra", uid=uid)
            index[tag, key] = uid
    require(len(index)==90 and len(pool)==46, "unexpected source coverage")
    ordered = []
    for group in ("fresh", "extra"):
        for n in (2, 1):
            block = [v for v in pool.values() if v["group"]==group
                     and sum(x["forecast_required"] for x in v["data"]["candidates"])==n]
            for v in sorted(block, key=lambda x: sha("ct-blind-pair-v1/" + x["uid"])):
                v["flip"] = bool(len(ordered)%2)
                ordered.append(v)
    require(sum(p["group"]=="fresh" for p in ordered)==19 and
            len({p["key"] for p in ordered})==32, "unexpected pair coverage")
    return ordered, index


def flipped(pair, order):
    require(order in ORDERS, "unknown order")
    return pair["flip"] != (order=="swap")


def messages(pair, order, retry=False):
    data = pair["data"]
    require(set(data)=={"view","history","candidates"} and len(data["candidates"])==2, "invalid pair")
    x, y = data["candidates"]
    require(all(set(v)=={"move","forecast_required"} for v in (x,y)), "unexpected candidate field")
    if flipped(pair, order):
        x, y = y, x
    body = dict(view=data["view"], history=data["history"], A=x, B=y)
    system = INSTRUCTION + "\n" + TASK
    if retry:
        system += '\nUse exactly {"A": number or null, "B": number or null}. Use null only if not requested.'
    msg = author.messages(system,body)
    gateway.wire(msg, budget.TRIAL, byte_limit=budget.INPUT_BYTES)
    return msg


def manifest(pairs):
    return [dict(uid=p["uid"], group=p["group"], key=p["key"], flip=p["flip"],
                 prompts={o:sha(dump(messages(p,o))) for o in ORDERS}) for p in pairs]


def frozen():
    pairs, index = collect()
    require(manifest(pairs)==load(ROOT/"manifest.json"), "changed pair or prompt")
    return pairs, index


if __name__=="__main__":
    pairs,index = collect()
    rows = manifest(pairs)
    require(len({v for r in rows for v in r["prompts"].values()})==2*len(rows), "duplicate prompt")
    save(ROOT/"manifest.json",rows)
    print("unique pairs", len(pairs), "occurrences", len(index), "manifest", sha(dump(rows)))
