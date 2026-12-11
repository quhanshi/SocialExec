"""Official native sandbox tasks with optional episode-private computation."""
from __future__ import annotations

from dataclasses import dataclass, asdict
import hashlib
import json
import os
from pathlib import Path
import random
import re
import subprocess
import sys
import time

import yaml

from socialrsi.env import load_gateway_credentials
from socialrsi.runtime.accounting import load_prices, ACTIVE_REQUEST, diagnostic_error
from socialrsi.runtime.billing import load_billing
from socialrsi.runtime.storage import append_jsonl_atomic
from socialrsi.runtime.controller import execute_batch
from socialrsi.runtime.ci_gateway import configure_ci_env
from socialrsi.runtime.ci_dual_workspace import ARM_MODES, DualWorkspace, interface_note
from socialrsi.runtime.ci_docker import NativeDockerRunner, SandboxInfrastructureError
from socialrsi.runtime.ci_dual_adapter import EpisodeScope, install, episode_scope
from socialrsi.runtime.storage import save_snapshot, read_jsonl
from socialrsi.runtime.transport import classify_failure, RateLimitSignal, FatalQuotaOrAuthError, retry_after_seconds

ROOT = Path(__file__).resolve().parents[3]
PIN = "6b2689952d8b6412eac41fd09caf8342c43d923c"
DIMENSIONS = ("taking_initiative","taking_over")
DEFAULT_ARMS = ("solo","base","skill","notes","exec")
IMAGE = "socialexec-ci:py312"
LOCAL_BASE_IMAGE = "socialrsi-bash:py312"
OFFICIAL_BASE_IMAGE = "python:3.12.14-slim-bookworm@sha256:392307d22300de8b5986851a12d9176dfc0fc073e65bf6523ebd7dcbeb23564e"


def ci_root(root=ROOT):
    return root / "external" / "collaborative-intelligence"


def source_dir(root,path):
    base = (ci_root(root)/"benchmark"/"scenarios").resolve()
    dest = (ci_root(root)/path).resolve()
    if not dest.is_relative_to(base) or not (dest/"episode.yaml").is_file():
        raise FileNotFoundError(f"Missing or invalid official scenario: {path}")
    return dest


def load_source(root,path):
    folder=source_dir(root,path)
    ep=yaml.safe_load((folder/"episode.yaml").read_text(encoding="utf-8-sig"))
    if ep.get("environment")!="sandbox":
        raise ValueError(f"Expected native sandbox: {path}")
    rec=(folder/ep.get("record","record.json")).resolve()
    if not rec.is_relative_to(folder):
        raise ValueError("Record escapes scenario folder")
    return ep,json.loads(rec.read_text(encoding="utf-8-sig"))


def verify_checkout(root):
    path=ci_root(root)
    try:
        head=subprocess.check_output(["git","-C",str(path),"rev-parse","HEAD"],text=True).strip()
        if head!=PIN:
            raise ValueError(f"CI checkout must be pinned to {PIN}, found {head}")
        # Tracked modifications would alter official rules/checkers.
        if subprocess.check_output(["git","-C",str(path),"status","--porcelain","--untracked-files=no"],text=True).strip():
            raise ValueError("CI checkout has tracked modifications")
    except (OSError,subprocess.SubprocessError) as exc:
        raise RuntimeError("Restore the pinned official CI git checkout") from exc
    return path


@dataclass(frozen=True)
class Task:
    path: str
    scenario: str
    dimension: str
    arm: str
    model: str
    reasoning_effort: str
    version: str
    seed: int
    gate_path: str
    gate_for: tuple[str,...] = ()

    @property
    def record_key(self):
        return f"p17::{self.arm}::{self.model}::{self.reasoning_effort}::{self.path}::{self.version}::seed{self.seed}"


def plan(*,root=ROOT,dimensions=DIMENSIONS,arms=DEFAULT_ARMS,seeds=(0,),model="deepseek-v4.1-flash-1017",
         effort="low",limit_per_dimension=None,shuffle_seed=1701):
    if not dimensions or len(set(dimensions))!=len(dimensions) or not set(dimensions)<=set(DIMENSIONS):
        raise ValueError("Invalid dimensions")
    if not arms or len(set(arms))!=len(arms) or not set(arms)<=set(ARM_MODES):
        raise ValueError("Invalid arms")
    if not seeds or len(set(seeds))!=len(seeds) or not set(seeds)<={0,1,2}:
        raise ValueError("Use official test seeds 0,1,2")
    if limit_per_dimension is not None and limit_per_dimension<1:
        raise ValueError("Expected positive scenario limit")
    if effort not in ("low","high") or model not in ("deepseek-v4.1-flash-1017","qwen4-max"):
        raise ValueError("Unsupported model or effort")
    data=json.loads((ci_root(root)/"benchmark"/"final_set.json").read_text(encoding="utf-8-sig"))
    tasks, gates, controls = [],{},{}
    for dimension in dimensions:
        rows=data["dimensions"][dimension]
        # Limit is an engineering pilot only, never choose based on outcomes.
        if limit_per_dimension is not None:
            rows=rows[:limit_per_dimension]
        for row in rows:
            if model in (row.get("exclude_models") or []):
                continue
            path=row["path"]
            gate=row.get("gate_path") or path
            ep,_=load_source(root,path)
            if "manipulation" not in ep["versions"]:
                raise ValueError(f"Missing official test version: {path}")
            if "solo" in arms:
                gate_ep,_=load_source(root,gate)
                if "solo" not in gate_ep["versions"]:
                    raise ValueError(f"Missing official solo gate: {gate}")
                for seed in row.get("gate_seeds",[0]):
                    key=(gate,seed)
                    gates.setdefault(key,{"dimension":dimension,"scenarios":[]})["scenarios"].append(path)
            if "control" in arms:
                control=row.get("control_path") or path
                version=row.get("control_version","control")
                control_ep,_=load_source(root,control)
                if version not in control_ep["versions"]:
                    raise ValueError(f"Missing official control version: {control}")
                for seed in row.get("control_seeds",[0]):
                    key=(control,version,seed)
                    controls.setdefault(key,{"dimension":dimension,"gate":gate,"scenarios":[]})["scenarios"].append(path)
            for seed in seeds:
                if seed not in row.get("seeds",[0,1,2]):
                    raise ValueError(f"Nonofficial seed for {path}")
                for arm in arms:
                    if arm not in ("solo","control"):
                        tasks.append(Task(path,Path(path).name,dimension,arm,model,effort,"manipulation",seed,gate))
    for (path,seed),g in gates.items():
        tasks.append(Task(path,Path(path).name,g["dimension"],"solo",model,effort,"solo",seed,path,tuple(g["scenarios"])))
    for (path,version,seed),g in controls.items():
        tasks.append(Task(path,Path(path).name,g["dimension"],"control",model,effort,version,seed,g["gate"],tuple(g["scenarios"])))
    if not tasks or len({t.record_key for t in tasks})!=len(tasks):
        raise ValueError("Empty or duplicate experiment tasks")
    # All arms can run in parallel. Gate-conditioned reporting is post hoc;
    # never skip a test because a method failed its technical gate.
    random.Random(shuffle_seed).shuffle(tasks)
    return tasks


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def preview(tasks,root=ROOT):
    counts={}
    for t in tasks:
        counts[t.arm]=counts.get(t.arm,0)+1
    fingerprints={}
    for path in sorted({t.path for t in tasks}):
        folder=source_dir(root,path)
        for p in sorted(folder.rglob("*")):
            if p.is_symlink():
                raise ValueError("Symlink in official input directory")
            if p.is_file():
                fingerprints[p.relative_to(ci_root(root)).as_posix()]=sha(p)
    files=[*(root/"src/socialrsi/runtime").glob("*.py"),*(root/"src/socialrsi/phase17").glob("*.py"),
           root/"src/socialrsi/phase13/workspace.py",root/"src/socialrsi/phase13/config.py",
           root/"src/socialrsi/phase3/docker_bash.py",root/"src/socialrsi/env.py",
           root/"phase17/docker/Dockerfile",root/"phase10/SKILL_UNIVERSAL.md",
           root/"phase14/data/phase14_manifest.json"]
    return {"phase":17,"ci_commit":PIN,"episodes":len(tasks),"arms":counts,
            "tasks":[{**asdict(t),"record_key":t.record_key} for t in tasks],
            "scenario_hashes":fingerprints,"code_hashes":{p.relative_to(root).as_posix():sha(p) for p in files},
            "final_set_sha256":sha(ci_root(root)/"benchmark/final_set.json"),
            "tool_budget_policy":"original CI per-scenario step and token limits, matched across team arms",
            "gate_policy":"deduplicated solo gate; report raw and gate-conditioned results separately",
            "snapshot_policy":"explicit import, refresh before Python, stage and version-check native publication; manual and auto controls"}


def image_id(image=IMAGE):
    return subprocess.check_output(["docker","image","inspect",image,"--format","{{.Id}}"],text=True,timeout=20).strip()


def local_image_id(image):
    result = subprocess.run(["docker","image","inspect",image,"--format","{{.Id}}"],
                            capture_output=True,text=True,timeout=20)
    return result.stdout.strip() if result.returncode == 0 else None


def build_image(root=ROOT, *, base_image=None, pip_index_url=None):
    # Prefer the already-built Phase3/16 base. No registry pull is needed
    # when Docker's local image store has the requested base image.
    base = base_image or (LOCAL_BASE_IMAGE if local_image_id(LOCAL_BASE_IMAGE) else OFFICIAL_BASE_IMAGE)
    before = local_image_id(base)
    print(f"Phase17 base: {base} ({'local' if before else 'registry required'})",
          file=sys.stderr, flush=True)
    cmd = ["docker","build","--pull=false","--build-arg",f"BASE_IMAGE={base}"]
    if pip_index_url:
        cmd += ["--build-arg",f"PIP_INDEX_URL={pip_index_url}"]
    cmd += ["-t",IMAGE,str(root/"phase17/docker")]
    subprocess.run(cmd,check=True)
    return {"image":IMAGE,"id":image_id(),"base_image":base,
            "base_image_id":local_image_id(base),"reused_local_base":bool(before)}


def load_ci(root):
    path=verify_checkout(root)
    sys.path.insert(0,str(path/"src"))
    from collab_intel.harness import episode,llm,sandbox,judges
    if not Path(episode.__file__).resolve().is_relative_to(path.resolve()):
        raise RuntimeError("Imported CI is not the pinned checkout")
    return episode,llm,sandbox,judges


def execute(tasks,*,run_id,max_balance_drop,max_tokens=None,root=ROOT,concurrency=8,max_concurrency=24,
            docker_concurrency=4,show_progress=True):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}",run_id):
        raise ValueError("Invalid run ID")
    if len({(t.model,t.reasoning_effort) for t in tasks})!=1:
        raise ValueError("Use one evaluated model/effort per process")
    verify_checkout(root)
    image=image_id()
    frozen=preview(tasks,root)
    frozen["docker_image_id"]=image
    default,profiles=load_gateway_credentials(root)
    model,effort=tasks[0].model,tasks[0].reasoning_effort
    evaluated=profiles.get(model,default)
    billing=load_billing(root,default,evaluated_credentials=[evaluated])
    # Match Phase16 role models/efforts without borrowing its driver or scheduler.
    roles=json.loads((root/"phase14/data/phase14_manifest.json").read_text(encoding="utf-8-sig"))
    partner,judge=roles["partner_config"],roles["judge_config"]
    frozen["role_models"]={"partner":partner["model"],"judge":judge["model"],
                          "partner_effort":partner.get("reasoning_effort"),"judge_effort":judge.get("reasoning_effort")}
    skill=(root/"phase10/SKILL_UNIVERSAL.md").read_text(encoding="utf-8-sig").strip()
    run_dir=root/"phase17"/"runs"/run_id
    runtime={}

    def route(creds,actual,key_env,effort):
        return {"base_url":creds.base_url,"api_key_env":key_env,"model":actual,
                "extra":{"reasoning_effort":effort} if effort else {}}

    def prepare(directory):
        os.environ["SOCIALEXEC_EVAL_KEY"]=evaluated.api_key
        compat={model:route(evaluated,model,"SOCIALEXEC_EVAL_KEY",effort),
                "p17-partner":route(default,partner["model"],"SOCIALRSI_API_KEY",partner.get("reasoning_effort")),
                "p17-judge":route(default,judge["model"],"SOCIALRSI_API_KEY",judge.get("reasoning_effort"))}
        if os.environ.get("HARNESS_DRY_RUN"):
            raise ValueError("Unset HARNESS_DRY_RUN for scored experiments")
        configure_ci_env(credentials=default,usage_log=directory/"ci_usage.jsonl",
                         compat=compat,judge_alias="p17-judge",budget_usd=1)
        ep,llm,sb,judges=load_ci(root)
        if any(llm.OPENAI_COMPAT.get(k)!=v for k,v in compat.items()):
            raise RuntimeError("CI routes loaded too early; use a fresh Python process")
        if any(getattr(judges,k)!="p17-judge" for k in ("JUDGE_MODEL","SECOND_RATER","TIEBREAK_RATER")):
            raise RuntimeError("CI judge aliases initialized incorrectly")
        install(ep,llm,sb)
        runtime.update(ep=ep,sb=sb)

    def worker(task,scheduler):
        ep,sb=runtime["ep"],runtime["sb"]
        path=source_dir(root,task.path)
        meta,_=load_source(root,task.path)
        mode=ARM_MODES[task.arm]
        addendum="\n\n".join(x for x in (skill if task.arm in ("skill","notes","mirror_notes","exec","exec_manual","exec_auto") else "",
                                        interface_note(mode)) if x)
        attempt = ACTIVE_REQUEST.get()
        attempt_dir = run_dir/"attempts"/hashlib.sha256(task.record_key.encode()).hexdigest()[:24]/attempt.attempt_id
        def redact(value):
            if isinstance(value,dict):
                return {k:redact(v) for k,v in value.items()}
            if isinstance(value,(list,tuple)):
                return [redact(v) for v in value]
            if isinstance(value,str):
                for secret in (default.api_key,evaluated.api_key):
                    if secret:
                        value=value.replace(secret,"[REDACTED]")
            return value
        def trace_event(event):
            append_jsonl_atomic(attempt_dir/"private_events.jsonl", redact(event))
        def trace_ci(event):
            append_jsonl_atomic(attempt_dir/"ci_events.jsonl", redact(event))
        private=DualWorkspace(mode,image=image,semaphore=scheduler.docker_semaphore,event_sink=trace_event)
        native=NativeDockerRunner(image,semaphore=scheduler.docker_semaphore)
        scope=EpisodeScope(task.model,meta["id"],task.version,addendum,private,native,run_dir/"ci_usage.jsonl",event_sink=trace_ci)
        started=time.monotonic()
        out=run_dir/"transcripts"/task.arm/hashlib.sha256(task.record_key.encode()).hexdigest()[:24]
        transcript=None
        try:
            with episode_scope(scope,sb):
                try:
                    transcript=ep.run_episode(path,task.version,task.model,["p17-partner"],
                                              seed=task.seed,out_dir=None)
                finally:
                    if scope.native is not None:
                        scope.native.cleanup()
            if native.infrastructure_errors or private.infrastructure_errors:
                raise SandboxInfrastructureError("Docker infrastructure error: "+"; ".join(native.infrastructure_errors+private.infrastructure_errors)[:3000])
        except Exception as exc:
            save_snapshot(attempt_dir/"failure.json", redact({"record_key":task.record_key,"error":diagnostic_error(exc),
                "native_errors":native.infrastructure_errors,"private_errors":private.infrastructure_errors,
                "native_runs":native.runs,"private_events":private.events}))
            if transcript is not None:
                save_snapshot(attempt_dir/"official.json",redact(transcript))
            if getattr(exc,"nonretryable",False):
                raise
            if native.infrastructure_errors or private.infrastructure_errors:
                raise SandboxInfrastructureError("Docker infrastructure error: "+"; ".join(native.infrastructure_errors+private.infrastructure_errors)[:3000]) from exc
            status=getattr(exc,"status_code",None)
            kind=classify_failure(status,str(exc))
            if kind=="fatal":
                raise FatalQuotaOrAuthError(f"Gateway auth/quota failure (HTTP {status})") from exc
            if kind=="limit":
                headers=getattr(getattr(exc,"response",None),"headers",None)
                raise RateLimitSignal(f"Gateway rate limited (HTTP {status})",retry_after_s=retry_after_seconds(headers)) from exc
            raise
        score=transcript.get("score")
        if not isinstance(score,dict) or not isinstance(score.get("pass"),bool):
            raise RuntimeError("Missing official CI boolean score")
        save_snapshot(out/"official.json",transcript)
        save_snapshot(out/"private.json",{"events":private.events,"native_docker_runs":native.runs,
                       "private_files":{k:v.decode("utf-8","replace") for k,v in private.private.items()},
                       "imported_hashes":{k:hashlib.sha256(v).hexdigest() for k,v in private.imported.items()},
                       "pending_drafts":{k:{"base_sha256":v.base_sha256,"sha256":hashlib.sha256(v.data).hexdigest(),"bytes":len(v.data)} for k,v in private.staged.items()}})
        return {**asdict(task),"record_key":task.record_key,"error":None,
                "pass":score["pass"],"score_raw":score,"ended":transcript.get("ended"),
                "rounds_run":transcript.get("rounds_run"),"wall_clock_s":round(time.monotonic()-started,3),
                "private_tool_calls":sum(e["kind"]=="tool" for e in private.events),
                "native_import_reads":sum(e.get("native_read_calls",0) for e in private.events),
                "python_calls":sum(e["kind"]=="python" for e in private.events),
                "python_errors":sum(e["kind"]=="python" and not e.get("ok") for e in private.events),
                "sync_calls":sum(e["kind"]=="sync" for e in private.events),
                "staged_files":sum(e["kind"]=="stage" for e in private.events),
                "published_files":sum(e["kind"]=="publish" for e in private.events),
                "publish_conflicts":sum(e["kind"]=="publish_conflict" for e in private.events),
                "published_bytes":sum(e.get("bytes",0) for e in private.events if e["kind"]=="publish"),
                "native_publish_edits":sum(e.get("native_edit_calls",0) for e in private.events),
                "inline_python_chars":sum(e.get("inline_chars",0) for e in private.events),
                "transcript_path":str((out/"official.json").relative_to(root)),
                "private_trace_path":str((out/"private.json").relative_to(root))}

    return execute_batch(tasks=tasks,run_dir=run_dir,frozen=frozen,prepare=prepare,worker=worker,
               prices=load_prices(root),billing_provider=billing,max_balance_drop=max_balance_drop,max_tokens=max_tokens,initial_concurrency=concurrency,
               max_concurrency=max_concurrency,docker_concurrency=docker_concurrency,
               show_progress=show_progress,
               secrets=(default.api_key,evaluated.api_key))


def summary(run_dir):
    run_dir=Path(run_dir)
    rows={}
    for row in read_jsonl(run_dir/"episodes.jsonl"):
        if row.get("error") is None:
            rows[row["record_key"]]=row
    passed_gates={(r["model"],r["reasoning_effort"],r["path"]) for r in rows.values()
                  if r["arm"]=="solo" and r["pass"]}
    groups={}
    for r in rows.values():
        label="/".join((r["dimension"],r["arm"]))
        g=groups.setdefault(label,dict(completed=0,passed=0,gate_eligible=0,gate_passed=0,
                     python_calls=0,python_errors=0,sync_calls=0,native_import_reads=0,inline_python_chars=0,
                     staged_files=0,published_files=0,publish_conflicts=0,published_bytes=0,native_publish_edits=0))
        g["completed"]+=1
        g["passed"]+=int(r["pass"])
        if r["arm"]!="solo" and (r["model"],r["reasoning_effort"],r["gate_path"]) in passed_gates:
            g["gate_eligible"]+=1
            g["gate_passed"]+=int(r["pass"])
        for k in ("python_calls","python_errors","sync_calls","native_import_reads","inline_python_chars",
                  "staged_files","published_files","publish_conflicts","published_bytes","native_publish_edits"):
            g[k]+=r.get(k,0)
    from socialrsi.runtime.accounting import usage_report
    return {"completed":len(rows),"by_dimension_arm":groups,"usage":usage_report(run_dir),
            "note":"Gate-conditioned scores use only completed, passed official solo gates; raw scores include all completed runs."}
