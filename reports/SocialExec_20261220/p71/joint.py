"""Post-hoc check of an exact visible-count certificate, without using the player's hidden hand."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from statistics import mean

from reports.SocialExec_20261220.p62.verify import opening
from reports.SocialExec_20261220.p65.verify import image_id
from reports.SocialExec_20261220.p66.core import canonical, frozen, read, save_table, table
from reports.SocialExec_20261220.p67 import world
from reports.SocialExec_20261220.p70 import design
from socialrsi.agents.socialexec_checks.constraints import joint_status, play_status
from socialrsi.workspace.paths import digest
from .transfer import HERE, RUN, dev, extract, rollout


def scan(task, moves, alternatives, *, strict):
    """Replay all the actual choices. An identical prefix is reused only if every choice agrees."""
    seat = task["evaluated_seat"]
    choices = {alt["turn"]: alt for alt in alternatives}
    events = []
    with opening(task) as (game, state):
        for i, move in enumerate(moves, 1):
            if i in choices:
                alt = choices[i]
                c = game.shell_projection(state, seat, i)["parameters"]
                old = play_status(c, alt["alt"])
                new = joint_status(c, alt["alt"])
                expected = alt["alt"] if new in ("certain", "other") else alt["base"]
                events.append(dict(turn=i, loose=old, joint=new, changed=move != expected))
                assert new != "unknown" and (not strict or move == expected)
            effects = world.advance(game, state, seat, move)
            if i in choices and move == choices[i]["alt"] and move.get("action_type") == "PLAY":
                assert effects["misfire"] == 0
        score, end = world.outcome(game, state)
    return score, end, events


def evaluate(inputs):
    record, doc, task, proof, source, image = inputs
    name, item = record["rule"], task["item_id"]
    assert digest(source) == record["sha256"]
    score, end, events = scan(task, doc["moves"], doc["alternatives"], strict=False)
    assert score == float(record["score"]) and end == record["end"]
    changes = [x["turn"] for x in events if x["changed"]]
    selected = int(record["changed"])
    path_hash = record["path_sha256"]
    if changes:
        file = RUN / "joint" / name / (item + ".json")
        if not file.exists():
            frozen(file, rollout(task, proof, name, source, "joint", image, extra_status=joint_status))
        report = read(file)
        assert report["sha256"] == record["sha256"] and report["pair"] == task["pair_key"]
        steps = report["steps"]
        actual = [s["action"] for s in steps]
        alts = [s for s in steps if s["alt"]]
        score, end, _ = scan(task, actual, alts, strict=True)
        assert score == report["score"] and end == report["end"]
        assert next(i for i, (a, b) in enumerate(zip(doc["moves"], actual), 1) if a != b) == changes[0]
        selected = sum(s["action"] != s["base"] for s in steps)
        path_hash = canonical(actual)
        print(name, item, "split", changes[0], "loose", record["score"], "joint", score, flush=True)
    return dict(rule=name, item=item, cartesian=float(record["score"]), joint=score,
                delta=score-float(record["score"]), original=proof["score"], vs_original=score-proof["score"],
                new_certain=sum(e["loose"] == "uncertain" and e["joint"] == "certain" for e in events),
                new_impossible=sum(e["loose"] == "uncertain" and e["joint"] == "impossible" for e in events),
                first_split=changes[0] if changes else None, played=selected, outcome=end, path_sha256=path_hash)


def main():
    cases = design.panel()
    sources = extract(cases)
    decks = {t["item_id"]: (t, proof) for t, proof in dev()}
    archive = read(HERE / "transfer_actions.json")
    image = image_id()
    assert image == cases[0].image
    jobs = []
    for r in table(HERE / "transfer.csv"):
        if r["mode"] != "certain":
            continue
        k = "/".join((r["rule"], r["item"], r["shared_with"] or "certain"))
        jobs.append((r, archive[k], *decks[r["item"]], sources[r["rule"]], image))
    assert len(jobs) == 24
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(evaluate, jobs))
    save_table(HERE / "joint.csv", results)
    for name in sorted(sources):
        selected = [r for r in results if r["rule"] == name]
        print(name, mean(r["joint"] for r in selected), mean(r["delta"] for r in selected))


if __name__ == "__main__":
    main()
