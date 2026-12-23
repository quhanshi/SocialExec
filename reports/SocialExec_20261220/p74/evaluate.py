"""Development, locked replication and conditional pilot. Never call a model."""
from __future__ import annotations

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import closing
from pathlib import Path
from statistics import mean
from types import SimpleNamespace

from reports.SocialExec_20261220.p65.evaluate import Runner, opening
from reports.SocialExec_20261220.p65.verify import image_id, parse, start, workspace
from reports.SocialExec_20261220.p66.core import save_table
from reports.SocialExec_20261220.p67 import world
from reports.SocialExec_20261220.p70 import design as d
from reports.SocialExec_20261220.p72 import evaluate as prior
from socialrsi.experiments import rhs
from socialrsi.workspace.errors import DockerSandboxUnavailableError
from socialrsi.workspace.paths import digest
from .author import BASE, VARIANTS, HERE, RUN, path, program


def dev():
    rows = [r for r in prior.dev() if r["game"]=="rhs"]
    assert len(rows) == 12
    return rows


def repeat_cases():
    ref = [r["task"] for r in dev() if r["batch"]=="added"]
    allowed = {(r["item_id"],r["evaluated_seat"],r["other_roles"]) for r in ref}
    assert len(allowed) == 6 and len({r[0] for r in allowed}) == 3
    planned = rhs.plan(SimpleNamespace(split="screen",opponents=sorted({r[2] for r in allowed}),
                                       roles=["hider","seeker"],repeats=[2,3],arms=["SocialExec"]))
    rows = []
    for e in planned:
        spec = e.manifest_entry()
        if (spec["item_id"],spec["evaluated_seat"],spec["other_roles"]) in allowed:
            rows.append(dict(game="rhs",pair=spec["pair_key"],batch=f"repeat_{spec['repeat']}",task=spec))
    assert len(rows) == len({r["pair"] for r in rows}) == 12
    assert not {r["pair"] for r in rows}.intersection(r["pair"] for r in dev()+prior.pilot())
    return rows


def protocol():
    auth = d.read(HERE/"author.json")
    versions = d.read(HERE/"versions.json")["versions"]
    assert auth["plan"] == d.sha256_file(HERE/"PLAN.md") and set(versions) == set(VARIANTS)
    assert auth["author"] == d.sha256_file(HERE/"author.py") and auth["parent"] == program(BASE).sha256
    assert auth["compose"] == d.sha256_file(d.ROOT/"src/socialrsi/agents/socialexec_compare/compose.py")
    for n,v in versions.items():
        assert v["file"] == d.sha256_file(path(n))
        if v["workspace"]:
            assert v["workspace"] == program(n).sha256
    image = image_id()
    assert image == d.panel()[0].image
    return dict(auth=d.canonical(auth),versions=versions,image=image,runner=d.sha256_file(Path(__file__)),
                dev=d.canonical(dev()), repeats=d.canonical(repeat_cases()))


def rollout(row, name, lock):
    task = row["task"]
    seat, image = task["evaluated_seat"], lock["image"]
    ws = workspace(task,program(name),image)
    stamp = d.canonical([lock,row,name])
    file = RUN/"rollouts"/name/(d.canonical(row["pair"])[:16]+".json")
    if file.exists():
        data = d.read(file)
        assert data["stamp"] == stamp
        return data
    data = dict(stamp=stamp, pair=row["pair"], name=name, batch=row["batch"], item=task["item_id"],
                seat=seat, repeat=task["repeat"],score=None,error="",turns=[])
    init = world.opening if row["batch"] == "pilot" else opening
    with init(task) as (engine,state), closing(Runner(ws,image)) as guest:
        for n in range(1,51):
            view = start(ws,engine,state,n)
            try:
                raw, _ = guest.step(ws)
                report, base, _ = prior.validate(engine,state,seat,view,raw,name==BASE)
            except (KeyError,ValueError,TypeError) as exc:
                data["error"] = str(exc)[-500:]
                break
            payload = report["move"]
            payoff = world.advance(engine,state,seat,payload)["payoff"]
            data["turns"].append(dict(t=n,view=digest(ws._inputs["context.json"]),base=base,
                                      move=payload,changed=payload!=base,payoff=payoff,
                                      evidence=report["evidence"]))
        if not data["error"]:
            data["score"],data["end"] = world.outcome(engine,state)
            assert data["score"] == sum(t["payoff"] for t in data["turns"])
    d.frozen(file,data)
    return data


def jobs(rows, names, lock, workers):
    def run(row,name):
        try:
            return rollout(row,name,lock)
        except DockerSandboxUnavailableError as exc:
            if "docker info timed out" not in str(exc):
                raise
            print("Docker startup timeout, retrying once",name,row["batch"],flush=True)
            return rollout(row,name,lock)
    assert 1 <= workers <= 3
    out = {}
    with ThreadPoolExecutor(max_workers=workers) as pool:
        pending = {pool.submit(run,r,n):(n,r["pair"]) for n in names for r in rows}
        for f in as_completed(pending):
            out[pending[f]] = f.result()
            if len(out)%6 == 0 or len(out)==len(pending):
                print(len(out),"/",len(pending),flush=True)
    return out


def pair(record, ref):
    steps, err = record["turns"], record["error"]
    out = {k:v for k,v in record.items() if k not in ("stamp","turns","error")}
    out.update(base=ref["base"],text=ref.get("text"),invalid=int(bool(err)),steps=len(steps))
    changed = [t for t in steps if t["changed"]]
    first = changed[0]["t"] if changed else None
    for step in steps[:first]:
        assert step["base"] == ref["prior"][step["t"]-1]
    if not err and first is None:
        assert record["score"] == ref["base"]
    if not err:
        out.update(delta=out["score"]-out["base"],changed=len(changed),first=first,
                   same_round=2*sum(t["payoff"] for t in changed))
        if ref.get("text") is not None:
            out["vs_text"] = out["score"]-out["text"]
    return out


def summarize(rows):
    for name,batch in sorted({(r["name"],r["batch"]) for r in rows}):
        selected = [r for r in rows if r["name"]==name and r["batch"]==batch]
        g = dict(name=name,batch=batch,n=len(selected),invalid=sum(r["invalid"] for r in selected))
        if not g["invalid"]:
            for key in ("score","base","delta","text","vs_text"):
                if selected[0].get(key) is not None:
                    g[key] = mean(r[key] for r in selected)
            for key in ("changed","same_round"):
                g[key] = sum(r[key] for r in selected)
            g["wtl"] = [sum((r["delta"]>0)-(r["delta"]<0)==s for r in selected) for s in (1,0,-1)]
        yield g


def rank(stats):
    options = []
    for name in {r["name"] for r in stats}:
        both = [r for r in stats if r["name"]==name]
        if any(r["invalid"] for r in both):
            continue
        assert len(both)==2 and {r["batch"] for r in both}=={"original","added"}
        low = min(s["delta"] for s in both)
        gain = sum(s["delta"] for s in both)
        eligible = low>=0 and gain>0
        options.append((not eligible,-low,-gain,name))
    if not options:
        raise ValueError("No valid programs")
    diagnostic,_,_,n = min(options)
    return dict(candidate=n, eligible=not diagnostic)


def export(group,rows):
    summary = list(summarize(rows))
    save_table(HERE/f"{group}.csv",rows)
    save_table(HERE/f"{group}_summary.csv",summary)
    for r in summary:
        print(r,flush=True)
    return summary


def study(workers):
    lock = d.frozen(HERE/"protocol.json", protocol())
    rows = dev()
    names = [n for n in VARIANTS if lock["versions"][n]["workspace"]]
    results = jobs(rows,names,lock,workers)
    details = [pair(results[n,r["pair"]],r) for n in names for r in rows]
    summary = export("development",details)
    selection = d.frozen(HERE/"selection.json",dict(**rank(summary),summary=summary,lock=d.canonical(lock)))
    n = selection["candidate"]
    print("Frozen",n,"eligible",selection["eligible"],flush=True)
    extra = repeat_cases()
    fresh = jobs(extra,[BASE,n],lock,workers)
    comparison = []
    for r in extra:
        control = fresh[BASE,r["pair"]]
        assert not control["error"]
        ref = dict(base=control["score"],prior=[t["move"] for t in control["turns"]])
        comparison.append(pair(fresh[n,r["pair"]],ref))
    repeats = export("repeat",comparison)
    by_item = [dict(item=item,base=mean(r["base"] for r in comparison if r["item"]==item),
                    score=mean(r["score"] for r in comparison if r["item"]==item),
                    delta=mean(r["delta"] for r in comparison if r["item"]==item))
               for item in sorted({r["item"] for r in comparison}) if not any(r["invalid"] for r in comparison)]
    if by_item:
        save_table(HERE/"repeat_items.csv",by_item)
    passes = (all(not s["invalid"] and s["delta"] >= 0 for s in repeats)
              and sum(s["delta"] for s in repeats)>0)
    apply = passes and selection["eligible"]
    d.frozen(HERE/"decision.json",dict(candidate=n,development=selection["eligible"],repetition=passes,
                                      selected=n if apply else BASE,summary=repeats))
    print("Selected",n if apply else BASE,flush=True)
    if apply:
        cases = [r for r in prior.pilot() if r["game"] == "rhs"]
        records = jobs(cases,[n],lock,workers)
        export("pilot",[pair(records[n,r["pair"]],r) for r in cases])


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--workers",type=int,default=2)
    study(parser.parse_args().workers)
