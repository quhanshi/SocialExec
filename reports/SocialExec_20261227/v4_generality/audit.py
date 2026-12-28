"""Offline audit of two frozen V4 variants, without model execution.

Run from the project root with the original local evaluation records available.
Scorer and policy are separate. No generated code is executed on the host.
"""

import csv
import hashlib
import json
import math
import sqlite3
import subprocess
import zlib
from bisect import bisect_left
from collections import Counter, defaultdict
from functools import lru_cache
from itertools import accumulate, product
from pathlib import Path
from statistics import fmean

import numpy as np

from socialrsi.adapters.benchmarks.hanabi.partners import build_hanabi_partner
from socialrsi.experiments.hanabi_gap import hle
from socialrsi.experiments.hanabi_gap.hle import COLORS
from socialrsi.experiments.socialexec_loop.plan import dump, sha
from socialrsi.experiments.socialexec_study import engine as compiler


class HLE(hle.HLE):
    def __init__(self, cache):
        # Extend the scorer's input limit for long native games and return the terminal HLE score.
        src = compiler.SOURCE.read_text(encoding="utf8").split("int main()")[0]
        trailer = Path(hle.__file__).with_name("replay.cpp.inc").read_text(encoding="utf8")
        src += trailer.replace("k <= 80", "k <= 200").replace(
            r'"{\"terminal\":true}"', r'"{\"terminal\":true,\"score\":" << s.Score() << "}"'
        )
        assert "s.Score()" in src and "k <= 200" in src
        build = cache.resolve() / (
            "hle_" + hashlib.sha256((compiler.engine_id() + src).encode()).hexdigest()[:14]
        )
        build.mkdir(exist_ok=True, parents=True)
        path = build / "replay.cpp"
        if not path.exists():
            path.write_bytes(src.encode())
        assert path.read_bytes() == src.encode()
        from importlib.util import module_from_spec, spec_from_file_location

        loader = spec_from_file_location(compiler.__name__, compiler.__file__)
        tool = module_from_spec(loader)
        loader.loader.exec_module(tool)
        tool.SOURCE = path
        self.binary = tool.build(build)
        self.process = subprocess.Popen(
            [str(self.binary)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            encoding="ascii",
            bufsize=1,
        )
        self._cached = lru_cache(maxsize=1024)(self._exchange)

    def _exchange(self, cards, log):
        assert (
            len(cards) == 50
            and len(log) <= 200
            and all(a.isascii() and not any(c.isspace() for c in a) and a for a in log)
        )
        line = f"50 {len(log)} " + " ".join(map(str, cards)) + " " + " ".join(log)
        self.process.stdin.write(line + "\n")
        self.process.stdin.flush()
        reply = self.process.stdout.readline()
        if not reply:
            raise RuntimeError("HLE exited during replay")
        return reply


ROOT = Path("runs/hanabi_gap_v2/policy_first_20261227_v4")


def deck(seed):
    # Recover the environment's deal sequence for the offline scorer only.
    # Every generated seat projection must match its recorded digest before use.
    numbers = np.random.RandomState(seed).randint(0, 2**32, size=100, dtype="uint32").tolist()
    n = [3, 2, 2, 2, 1] * 5
    d = []
    for lo, hi in zip(numbers[::2], numbers[1::2]):
        i = bisect_left(list(accumulate(n)), sum(n) * (lo + hi * 2**32) / 2**64)
        d.append(i)
        n[i] -= 1
    return d


def decode(a):
    kind, x = a.split(":")
    if kind in ("play", "discard"):
        return dict(action_type=kind.upper(), card_index=int(x))
    return dict(
        action_type="REVEAL_" + kind.upper(), target_offset=1, **{kind: x if kind == "color" else int(x)}
    )


def token(a):
    k = a["action_type"].removeprefix("REVEAL_").lower()
    return k + ":" + str(a.get(k, a.get("card_index")))


def public(v, seat, t):
    # Each card's direct hint fields are distinct from its plausible sets.
    # Rebuild them and the public discard pile from public moves only.
    fireworks = dict.fromkeys(COLORS, 0)
    pile = []
    hinted = {"self": [{} for i in range(5)], "partner": [{} for i in range(5)]}
    events = []
    for n, item in enumerate(v["history"], 1):
        who = item["by"]
        target = "partner" if who == "self" else "self"
        player = seat if who == "self" else ("P0" if seat == "P1" else "P1")
        a = decode(item["action"])
        miss = False
        if "revealed" in item:
            c, r = item["revealed"]
            if a["action_type"] == "PLAY" and fireworks[c] == r:
                fireworks[c] += 1
            else:
                miss = a["action_type"] == "PLAY"
                pile.append(dict(color=c, rank=r))
            hinted[who].pop(a["card_index"])
            hinted[who].append({})
        else:
            k = item["action"].split(":")[0]
            for idx in item["touched"]:
                hinted[target][idx][k] = a[k]
        events.append(dict(id=n, player=player, move=a, misfire=miss))
    assert fireworks == v["fireworks"]

    def kn(knowledge, who):
        return [
            dict(
                color=h.get("color"),
                rank=h.get("rank"),
                plausible_colors=list(el["colors"]),
                plausible_ranks=el["ranks"],
            )
            for el, h in zip(knowledge, hinted[who])
        ]

    s = dict(
        seat=seat,
        round=t,
        people=["P0", "P1"],
        rank_copies=[3, 2, 2, 2, 1],
        fireworks=fireworks,
        information_tokens=v["information"],
        life_tokens=v["life"],
        deck_size=v["deck_size"],
        discard_pile=pile,
        partner_hand=[dict(color=c, rank=r) for c, r in v["partner_cards"]],
        own_card_knowledge=kn(v["own"], "self"),
        partner_card_knowledge=kn(v["partner_knowledge"], "partner"),
        legal_moves=[decode(a) for a in v["legal"]],
    )
    return dict(state=s, history=events)


def datafile(f):
    return json.loads(f.read_bytes())


def open_db(file):
    return sqlite3.connect(file.resolve().as_uri() + "?mode=ro", uri=True)


def records():
    for arm in ["sibling", "v4"]:
        for where, expected in [("pure", 48), ("replication", 96)]:
            files = sorted((ROOT / where).glob("*_" + arm + ".json"))
            assert len(files) == expected
            for f in files:
                yield where, arm, datafile(f)
    chosen = {}
    for src in ("galaxy", "galaxy_finish"):
        db = open_db(ROOT / src / "loop.sqlite3")
        for key, s in db.execute("select scenario,payload from done where scenario like 'v4/%'"):
            chosen[key] = json.loads(s)
        if src == "galaxy":
            for k, s in db.execute("select k,v from pin where k like 'posthoc_translation/%'"):
                yield "online", "sibling", json.loads(s)
        db.close()
    db = open_db(ROOT / "amd/native4/study.sqlite3")
    for key, s in db.execute("select job,data from results where job like 'v4/%'"):
        if key <= "v4/V046":
            chosen[key] = json.loads(zlib.decompress(s))
    db.close()
    assert set(chosen) == {"v4/V%03d" % i for i in range(1, 49)}
    for key, r in sorted(chosen.items()):
        if r["score"] is not None:
            yield "online", "v4", r


def frames(rec, engine):
    seat = rec["seat"]
    cards = deck(int(rec["pair"].split("::")[2].split("_")[1]))
    log = []
    if seat == "P1":
        options = engine.view(cards, [])["legal"]
        # A seat-1 record begins after the partner's opening. Require a unique exact public snapshot.
        possible = [
            a
            for a in options
            if sha(dump(public(engine.view(cards, [a]), seat, 1)))
            == rec["turns"][0]["observation_sha256"]
        ]
        assert len(possible) == 1, (rec["scenario"], options, possible)
        log = possible
    for turn in rec["turns"]:
        v = engine.view(cards, log)
        o = public(v, seat, turn["turn"])
        assert sha(dump(o)) == turn["observation_sha256"], (rec["scenario"], turn["turn"], "observation")
        yield o["state"], turn
        log.extend(token(f["move"]) for f in turn["public_feedback"])
    assert engine.view(cards, log) == {"terminal": True, "score": rec["score"]}, rec["scenario"]


def affected(actions, objects):
    # Exact-match effects over declared attributes, in legal order.
    return [
        (
            a,
            [
                idx
                for idx, obj in enumerate(objects)
                if (obj.keys() & a.keys()) and all(obj[k] == a[k] for k in obj.keys() & a.keys())
            ],
        )
        for a in actions
    ]


def resolve(rows, assess, compare_pending):
    """Preserve legal order. Never reintroduce actions rejected by the policy."""
    pending = []
    scored = []
    for a, hits in rows:
        status, score = assess(a, hits)
        if status == "accept":
            return a, "direct", 1, hits
        if status == "reject":
            continue
        if status == "defer":
            pending.append(a)
        else:
            assert status == "score"
            scored.append((score, a, hits))
    if scored:
        best, a, hits = max(scored, key=lambda row: row[0])
        if best > 0:
            return a, "positive", 1, hits
    if pending:
        choice, tie = compare_pending(pending)
        return choice, "comparison", tie, next(h for a, h in rows if a == choice)
    if not scored:
        raise ValueError("No admissible action. Return control to caller.")
    _, a, hits = scored[0]
    return a, "fallback", 1, hits


def compare(candidates, domains, weight, value):
    # Preserve domain and candidate order, including exact ties.
    results = []
    for a in candidates:
        labels = tuple(product(*domains(a)))
        w = [weight(a, label) for label in labels]
        top = max(w)
        assert top > 0
        scaled = [x / top for x in w]
        mass = math.fsum(scaled)
        total = 0.0
        for i, x in enumerate(scaled):
            if x:
                total += x / mass * value(a, labels[i])
        results.append(total)
    return candidates[results.index(max(results))], results.count(max(results))


def loss_policy(s, choices, review, uniform=False):
    # Independent reproduction of the frozen V4 model-generated weight and utility.
    known = s["own_card_knowledge"]
    fw = s["fireworks"]
    copies = s["rank_copies"]

    def count(rows):
        return Counter((c["color"], c["rank"]) for c in rows)

    discard = count(s["discard_pile"])
    partner = count(s["partner_hand"])
    own = count(known)

    def weight(a, y):
        c, r = y
        k = known[a["card_index"]]
        if c not in k["plausible_colors"] or r not in k["plausible_ranks"]:
            return 0
        left = max(0, copies[r] - discard[y] - partner[y] - int(r < fw[c]))
        return min(1, left) if uniform else left

    def value(a, y):
        c, r = y
        f = fw[c]
        k = known[a["card_index"]]
        if r < f:
            return 0.0
        b = 7.0 if r == f else max(0.05, (5.0 - r) * 0.8 / (r - f))
        dc, pc, oc = discard[y], partner[y], own[y] - int((k["color"], k["rank"]) == y)
        rem = copies[r] - dc - 1 if review else copies[r] - dc - pc - oc - 1
        if rem <= 0:
            b *= 2.5
        elif rem == 1:
            b *= 1.5
        if review:
            if oc:
                b *= 0.5 if oc == 1 else 0.35
            if pc:
                b *= 0.65 if pc == 1 else 0.45
        else:
            if pc:
                b *= 0.45
            if oc:
                b *= 0.5
            if dc and not pc and not oc:
                b *= 1.2
        return -b

    def domains(a):
        k = known[a["card_index"]]
        return k["plausible_colors"], k["plausible_ranks"]

    return compare(choices, domains, weight, value)


def propose(s, review, uniform=False):
    fw = s["fireworks"]
    ph = s["partner_hand"]
    pk = s["partner_card_knowledge"]
    rows = affected(s["legal_moves"], ph)

    def assess(a, hits):
        if a["action_type"] == "PLAY":
            k = s["own_card_knowledge"][a["card_index"]]
            safe = all(r == fw[c] for c, r in product(k["plausible_colors"], k["plausible_ranks"]))
            return ("accept" if safe else "reject"), None
        if hits:
            (key,) = ph[0].keys() & a.keys()
            gain = sum(ph[i]["rank"] == fw[ph[i]["color"]] and pk[i][key] is None for i in hits)
            return "score", gain
        return "defer", None

    def rank(pending):
        return loss_policy(s, pending, review, uniform)

    a, stage, tie, hits = resolve(rows, assess, rank)
    # Only the audit labels below refer to the original branch names.
    labels = {"direct": "play", "positive": "hint", "comparison": "discard", "fallback": "fallback"}
    return a, labels[stage], tie, hits


def observe_event(groups, group, outcome):
    if outcome is not None:
        row = groups.setdefault(group, [0, 0])
        row[0] += 1
        row[1] += int(outcome)


def next_play(feedback):
    if len(feedback) >= 2:
        return int(feedback[1]["move"]["action_type"] == "PLAY")
    return None


def check(rec, arm, e):
    # Recompute base actions and event forecasts. Consult the historical
    # controller records only to check them and advance the original trajectory.
    cnt = Counter(games=1, total_score=rec["score"])
    groups = {}
    auto = False
    consecutive = 0
    elapsed = 0
    for s, t in frames(rec, e):
        cnt["turns"] += 1
        a, kind, tie, hits = propose(s, arm == "v4")
        n, yes = groups.get(a["action_type"], [0, 0])
        forecast = (yes + 1) / (n + 2)
        assert t["base"] == {"move": a, "p": forecast}, (
            rec["scenario"],
            arm,
            t["turn"],
            kind,
            a,
            forecast,
            t["base"],
        )
        cnt[kind] += 1
        if kind == "discard":
            assert a["action_type"] == "DISCARD"
            rows = affected(s["legal_moves"], s["partner_hand"])
            assert [x for x, h in rows if x["action_type"] != "PLAY" and not h] == [
                x for x in s["legal_moves"] if x["action_type"] == "DISCARD"
            ]
            for k in s["own_card_knowledge"]:
                cnt["dense_labels"] += 25
                cnt["sparse_labels"] += len(k["plausible_colors"]) * len(k["plausible_ranks"])
        if tie > 1:
            cnt["ties"] += 1
        if kind == "fallback":
            assert s["information_tokens"] == 8
            rows = affected(s["legal_moves"], s["partner_hand"])
            assert a == next(x for x, affected_ids in rows if affected_ids)
            cnt["fallback_changed_if_first"] += int(a != s["legal_moves"][0])
            cnt["fallback_used"] += int(t["move"] == a)
        if t["move"] != a:
            cnt["action_other"] += 1
        if t.get("review") is not None:
            review = t["review"]
            assert review["stats"] == groups
            explanation = {
                "chosen": a["action_type"],
                "tok": s["information_tokens"],
                "lives": s["life_tokens"],
                "deck": s["deck_size"],
                "why": (
                    "candidate comparison" if kind == "discard" else "affected partner slots " + str(hits)
                ),
            }
            assert review["hint"] == explanation, (review["hint"], explanation)
            cnt["review"] += 1
        assert ("two_misses" in t["reasons"]) == (auto and consecutive >= 2)
        assert ("eight_auto" in t["reasons"]) == (auto and elapsed >= 8)
        cnt["miss_review"] += int("two_misses" in t["reasons"])
        cnt["only_miss"] += int(t["reasons"] == ["two_misses"])
        if t["reasons"]:
            consecutive = 0
            elapsed = 0
        feedback = t["public_feedback"]
        assert t["move"] == feedback[0]["move"]
        this = t["active"]
        y = next_play(feedback)
        observe_event(groups, t["move"]["action_type"], y)
        assert t["settled"]["y"] == y
        prob = (
            this["p"]
            if this.get("status") != "invalid" and this.get("move") == t["move"] and y is not None
            else None
        )
        miss = None if prob in (None, 0.5) else (prob > 0.5) != y
        consecutive = consecutive + 1 if t["program"] and miss else 0
        elapsed += int(t["program"])
        assert (miss, consecutive, elapsed) == tuple(
            t["settled"][k] for k in ("miss", "streak", "automatic")
        )
        auto = t["auto"]
    cnt["games_with_fallback"] = int(cnt["fallback"] > 0)
    return cnt


def check_transcripts():
    stats = defaultdict(Counter)
    entries = []
    with HLE(Path(".cache/v4-generality-20261227")) as engine:
        for mode, arm, record in records():
            try:
                seen = check(record, arm, engine)
            except Exception:
                print("failed", mode, arm, record["scenario"], flush=True)
                raise
            stats[mode, arm].update(seen)
            entries.append(dict(mode=mode, arm=arm, case=record["scenario"], **seen))
    assert stats["online", "v4"]["games"] == 45 and stats["online", "sibling"]["games"] == 12
    assert len({(row["mode"], row["arm"], row["case"]) for row in entries}) == len(entries) == 345
    columns = list(dict.fromkeys(k for row in entries for k in row))
    with Path(__file__).with_name("audit.csv").open("w", encoding="utf-8-sig", newline="") as out:
        writer = csv.DictWriter(out, fieldnames=columns, restval=0)
        writer.writeheader()
        writer.writerows(entries)
    for key, counts in stats.items():
        print(*key, dict(counts))
    for label, modes in [
        ("program", ["pure", "replication"]),
        ("model", ["online"]),
        ("overall", ["pure", "replication", "online"]),
    ]:
        print(label, dict(sum([v for (m, a), v in stats.items() if m in modes], Counter())))


def no_rerank(s):
    # Restore the original base's discard order, leaving the guard and positive choices untouched.
    def cost(a):
        k = s["own_card_knowledge"][a["card_index"]]
        c, r = k["color"], k["rank"]
        if c is not None and r is not None:
            return r - 100 if r < s["fireworks"][c] or s["fireworks"][c] == 5 else r
        return min(k["plausible_ranks"] or [5])

    return min((a for a in s["legal_moves"] if a["action_type"] == "DISCARD"), key=cost)


def play(engine, rec, arm, variant):
    _, _, unit, seat, partner, _, _ = rec["pair"].split("::")
    seed = int(unit.split("_")[1])
    partner = build_hanabi_partner(partner, seed=seed)
    cards = deck(seed)
    seq = []
    n = 0
    fallback = 0
    while True:
        view = engine.view(cards, seq)
        if view.get("terminal"):
            break
        pid = len(seq) % 2
        who = "P" + str(pid)
        o = public(view, who, len(seq) // 2 + 1)
        s = o["state"]
        if who == seat:
            n += 1
            a, kind, _, _ = propose(s, arm == "v4", variant == "uniform")
            if kind == "fallback":
                fallback += 1
                if variant == "first":
                    a = s["legal_moves"][0]
            if kind == "discard" and variant == "base":
                a = no_rerank(s)
            if variant == "equivalent":
                old = rec["turns"][n - 1]
                assert old["observation_sha256"] == sha(dump(o)), (rec["scenario"], arm, n, "pre-action")
                assert a == old["move"] == old["base"]["move"], (rec["scenario"], arm, n, "suggestion")
        else:
            obs = dict(
                s,
                current_player_offset=0,
                card_knowledge=[s["own_card_knowledge"], s["partner_card_knowledge"]],
                observed_hands=[[], s["partner_hand"]],
            )
            a = partner.act(obs, player_id=pid)
        assert a in s["legal_moves"], (rec["scenario"], n, a)
        seq.append(token(a))
    if variant == "equivalent":
        assert rec["score"] == view["score"] and n == len(rec["turns"])
        expected = [token(f["move"]) for t in rec["turns"] for f in t["public_feedback"]]
        assert seq[int(seat == "P1") :] == expected
    return int(view["score"]), fallback, sha(dump(seq))


def deck_intervals(rows, deck_for_case):
    """Each of the 72 decks supplies two conditions. Resample decks together."""
    for arm in ("v4", "sibling"):
        decks = defaultdict(list)
        for row in rows:
            if row["arm"] == arm:
                decks[deck_for_case[row["case"]]].append(row)
        assert len(decks) == 72 and all(len(pair) == 2 for pair in decks.values())
        draws = np.random.default_rng(20261227).integers(0, len(decks), size=(20_000, len(decks)))
        for v in ("equivalent", "first", "base", "uniform"):
            delta = np.array([fmean(r[v] - r["original"] for r in pair) for pair in decks.values()])
            low, high = np.percentile(delta[draws].mean(axis=1), [2.5, 97.5])
            print(arm, v, "mean and 95% deck interval", delta.mean(), low, high)


def main():
    rows = []
    cache = {}
    deck_for_case = {}
    pair_for_case = {}
    with HLE(Path(".cache/v4-generality-20261227")) as e:
        for mode, arm, r in records():
            if mode == "online":
                continue
            score, times, trace = play(e, r, arm, "equivalent")
            first = play(e, r, arm, "first") if times else (score, times, trace)
            key = r["pair"]
            assert pair_for_case.setdefault(r["scenario"], key) == key
            deck_for_case[r["scenario"]] = key.split("::")[2]
            if key not in cache:
                cache[key] = play(e, r, arm, "base")
            base = cache[key]
            uniform = play(e, r, arm, "uniform")
            rows.append(
                dict(
                    mode=mode,
                    arm=arm,
                    case=r["scenario"],
                    seat=r["seat"],
                    partner=key.split("::")[4],
                    turns=len(r["turns"]),
                    original=int(r["score"]),
                    equivalent=score,
                    fallback=times,
                    first=first[0],
                    base=base[0],
                    uniform=uniform[0],
                    same_if_first=first[2] == trace,
                    same_if_base=base[2] == trace,
                    same_if_uniform=uniform[2] == trace,
                )
            )
            if len(rows) % 24 == 0:
                print("checked", len(rows), flush=True)
    with Path(__file__).with_name("paired.csv").open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)
    for arm in ["v4", "sibling"]:
        for stage in ["pure", "replication", "both"]:
            rr = [x for x in rows if x["arm"] == arm and stage in (x["mode"], "both")]
            print(
                arm,
                stage,
                len(rr),
                "turns",
                sum(x["turns"] for x in rr),
                "fallback",
                sum(x["fallback"] for x in rr),
                "original",
                fmean(x["original"] for x in rr),
            )
            for v in ["first", "base", "uniform"]:
                delta = [x[v] - x["original"] for x in rr]
                print(
                    v,
                    fmean(x[v] for x in rr),
                    round(fmean(delta), 3),
                    sum(d > 0 for d in delta),
                    sum(d == 0 for d in delta),
                    sum(d < 0 for d in delta),
                    sum(x["same_if_" + v] for x in rr),
                )
    deck_intervals(rows, deck_for_case)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Assertions are required for this audit.")
    check_transcripts()
    main()
