"""Local development selection and fixed pilot rollouts. No model access or guest code on the host."""
from __future__ import annotations

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
from pathlib import Path
import json
import re
from statistics import mean

from reports.SocialExec_20261220.p65.evaluate import Runner, opening
from reports.SocialExec_20261220.p65.verify import image_id, parse, start, workspace
from reports.SocialExec_20261220.p66 import core
from reports.SocialExec_20261220.p67 import world
from reports.SocialExec_20261220.p70 import design as d
from socialrsi.workspace.paths import digest
from .author import AUTH, BASE, DIRECTIONS, HERE, RUN, package, source_path


def dev():
    refs = {r["pair"]:r for r in core.table(core.HERE / "pairs.csv")}
    rows = []
    for c in core.cases():
        task, game, pair = c["task"], c["game"], c["pair"]
        ref = refs[pair]
        assert task["split"] in ("offline_dev", "screen") and task["pair_key"] == pair
        assert ref["opening"] == task["opening_sha256"] and ref["batch"] == c["batch"]
        assert ref["name"] == BASE[game] and ref["sha256"] == core.work(BASE[game]).sha256
        proof = d.read(core.HERE / ref["proof"])
        assert proof["score"] == float(ref["score"]) and proof["pair"] == pair
        assert float(ref["text"]) == c["text"] == proof["text"]
        rows.append(dict(**c, base=proof["score"], prior=[t["report"]["move"] for t in proof["turns"]]))
    assert len(rows) == len(refs) == len({r["pair"] for r in rows}) == 40
    return rows


def pilot():
    cases = d.panel()
    refs = d.references(cases)
    assert {c.pair for c in cases}.isdisjoint(r["pair"] for r in dev())
    return [dict(task=c.task.manifest_entry(), game=c.game, batch="pilot", pair=c.pair,
                 text=refs[c.pair,"text"]["score"], base=refs[c.pair,"p66"]["score"],
                 prior=refs[c.pair,"p66"]["moves"]) for c in cases]


def validate(game, state, seat, view, raw, is_base):
    _, report = parse(game, state, seat, view, raw)
    move, ev = report["move"], report["evidence"]
    if is_base:
        return report, move, None
    base, other = ev["prior"], ev["alternative"]
    for payload in (base, other):
        if payload is not None:
            parse(game, state, seat, view, json.dumps(dict(move=payload, evidence={})))
    if (not isinstance(base, dict) or other == base or type(ev["prefer_alternative"]) is not bool
            or move != (other if ev["prefer_alternative"] else base) or not isinstance(ev["comparison"], dict)):
        raise ValueError("Inconsistent comparison")
    return report, base, other


def get_template(label):
    return core.work(label) if label in BASE.values() else package(label)


def rollout(row, label, image):
    template = get_template(label)
    seat = row["task"]["evaluated_seat"]
    folder = RUN / "replays" / label / (d.canonical(row["pair"])[:16]+".json")
    stamp = d.canonical([row, template.sha256, image, d.sha256_file(Path(__file__))])
    if folder.exists():
        record = d.read(folder)
        assert record["stamp"] == stamp
        return record
    init = world.opening if row["batch"] == "pilot" else opening
    task = row["task"]
    ws = workspace(task, template, image)
    steps = []
    forked = False
    result = dict(stamp=stamp, name=label, sha256=template.sha256, pair=row["pair"], game=row["game"],
                  batch=row["batch"], item=task["item_id"], seat=seat, other=task["other_roles"],
                  text=row["text"], base=row["base"], score=None, end="", error="", turns=steps)
    with init(task) as (game, state), closing(Runner(ws, image)) as guest:
        while not game.is_terminal(state):
            i = len(steps)
            view = start(ws, game, state, i+1)
            try:
                raw, _ = guest.step(ws)
                report, base, alt = validate(game, state, seat, view, raw, label in BASE.values())
            except (ValueError, KeyError, TypeError) as exc:
                result["error"] = str(exc)[-1100:]
                break
            if not forked:
                assert row["prior"][i] == base, (label, row["pair"], i, row["prior"][i], base)
            changed = base != report["move"]
            forked = forked or changed
            effects = world.advance(game, state, seat, report["move"])
            steps.append(dict(turn=i+1, view=digest(ws._inputs["context.json"]), report=report,
                              available=alt is not None, changed=changed, effects=effects))
        if not result["error"]:
            result["score"], result["end"] = world.outcome(game, state)
            if not forked:
                assert len(steps) == len(row["prior"]) and result["score"] == row["base"]
    d.frozen(folder, result)
    return result


def run_jobs(jobs, workers):
    assert 1 <= workers <= d.DOCKER_SLOTS
    image = image_id()
    assert image == d.panel()[0].image
    result = {}
    with ThreadPoolExecutor(workers) as pool:
        pending = {pool.submit(rollout, row, label, image):(label,row["pair"]) for label,row in jobs}
        for future in as_completed(pending):
            job = pending[future]
            record = future.result()
            result[job] = record
            if record["error"]:
                print("Invalid", job[0], record["error"][-180:], flush=True)
            if len(result) % 10 == 0:
                print(len(result), "/",len(jobs), flush=True)
    return [result[label,row["pair"]] for label,row in jobs]


def compact(record):
    row = {k:v for k,v in record.items() if k not in ("turns", "stamp", "error")}
    turns = record["turns"]
    row.update(steps=len(turns), available=sum(s["available"] for s in turns),
               changed=sum(s["changed"] for s in turns), invalid=int(bool(record["error"])),
               misfires=sum(s["effects"].get("misfire",0) for s in turns),
               critical=sum(s["effects"].get("critical",0) for s in turns))
    if not record["error"]:
        row.update(vs_base=row["score"]-row["base"], vs_text=row["score"]-row["text"])
    return row


def aggregates(records):
    for name, batch in sorted({(r["name"], r["batch"]) for r in records}):
        group = [r for r in records if r["name"] == name and r["batch"] == batch]
        out = dict(name=name, batch=batch, n=len(group), invalid=sum(r["invalid"] for r in group))
        for k in ("steps","available","changed","misfires","critical"):
            out[k] = sum(r[k] for r in group)
        if not out["invalid"]:
            for k in ("base","text","score","vs_base","vs_text"):
                out[k] = mean(r[k] for r in group)
        yield out


def choose(game, rows):
    # Compare task-wise with equal weight for each development batch, including ties.
    options = [(0,0,0,BASE[game])]
    labels = {r["name"] for r in rows if r["name"].startswith(game+"-")}
    for name in labels:
        group = [r for r in rows if r["name"] == name]
        assert {r["batch"] for r in group} == set(core.BATCHES) and len(group) == 2
        if any(r["invalid"] or r["vs_base"] < 0 for r in group):
            continue
        gain = [r["vs_base"] for r in group]
        coverage = sum(r["available"] for r in group)/sum(r["steps"] for r in group)
        options.append((-mean(gain), -min(gain), -coverage, name))
    return min(options)[-1]


def develop(workers):
    rows, labels = dev(), []
    for name in DIRECTIONS:
        label = name+"-fix" if source_path(name+"-fix").exists() else name
        if not source_path(label).exists():
            raise ValueError("Missing candidate " + label)
        try:
            package(label)
        except (ValueError, SyntaxError):
            print("Invalid function", label, flush=True)
            continue
        labels.append(label)
    jobs = [(label,r) for label in labels for r in rows if r["game"] == label.split("-")[0]]
    results = run_jobs(jobs, workers)
    for r in results:
        name = r["name"]
        issue = AUTH / "issues" / (name+".json")
        if r["error"] and not name.endswith("-fix") and not issue.exists():
            last = r["error"].strip().splitlines()[-1]
            # Never forward state payloads or native actions in technical diagnostics.
            if not re.fullmatch(r"(?:Value|Key|Type|Index|UnboundLocal|Name|Attribute|ZeroDivision)Error: [\w .':,()\-\[\]]{1,200}",last, re.ASCII):
                last = "Invalid native action or comparison output"
            d.frozen(issue, dict(sha256=d.sha256_file(source_path(name)), technical_error=last))
    raw = list(map(compact,results))
    suffix = "repaired" if any(label.endswith("-fix") for label in labels) else "initial"
    core.save_table(HERE / f"dev_{suffix}.csv", raw)
    summary = list(aggregates(raw))
    core.save_table(HERE / f"dev_{suffix}_summary.csv", summary)
    for r in summary:
        print(r["name"], r["batch"], "n", r["n"], "invalid",r["invalid"], "vs base",r.get("vs_base"),
              "changes", r["changed"], flush=True)
    if any((AUTH / "issues" / (n+".json")).exists() and not source_path(n+"-fix").exists()
           for n in DIRECTIONS):
        print("Pending technical repair. Selection remains open.")
        return
    chosen = {g: choose(g,summary) for g in BASE}
    frozen = dict(chosen=chosen, versions={g:get_template(n).sha256 for g,n in chosen.items()},
                  programs={n:d.sha256_file(source_path(n)) for n in labels}, summary=summary,
                  plan=d.sha256_file(HERE/"PLAN.md"), evaluator=d.sha256_file(Path(__file__)),
                  dev_cases=d.canonical(rows))
    d.frozen(HERE/"selection.json", frozen)
    print(chosen,flush=True)


def selection():
    lock = d.read(HERE/"selection.json")
    assert lock["plan"] == d.sha256_file(HERE/"PLAN.md") and lock["evaluator"] == d.sha256_file(Path(__file__))
    assert lock["dev_cases"] == d.canonical(dev())
    assert {g:choose(g,lock["summary"]) for g in BASE} == lock["chosen"]
    for n,sha in lock["programs"].items():
        assert d.sha256_file(source_path(n)) == sha
    workspaces = {g:get_template(n) for g,n in lock["chosen"].items()}
    assert {g:v.sha256 for g,v in workspaces.items()} == lock["versions"]
    return lock["chosen"],workspaces


def screen(workers):
    chosen, _ = selection()
    results = run_jobs([(chosen[r["game"]],r) for r in pilot()],workers)
    raw = list(map(compact,results))
    core.save_table(HERE/"pilot.csv",raw)
    summary = list(aggregates(raw))
    core.save_table(HERE/"pilot_summary.csv",summary)
    assert len(raw) == 15 and not any(r["invalid"] for r in raw)
    d.frozen(HERE/"pilot_trajectories.json", {r["pair"]:r["turns"] for r in results})
    for r in summary:
        print(r)


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("dev", "pilot"), default="dev", nargs="?")
    parser.add_argument("--workers", type=int, default=3)
    args = parser.parse_args()
    (develop if args.mode == "dev" else screen)(args.workers)
