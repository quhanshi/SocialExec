"""Reconstruct observations and terminal scores in a separate HLE after play."""
from collections import Counter
from pathlib import Path
import csv
import json
import sys

from socialrsi.adapters.benchmarks.hanabi.adapter import _is_critical_discard
from reports.SocialExec_20261220.p66.hanabi import enables
from ..v4_generality import audit
from . import native
from .repeat import HERE, ROOT, dump, require, sha, study
from .verify import save

CACHE = Path(".cache/v4-generality-20261227")


def score(path, job, program, engine, *, reference=False):
    record = json.loads(path.read_bytes())
    key = job.spec
    row = dict(program=program, case=job.scenario, deck=key["base_unit"], partner=key["partner"],
               seat=key["seat"], opening=key["opening"], pair=key["pair_key"], score=record["score"],
               receipt_sha=sha(path.read_bytes()), failure="")
    if record["score"] is None:
        require(not reference, "missing reference")
        row["failure"] = record["failure"].strip().splitlines()[-1][:120]
        return row
    require(record["scenario"]==row["case"] and all(record[k]==row[k] for k in ("seat","opening","pair")),
            "condition mismatch")
    seq = record["turns"]
    require(0 <= row["score"] <= 25 and seq and (reference or len(seq)==len(record["fallback"])), "score or trace")
    # Scorer-only. The deal never reaches either the LLM or the running policy.
    cards = [dict(color=audit.COLORS[i//5], rank=i%5) for i in audit.deck(job.data.env_seed)]
    offset = 0 if row["seat"]=="P0" else 5
    hand = cards[offset:offset+5]
    n = Counter(turns=0, plays=0, misfires=0, hints=0, discards=0, playable=0, marked_playable=0,
                critical=0, obsolete=0, fallback=0, fallback_misfires=0,
                first_hint=0, enabling=0, responded=0, partner_played=0, partner_succeeded=0)
    last = None
    for i,(state,turn) in enumerate(audit.frames(record,engine)):
        move = turn["move"]
        event = turn["public_feedback"][0]
        require(turn["program"] and move==turn["base"]["move"]==event["move"] and
                event["player"]==row["seat"] and move in state["legal_moves"], "not the submitted action")
        if last:
            pos,card = last
            require(state["discard_pile"][pos]==card, "discard identity")
            last = None
        require(len(hand)==len(state["own_card_knowledge"]) and all(
            c["rank"] in k["plausible_ranks"] and c["color"] in k["plausible_colors"]
            for c,k in zip(hand,state["own_card_knowledge"])), "card constraints")
        n["turns"] += 1
        if not reference and record["fallback"][i]:
            n["fallback"] += 1
            n["fallback_misfires"] += int(event["misfire"])
        kind = move["action_type"]
        if kind not in ("PLAY","DISCARD"):
            n["hints"] += 1
            first = next(a for a in state["legal_moves"] if a["action_type"].startswith("REVEAL_"))
            n["first_hint"] += int(move==first)
            n["enabling"] += int(enables(state, move))
            if len(turn["public_feedback"])>1:
                n["responded"] += 1
                other = turn["public_feedback"][1]
                if other["move"]["action_type"]=="PLAY":
                    n["partner_played"] += 1
                    n["partner_succeeded"] += int(not other["misfire"])
            continue
        index = move["card_index"]
        card = hand.pop(index)
        if state["deck_size"]:
            hand.append(cards[50-state["deck_size"]])
        progress = state["fireworks"][card["color"]]
        ready = progress==card["rank"]
        if kind=="PLAY":
            n["plays"] += 1
            require(bool(event["misfire"])!=ready, "play outcome")
            n["misfires"] += int(not ready)
            if ready:
                continue
        else:
            n["discards"] += 1
            known = state["own_card_knowledge"][index]
            marked = known["rank"] is not None or known["color"] is not None
            n["playable"] += int(ready)
            n["marked_playable"] += int(ready and marked)
            n["obsolete"] += int(progress>card["rank"])
            n["critical"] += int(_is_critical_discard(card,state["fireworks"],state["discard_pile"]))
        last = len(state["discard_pile"]),card
    require(n["turns"]==len(seq)==n["plays"]+n["hints"]+n["discards"], "action count")
    if reference:
        del n["fallback"], n["fallback_misfires"]
    lost = int(record["auxiliary"]["life_exhausted"])
    require(not lost or row["score"]==0, "exhaustion score")
    return dict(row, **n, lost=lost, moves_sha=sha(dump([t["move"] for t in seq])))


def references(engine, cases):
    base = study.ROOT/"pure"
    manifest = json.loads((base/"manifest.json").read_bytes())
    require(manifest["winner"]=="review/A", "reference changed")
    with (study.HERE/"pure.csv").open(encoding="utf-8-sig") as f:
        archive = {(r["method"],r["id"]):r for r in csv.DictReader(f)}
    results = []
    for name in ("H","v4"):
        for k,job in cases.items():
            require(all(job.spec[t]==v for t,v in manifest["conditions"][k].items()), "reference opening")
            row = score(base/f"{k}_{name}.json", job, name, engine, reference=True)
            old = archive[name,k]
            require(row["moves_sha"]==old["moves_sha256"] and all(float(old[col])==row[col] for col in
                    ("score","turns","plays","hints","discards","playable","marked_playable","critical","obsolete","lost",
                     "enabling","responded","partner_played","partner_succeeded")),
                    "historical trajectory or auxiliary metric mismatch")
            results.append(row)
        subset = [r for r in results if r["program"]==name]
        counts = tuple(sum(r[f] for r in subset) for f in ("score","playable","discards","marked_playable"))
        print(name,len(subset),counts,flush=True)
    return results


def verify_round(rep, engine, cases):
    base = ROOT/f"native_r{rep}"
    drafts, bundles = native.load(rep)
    manifest = json.loads((base/"manifest.json").read_bytes())
    require(manifest["conditions"]=={k:v.spec["pair_key"] for k,v in cases.items()}, "panel")
    require(manifest["files"]=={name:({p:sha(b) for p,b in fs.items()} if fs else None)
            for name,fs in bundles.items()}, "submission changed")
    results = []
    for draft in drafts:
        name = draft["program"]
        group = [score(base/f"{k}_{name}.json", job, name, engine) for k,job in cases.items()]
        ok = [row for row in group if row["score"] is not None]
        require(bundles[name] or not ok, "executed rejection")
        print(name, draft["status"], len(ok), sum(r["score"] for r in ok), flush=True)
        results.extend(group)
    require(len(results)==576, "planned rows")
    return results


def old_table(engine, cases):
    """Only compare on the 12 conditions previously used for each length."""
    old = native.g.old
    with (old.HERE/"games.csv").open(encoding="utf-8-sig") as f:
        archived = {(r["batch"],r["program"],r["case"]):r for r in csv.DictReader(f)}
    rows = []
    for variant in ("pure","brief"):
        base = old.ROOT/variant
        manifest = json.loads((base/"manifest.json").read_bytes())
        require(len(manifest["conditions"])==12,"archived conditions")
        for letter in "ABC":
            name = "table"+letter
            src = (old.HERE/"drafts"/f"{variant}_{name}.py.txt").read_text(encoding="utf8")
            bundle = native.play.files(cases["V001"].data,src)
            require(manifest["files"][name]=={k:sha(v) for k,v in bundle.items()},"changed old draft")
            for k,pair in manifest["conditions"].items():
                require(pair==cases[k].spec["pair_key"],"old deck")
                row = score(base/f"{k}_{name}.json",cases[k],name,engine)
                original = archived[variant,name,k]
                require(all(float(original[c])==row[c] for c in ("score","turns","plays","discards",
                            "misfires","hints","fallback")),"old record")
                rows.append(dict(variant=variant,table=letter,**row))
    print("older matched subset",len(rows),sum(r["score"] for r in rows))
    return rows


if __name__ == "__main__":
    require(__debug__, "enable HLE assertions")
    cases = study.cases()
    HERE.mkdir(exist_ok=True,parents=True)
    with audit.HLE(CACHE) as engine:
        for tag in sys.argv[1:]:
            if tag=="reference":
                rows = references(engine,cases)
            elif tag=="old":
                rows = old_table(engine,cases)
            else:
                require(tag in {"r1","r2","r3"}, "unknown round")
                rows = verify_round(int(tag[1:]),engine,cases)
            save("games_"+tag,rows,out=HERE)
