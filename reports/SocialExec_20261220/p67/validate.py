"""Rescore recorded native actions with new engines. This does not evaluate a policy or call a model."""
from __future__ import annotations

from argparse import ArgumentParser
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor

from .design import HERE, GAMES, canonical, frozen, read
from .local import POLICIES, path_for
from .world import records, replay


def verify(job):
    task, episode = job
    check = replay(task, episode["arm"], episode["moves"], episode["score"], episode["end"])
    assert all(episode[field] == value for field, value in check.items())
    return episode["pair"], episode["arm"], canonical(episode), len(check["moves"])


def summary(matched):
    return dict(games=len(matched), actions=sum(x[3] for x in matched),
                counts=dict(Counter(x[1] for x in matched)), fingerprint=canonical(sorted(matched)))


def check_local(games):
    for g in games:
        jobs = []
        for r in records():
            task = r["task"]
            if task["benchmark"] != g:
                continue
            for arm in (POLICIES if r["panel"] == "new" else ("p66",)):
                jobs.append((task, read(path_for(task, arm))))
        assert len(jobs) == {"rhs": 366, "ct": 372, "hanabi": 387}[g]
        verified = []
        pool = ProcessPoolExecutor if g == "ct" else ThreadPoolExecutor
        with pool(max_workers=4 if g == "ct" else 3) as workers:
            for i, ok in enumerate(workers.map(verify, jobs), 1):
                verified.append(ok)
                if i % 60 == 0:
                    print(g, i, "independent replay checks", flush=True)
        receipt = summary(verified)
        frozen(HERE / "validation" / (g + ".json"), receipt)
        print(g, receipt["games"], receipt["actions"], flush=True)


def finish():
    from .analysis import exported
    data, conditions = exported()
    tasks = {c["task"]["pair_key"]: c["task"] for c in conditions}
    fixed = defaultdict(list)
    text = []
    for row in data:
        task = tasks[row["pair"]]
        if row["arm"] in POLICIES:
            fixed[task["benchmark"]].append((row["pair"], row["arm"], canonical(row), len(row["moves"])))
        else:
            text.append((task, row))
    result = {}
    for game in GAMES:
        result[game] = summary(fixed[game])
        assert result[game] == read(HERE / "validation" / (game + ".json"))
    with ThreadPoolExecutor(max_workers=3) as pool:
        result["text"] = summary(list(pool.map(verify, text)))
    frozen(HERE / "verified.json", result)
    assert sum(v["games"] for v in result.values()) == len(data)
    print(len(data), "verified native episodes,", sum(v["actions"] for v in result.values()), "moves")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Requires enabled assertions")
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--local", nargs="+", choices=GAMES)
    selected = parser.parse_args().local
    if selected:
        check_local(selected)
    else:
        finish()
