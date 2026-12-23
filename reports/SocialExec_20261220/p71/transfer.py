"""Stress-test every accepted Hanabi revision on the eight older P66 development decks."""
from __future__ import annotations

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
import json
from statistics import mean

from reports.SocialExec_20261220.p62.verify import opening
from reports.SocialExec_20261220.p65.evaluate import Runner
from reports.SocialExec_20261220.p65.verify import image_id, parse, start, workspace
from reports.SocialExec_20261220.p66 import core
from reports.SocialExec_20261220.p67 import world
from reports.SocialExec_20261220.p70 import design
from reports.SocialExec_20261220.p70.archive import records
from socialrsi.agents.socialexec.revisions import DRIVER, Frame, encode, legal, probe
from socialrsi.agents.socialexec_checks.constraints import failure, play_status
from socialrsi.workspace.paths import digest
from socialrsi.workspace.shell_backend import ShellBackend

HERE = Path(__file__).resolve().parent
RUN = design.ROOT / "runs/socialexec_p71"
MODES = ("raw", "possible", "certain")


def extract(cases, *, partial=False):
    sources = {}
    archived = records() if (design.HERE / "trajectories.json").exists() else {}
    for c in cases:
        if c.game != "hanabi":
            continue
        path = design.finished(c, "adaptive")
        if path.exists():
            turns = core.read(path)["turns"]
        elif archived:
            turns = archived[design.key(c, "adaptive")]["turns"]
        elif partial:
            turns = [core.read(p) for p in sorted(
                (design.RUN / "turns" / design.key(c, "adaptive")).glob("*.json"))]
        else:
            raise RuntimeError("Finish the adaptive panel before finalizing the transfer audit")
        for t in turns:
            r = t["revision"]
            if r["status"] != "accepted":
                continue
            name = f"{c.task.item_id}_t{t['turn']:02d}"
            file = HERE / "rules" / (name + ".txt")
            source = r["candidate"].encode() if "candidate" in r else file.read_bytes()
            assert digest(source) == r["candidate_sha256"]
            if archived:
                old = archived[design.key(c, "adaptive")]["turns"][t["turn"]-1]
                assert old["revision"]["candidate_sha256"] == digest(source)
            file.parent.mkdir(exist_ok=True)
            if not file.is_file():
                file.write_bytes(source)
            assert file.read_bytes() == source
            sources[name] = source
    return sources


def dev():
    scores = {p["pair"]: p for p in core.table(core.HERE / "pairs.csv")}
    rows = []
    for case in core.cases():
        if case["game"] != "hanabi":
            continue
        ref = scores[case["pair"]]
        assert ref["name"] == "hanabi-h22" and ref["opening"] == case["task"]["opening_sha256"]
        proof = core.read(core.HERE / ref["proof"])
        assert proof["pair"] == case["pair"] and proof["score"] == float(ref["score"])
        rows.append((case["task"], proof))
    assert len(rows) == len({t["item_id"] for t, _ in rows}) == 8
    return rows


class RuleRunner:
    """One separate guest per episode, with a fresh child and a fresh input file every decision."""

    def __init__(self, source, image):
        self.view = SimpleNamespace(files={"revision.py": source, "auto.py": DRIVER}, _lib={})
        self.guest = Runner(self.view, image)

    def __call__(self, frame):
        self.view._inputs = {"context.json": encode([frame.inputs()]).encode()}
        raw, _ = self.guest.step(self.view)
        move, = json.loads(raw)
        assert move is None or legal("hanabi", frame.c, move)
        return move

    def close(self):
        self.guest.close()


def rollout(task, proof, name, source, mode, image, *, extra_status=None):
    template = core.work("hanabi-h22")
    assert template.sha256 == proof["sha256"]
    ws = workspace(task, template, image)
    path, frames = [], []
    prefix = True
    seat = task["evaluated_seat"]
    with opening(task) as (engine, state), closing(Runner(ws, image)) as base, (
            closing(RuleRunner(source, image))) as rule:
        while not engine.is_terminal(state):
            turn = len(path) + 1
            view = start(ws, engine, state, turn)
            raw, _ = base.step(ws)
            _, report = parse(engine, state, seat, view, raw)
            frame = Frame(json.loads(ws._inputs["context.json"]), engine.workspace_moves(state, seat),
                          report["move"], report["evidence"])
            if prefix:
                old = proof["turns"][turn-1]
                assert old["report"] == report and old["view_sha256"] == digest(ws._inputs["context.json"])
            proposed = rule(frame)
            alt = proposed if proposed and proposed != frame.base else None
            status = (extra_status or play_status)(frame.c, alt)
            if extra_status is None:
                choice = alt if alt and not failure(frame.c, alt, mode) else frame.base
                allowed = [m for m in MODES if (alt if alt and not failure(frame.c, alt, m) else frame.base) == choice]
            else:
                assert mode not in MODES
                choice = alt if alt and status in ("other", "certain") else frame.base
                allowed = [mode]
            effects = world.advance(engine, state, seat, choice)
            if choice == alt and status == "impossible":
                assert effects["misfire"]
            if choice == alt and status == "certain":
                assert not effects["misfire"]
            prefix = prefix and choice == frame.base
            frames.append(frame)
            path.append(dict(turn=turn, base=frame.base, proposed=proposed, alt=alt, status=status,
                             action=choice, same=allowed, **effects))
        score, end = world.outcome(engine, state)
        if prefix:
            assert score == proof["score"] and end == proof["end"] and len(path) == len(proof["turns"])
    # Validate the accelerated guest against the normal, stateless backend for every decision.
    assert probe(ShellBackend(image=image), None, "hanabi", source, frames) == [p["proposed"] for p in path]
    same = [m for m in (MODES if extra_status is None else (mode,)) if all(m in step["same"] for step in path)]
    assert mode in same
    return dict(name=name, sha256=digest(source), pair=task["pair_key"], mode=mode, same=same,
                score=score, end=end, original=proof["score"], steps=path)


def evaluate(item):
    (task, proof), (name, source), image = item
    cache = RUN / "rollouts" / name / task["item_id"]
    results = {}
    for mode in MODES:
        if mode in results:
            continue
        file = cache / (mode + ".json")
        if file.is_file():
            row = core.read(file)
        else:
            row = rollout(task, proof, name, source, mode, image)
            core.frozen(file, row)
        assert row["sha256"] == digest(source) and row["pair"] == task["pair_key"] and mode in row["same"]
        assert row["original"] == proof["score"] and row["mode"] == mode
        for other in row["same"]:
            assert other not in results
            results[other] = row
    rows = []
    for mode in MODES:
        doc = results[mode]
        steps = doc["steps"]
        changed = [s for s in steps if s["action"] != s["base"]]
        rows.append(dict(rule=name, sha256=digest(source), item=task["item_id"], seat=task["evaluated_seat"],
                         partner=task["other_roles"], mode=mode, shared_with=doc["mode"] if mode != doc["mode"] else "",
                         original=proof["score"], score=doc["score"], delta=doc["score"] - proof["score"],
                         end=doc["end"], turns=len(steps), first_change=changed[0]["turn"] if changed else None,
                         proposed=sum(bool(s["alt"]) for s in steps), changed=len(changed),
                         blocked=sum(bool(s["alt"]) and s["action"] == s["base"] for s in steps),
                         impossible=sum(s["status"] == "impossible" for s in steps),
                         uncertain=sum(s["status"] == "uncertain" for s in steps),
                         plays=sum(s["action"]["action_type"] == "PLAY" for s in steps),
                         misfires=sum(s["misfire"] for s in steps), new_misfires=sum(s["misfire"] for s in changed),
                         path_sha256=core.canonical([s["action"] for s in steps])))
    print(name, task["item_id"], proof["score"], [r["score"] for r in rows], flush=True)
    return rows


def summarize(rows):
    groups = []
    for name in sorted({r["rule"] for r in rows}):
        for mode in MODES:
            xs = [x for x in rows if x["mode"] == mode and x["rule"] == name]
            groups.append(dict(rule=name, mode=mode, n=len(xs), original=mean(r["original"] for r in xs),
                               score=mean(r["score"] for r in xs), delta=mean(r["delta"] for r in xs),
                               changed_games=sum(r["changed"] > 0 for r in xs),
                               wins=sum(r["delta"] > 0 for r in xs), losses=sum(r["delta"] < 0 for r in xs),
                               **{k: sum(x[k] for x in xs) for k in (
                                   "proposed", "changed", "blocked", "impossible", "uncertain", "plays",
                                   "misfires", "new_misfires")}))
    return groups


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--partial", action="store_true")
    parser.add_argument("--smoke", action="store_true")
    parser.add_argument("--jobs", type=int, default=2, choices=(1, 2, 3, 4))
    args = parser.parse_args()
    cases = design.panel()
    image = image_id()
    assert image == cases[0].image
    sources = extract(cases, partial=args.partial)
    decks = dev()
    assert not {c.task.item_id for c in cases} & {t["item_id"] for t, _ in decks}
    jobs = [(task, rule, image) for task in decks for rule in sorted(sources.items())]
    assert jobs
    rows = []
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        for report in pool.map(evaluate, jobs[:1] if args.smoke else jobs):
            rows.extend(report)
    if not args.partial and not args.smoke:
        core.save_table(HERE / "transfer.csv", rows)
        core.save_table(HERE / "transfer_summary.csv", summarize(rows))


if __name__ == "__main__":
    main()
