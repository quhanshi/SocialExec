"""Create a portable P65 evidence pack from the local request journal and verified replays."""
from __future__ import annotations

import ast
import csv
import json
from collections import Counter
from statistics import fmean
from pathlib import Path

from .design import GAMES, HERE, RUN, digest, read, save_snapshot, seed
from .diagnose import load_case, moves
from .schedule import prior, tasks
from .seal import ARMS

METHODS=(*ARMS,"r18")
METERS=("input_tokens","cached_input_tokens","output_tokens","reasoning_tokens","cost_usd")


def write_csv(name,rows):
    with (HERE/name).open("w",encoding="utf-8",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=list(dict.fromkeys(k for row in rows for k in row)),lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def paired(rows,a,b):
    diffs=[row[a]-row[b] for row in rows]
    return dict(n=len(diffs),delta=fmean(diffs),wins=sum(x>0 for x in diffs),
                ties=diffs.count(0),losses=sum(x<0 for x in diffs))


def stats(rows):
    matched=[r for r in rows if r["p63_text"] is not None]
    stats=dict(n=len(rows),means={k:fmean(r[k] for r in rows) for k in METHODS},
               feedback_vs_initial=paired(rows,"feedback","initial"),
               feedback_vs_review=paired(rows,"feedback","review"),
               feedback_vs_r18=paired(rows,"feedback","r18"))
    if matched:
        stats["matched"]=dict(n=len(matched),means={k:fmean(r[k] for r in matched)
            for k in (*METHODS,"p63_text","p63_agent")},feedback_vs_text=paired(matched,"feedback","p63_text"))
    return stats


def usage(rows):
    return dict(requests=len(rows),**{k:sum(r[k] for r in rows) for k in METERS})


def accounting():
    records=[]
    receipts={p.stem:read(p) for p in (HERE/"receipts").glob("*.json")}
    bad=read(HERE/"probes.json")["recording_errors"]
    for wave in ("first","tech1","tech2","rev1","rev2","tech3","tech4","probe","probe_retry"):
        path=RUN/wave
        requests=[]
        for line in (path/"requests.jsonl").read_text(encoding="utf-8").splitlines():
            r=json.loads(line)
            assert r["ok"] and r["cost_origin"]=="provider_reported" and r["usage"]
            key=r["record_key"]
            status="recording_error" if wave=="probe" and key in bad else "ok"
            phase=wave
            if not wave.startswith("probe"):
                receipt=receipts[key]
                phase="technical" if key.endswith("fix") else receipt["arm"]
                assert receipt["wave"]==wave and receipt["usage"]==r["usage"]
                check=HERE/"checks"/(key+".json")
                if receipt["error"]:
                    status="truncated"
                elif check.exists() and read(check)["test_error"]:
                    status="self_test_failed"
            row=dict(wave=wave,phase=phase,name=key,status=status,**r["usage"],
                     cost_usd=float(r["cost_usd"]),latency_s=round(float(r["latency_s"]),4))
            requests.append(row)
        journal=read(path/"progress.json")["usage"]
        assert all(abs(journal[k]-v)<1e-7 for k,v in usage(requests).items())
        records.extend(requests)
    write_csv("ledger.csv",records)
    return dict(total=usage(records),generation=usage([r for r in records if not r["wave"].startswith("probe")]),
                probes=usage([r for r in records if r["wave"].startswith("probe")]),
                phases={p:usage([r for r in records if r["phase"]==p])
                        for p in dict.fromkeys(x["phase"] for x in records)})


def workspaces(frozen):
    rows=[]
    for p in sorted((HERE/"receipts").glob("*.json")):
        name=p.stem
        record=read(p)
        response=read(RUN/record["wave"]/"responses"/p.name)
        assert digest(response["text"])==record["raw_sha256"]
        row=dict(name=name,game=record["game"],parent=record["parent"],
                 selected=frozen["versions"].get(name,{}).get("arm"),
                 sha256=record["sha256"],finish=record["finish_reason"],error=record["error"])
        if record["sha256"]:
            files=seed(name).export()["files"]
            test=read(HERE/"checks"/p.name)
            row["test"]="failed" if test["test_error"] else "ok"
            row["opening"]="failed" if test["error"] else "ok"
            program=files["strategy.py"]+"\n"+files["signals.py"]
            nodes=list(ast.walk(ast.parse(program)))
            # Distinguish a subscript store from a read of the memory object.
            writes=[n for n in nodes if isinstance(n,ast.Subscript) and isinstance(n.ctx,ast.Store)
                    and isinstance(n.value,ast.Name) and n.value.id=="memory"]
            ignored={id(n.value) for n in writes}
            reads=[n for n in nodes if isinstance(n,ast.Name) and n.id=="memory"
                   and isinstance(n.ctx,ast.Load) and id(n) not in ignored]
            row.update(strategy_lines=len(files["strategy.py"].splitlines()),
                       signals_lines=len(files["signals.py"].splitlines()),
                       test_lines=len(files["checks.py"].splitlines()),
                       test_asserts=sum(isinstance(n,ast.Assert) for n in ast.walk(ast.parse(files["checks.py"]))),
                       memory_reads=len(reads),memory_writes=len(writes))
            if row["selected"]:
                dest=HERE/"listings"/name
                dest.mkdir(parents=True,exist_ok=True)
                for filename,source in files.items():
                    if filename!="auto.py":
                        (dest/(filename+".txt")).write_bytes(source.encode())
        else:
            dest=HERE/"incomplete"
            dest.mkdir(exist_ok=True)
            (dest/(name+".txt")).write_bytes(response["text"].encode())
        rows.append(row)
    write_csv("programs.csv",rows)
    return dict(requests=len(rows),complete=sum(bool(r["sha256"]) for r in rows),
                self_test_failures=[r["name"] for r in rows if r.get("test")=="failed"],
                selected=sum(bool(r["selected"]) for r in rows),
                reading_memory=[r["name"] for r in rows if r["selected"] and r["memory_reads"]])


def smoke():
    folder=RUN/"ct_smoke"
    manifest=read(folder/"frozen_manifest.json")
    reports=[]
    for path in sorted((folder/"transcripts").glob("*.json")):
        row=read(path)
        expected=manifest["initial_workspace_sha256"] if row["arm"]=="socialexec" else None
        for t in row["turns"]:
            a=t["audit"]
            assert a.get("initial_workspace_sha256")==expected
        scheduled=sum(bool(a.get("scheduled_check")) for t in row["turns"] for a in t["audit"].get("bash_audit",[]))
        assert scheduled==int(bool(expected))
        reports.append(dict(arm=row["arm"],turns=len(row["turns"]),initial_workspace_sha256=expected,scheduled=scheduled))
    assert read(folder/"progress.json")["usage"]["requests"]==0 and len(reports)==2
    return reports


def main():
    frozen=read(HERE/"sealed.json")
    replay=read(HERE/"replay.json")
    index={(r["pair"],r["arm"]):r for r in replay["rows"]}
    assert len(index)==len(replay["rows"])==132
    historical=prior()
    scores=[]
    stats_by_game={}
    details=[]
    with (HERE/"actions.jsonl").open("w",encoding="utf-8",newline="\n") as actions:
        for split,games in tasks().items():
            for game,conditions in games.items():
                for t in conditions:
                    pair=t["pair_key"]
                    rec=dict(game=game,item=t["item_id"],seat=t["evaluated_seat"],
                             other=t["other_roles"],pair=pair,opening=t["opening_sha256"])
                    methods=METHODS if split=="screen" else ("initial",)
                    views=set()
                    for arm in methods:
                        row=load_case(t,arm,frozen)
                        audited=index[pair,arm]
                        assert audited["score"]==row["score"]
                        ordered=moves(row)
                        assert audited["moves_sha256"]==digest(json.dumps(ordered,sort_keys=True))
                        decisions=dict(pair=pair,arm=arm,moves=ordered)
                        if arm!="r18":
                            views.add(row["details"][0]["view_sha256"])
                            decisions["evidence"]=[z["report"]["evidence"] for z in row["details"]]
                            if game=="rhs":
                                decisions["outcomes"]=[z["outcome"] for z in row["details"]]
                        actions.write(json.dumps(decisions,ensure_ascii=False,separators=(",",":"))+"\n")
                        details.append(dict(**audited,elapsed_s=row["elapsed_s"],
                            guest_s=round(sum(x["elapsed_s"] for x in row["details"]),5) if arm!="r18" else None))
                        rec[arm]=row["score"]
                    assert len(views)==1
                    if split=="screen":
                        old=historical.get(pair)
                        if old:
                            assert old["opening"]==rec["opening"] and float(old["script"])==rec["r18"]
                        rec.update(vs_initial=rec["feedback"]-rec["initial"],
                                   vs_review=rec["feedback"]-rec["review"],vs_r18=rec["feedback"]-rec["r18"],
                                   p63_text=float(old["text"]) if old else None,
                                   p63_agent=float(old["candidate"]) if old else None)
                        scores.append(rec)
    write_csv("scores.csv",scores)
    write_csv("episodes.csv",details)
    for g in GAMES:
        group=[r for r in scores if r["game"]==g]
        stats_by_game[g]=stats(group)
        if g=="rhs":
            stats_by_game[g]["opponents"]={other:stats([r for r in group if r["other"]==other])
                                           for other in ("WSLS","ToM2")}
    def execution(split):
        subset=[r for r in details if r["split"]==split and r["arm"]!="r18"]
        return dict(games=len(subset),decisions=sum(r["decisions"] for r in subset),
                    guest_s=sum(r["guest_s"] for r in subset),sum_elapsed_s=sum(r["elapsed_s"] for r in subset))
    result=dict(screen=stats_by_game,execution={s:execution(s) for s in ("offline_dev","screen")},
                accounting=accounting(),programs=workspaces(frozen),cli_smoke=smoke())
    save_snapshot(HERE/"summary.json",result)
    print({g:v["means"] for g,v in stats_by_game.items()})
    print(result["accounting"]["total"])


if __name__=="__main__":
    main()
