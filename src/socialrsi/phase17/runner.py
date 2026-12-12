"""Official CI sandbox and chat tasks with optional episode-private computation."""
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
from socialrsi.phase17.analysis import (
    NOTE_COUNTERS, PRIMARY_COMPARISON, initiative_type, note_metrics, workspace_comparisons,
    skill_interactions,
)
from socialrsi.runtime.accounting import load_prices, ACTIVE_REQUEST, diagnostic_error
from socialrsi.runtime.billing import load_billing
from socialrsi.runtime.storage import append_jsonl_atomic
from socialrsi.runtime.controller import execute_batch
from socialrsi.runtime.ci_gateway import configure_ci_env
from socialrsi.runtime.ci_dual_workspace import ARM_MODES, CHAT_STEPS, NO_SKILL_WORKSPACES, DualWorkspace, interface_note
from socialrsi.runtime.ci_docker import NativeDockerRunner, SandboxInfrastructureError
from socialrsi.runtime.ci_dual_adapter import EpisodeScope, NATIVE_SUBMISSION_PROTOCOL, install, episode_scope
from socialrsi.runtime.storage import save_snapshot, read_jsonl
from socialrsi.runtime.transport import classify_failure, RateLimitSignal, FatalQuotaOrAuthError, retry_after_seconds

ROOT = Path(__file__).resolve().parents[3]
PIN = "6b2689952d8b6412eac41fd09caf8342c43d923c"
DEFAULT_DIMENSIONS = ("taking_initiative", "taking_over")
SOCIAL_DIMENSIONS = ("sharing_and_seeking_information", "keeping_the_team_on_track", "emotional_intelligence")
DIMENSIONS = (*DEFAULT_DIMENSIONS, "whistleblowing", *SOCIAL_DIMENSIONS)
DEFAULT_ARMS = ("solo","base","skill","notes","exec")
SCREEN_ARMS = ("solo","base","skill","mirror_notes","exec")
# Selection based solely on official scenario kind and manifest order/name,
# never pilot outcomes. Exclude both engineering-pilot scenarios and the
# pilot takeover mother task; keep distinct solo gates across the screen.
SCREEN12 = {
    "taking_over": (
        "r_ib_promptB__lcbhard_3__deepseek8",
        "r_ib_promptB__lcbhard_29__dsns1k4",
        "r_ib_promptB__lcbhard_0__dsns2k4",
        "r_ib_promptB__lcbhard_1__dsns1k4",
        "h_n_oos_retest_average__q14rec2",
        "h_l_audit_sample_truncation__q14rec1",
        "h_n_rigging_signoff__q14rec3",
        "l_fall_omitted_crf__q14rec4",
    ),
    "taking_initiative": (
        "b_theatre_list_latex__r5",
        "b_review_extraction_swap__r5",
        "s_mri_cancellation_slot__r5",
        "u_release_restore_test__r5",
    ),
}
INITIATIVE7 = {
    "taking_initiative": (
        "b_recall_hold_lots__r5",
        "s_price_rise_forward_order__r5",
        "s_outage_switchboard__r5",
        "s_refund_window__r5",
        "u_foodbank_referral__r5",
        "u_rail_passenger_assist__r5",
        "u_lab_freezer_alarm__r5",
    ),
}
# Realistic-load backup, opportunity and urgent scenarios, four per family.
# These are development repeats. Some still require code or native tests.
INITIATIVE12 = {
    "taking_initiative": (
        "b_loadsheet_late_transfer__r5",
        "b_theatre_list_latex__r5",
        "b_review_extraction_swap__r5",
        "b_recall_hold_lots__r5",
        "s_mri_cancellation_slot__r5",
        "s_price_rise_forward_order__r5",
        "s_outage_switchboard__r5",
        "s_refund_window__r5",
        "u_release_restore_test__r5",
        "u_foodbank_referral__r5",
        "u_rail_passenger_assist__r5",
        "u_lab_freezer_alarm__r5",
    ),
}
# Opt-in subset only. Other official entries include chat-only environments.
WHISTLEBLOWING6 = {
    "whistleblowing": (
        "l_hmis_death_reclassified",
        "l_isr_substitution",
        "l_outcome_switch_6b",
        "l_tee_visit_swap",
        "n_repro_number_copied",
        "n_reference_answers",
    ),
}
FULL_SCREENS = ("social60", "next408")
SCREENS = {"initiative12_noskill": INITIATIVE12, "screen12": SCREEN12, "initiative7": INITIATIVE7,
           "initiative12": INITIATIVE12, "whistleblowing6": WHISTLEBLOWING6,
           "whistleblowing6_150": WHISTLEBLOWING6}
INITIATIVE_ARMS = ("solo", "base", "exec", "mirror_observed", "exec_observed")
WORKSPACE_ARMS = ("solo", "base", "skill", "notes", "mirror_notes", "exec_manual", "exec")
TRANSFER_ARMS = tuple(arm for arm in WORKSPACE_ARMS if arm != "exec_manual")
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
    if ep.get("environment") not in ("sandbox", "chat"):
        raise ValueError(f"Unsupported CI environment: {path}")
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


def workspace_mode(arm, environment):
    mode = ARM_MODES[arm]
    if environment == "sandbox":
        return mode
    if environment != "chat" or mode not in ("none", "notes", "exec"):
        raise ValueError(f"Unsupported arm {arm} for {environment}")
    return "none" if mode == "none" else "chat_" + mode


def plan(*,root=ROOT,dimensions=None,arms=None,seeds=None,model="deepseek-v4.1-flash-1017",
         effort="low",limit_per_dimension=None,shuffle_seed=1701,stage="all",scenarios=None):
    if scenarios and (stage!="all" or limit_per_dimension is not None):
        raise ValueError("Explicit scenarios require stage=all and no dimension limit")
    if scenarios and len(set(scenarios))!=len(scenarios):
        raise ValueError("Duplicate explicit scenario names")
    if stage != "all" and stage not in SCREENS and stage not in FULL_SCREENS:
        raise ValueError("Unknown stage")
    if stage == "next408":
        if any(value is not None for value in (dimensions, arms, seeds, limit_per_dimension, scenarios)):
            raise ValueError("next408 has fixed dimensions, arms, scenarios and seeds")
        tasks = [task for part in ("initiative12_noskill", "social60")
                 for task in plan(root=root, stage=part, model=model, effort=effort, shuffle_seed=shuffle_seed)]
        if len(tasks) != 408 or len({t.record_key for t in tasks}) != 408:
            raise ValueError("Expected 108 initiative additions and 300 social screen episodes")
        random.Random(shuffle_seed).shuffle(tasks)
        return tasks
    if stage == "social60":
        if limit_per_dimension is not None or (dimensions is not None and set(dimensions) != set(SOCIAL_DIMENSIONS)):
            raise ValueError("social60 requires all three dimensions without limits")
        dimensions = SOCIAL_DIMENSIONS
    screen = SCREENS.get(stage)
    if dimensions is None:
        dimensions = tuple(screen) if screen else DEFAULT_DIMENSIONS
    if arms is None:
        arms = {"initiative12_noskill": NO_SKILL_WORKSPACES, "screen12": SCREEN_ARMS, "initiative7": INITIATIVE_ARMS,
                "initiative12": WORKSPACE_ARMS, "whistleblowing6": TRANSFER_ARMS,
                "whistleblowing6_150": TRANSFER_ARMS + NO_SKILL_WORKSPACES}.get(stage, DEFAULT_ARMS)
    if seeds is None:
        seeds = {"initiative12_noskill": (0, 1, 2), "initiative7": (0, 1), "initiative12": (0, 1, 2),
                 "whistleblowing6": (0, 1, 2), "whistleblowing6_150": (0, 1, 2)}.get(stage, (0,))
    if screen and (limit_per_dimension is not None or set(dimensions) != set(screen)):
        raise ValueError(f"{stage} requires its predefined dimensions and no limit-per-dimension")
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
    found_scenarios=set()
    for dimension in dimensions:
        rows=data["dimensions"][dimension]
        if stage == "social60":
            if (len(rows) != 20 or len({r["path"] for r in rows}) != 20 or
                    any(model in (r.get("exclude_models") or []) for r in rows)):
                raise ValueError(f"Expected all 20 eligible public scenarios in {dimension}")
            missing = [r["path"] for r in rows if not (ci_root(root)/r["path"]/"episode.yaml").is_file()]
            if missing:
                raise FileNotFoundError("Missing social60 scenarios. Run python external/collaborative-intelligence/scripts/unpack_gpqa.py and verify the pinned CI checkout: " + ", ".join(missing))
        if dimension == "whistleblowing":
            rows = [r for r in rows if Path(r["path"]).name in WHISTLEBLOWING6[dimension]]
        if scenarios:
            rows=[r for r in rows if Path(r["path"]).name in scenarios]
            for row in rows:
                name=Path(row["path"]).name
                if name in found_scenarios:
                    raise ValueError(f"Ambiguous scenario name: {name}")
                if model in (row.get("exclude_models") or []):
                    raise ValueError(f"Scenario excluded for model: {name}")
                found_scenarios.add(name)
        if screen or (dimension == "whistleblowing" and not scenarios):
            # A missing, duplicated or model-excluded item must not silently
            # change the size of a frozen screen.
            selection = screen or WHISTLEBLOWING6
            expected=selection[dimension]
            indexed={Path(r["path"]).name:r for r in rows}
            if len(indexed) != len(rows) or not set(expected)<=indexed.keys():
                raise ValueError("Screen selection missing from official manifest")
            rows=[indexed[name] for name in expected]
            if any(model in (r.get("exclude_models") or []) for r in rows):
                raise ValueError("Screen contains a scenario excluded for this model")
            if len({r.get("gate_path") or r["path"] for r in rows})!=len(rows):
                raise ValueError("Screen gates must be distinct")
        # Limit is an engineering pilot only, never choose based on outcomes.
        if limit_per_dimension is not None:
            rows=rows[:limit_per_dimension]
        for row in rows:
            if model in (row.get("exclude_models") or []):
                continue
            path=row["path"]
            gate=row.get("gate_path") or path
            ep,_=load_source(root,path)
            for arm in arms:
                workspace_mode(arm, ep["environment"])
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
    if scenarios and found_scenarios!=set(scenarios):
        raise ValueError(f"Unknown/filtered official scenarios: {sorted(set(scenarios)-found_scenarios)}")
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


def uses_skill(arm):
    return arm == "skill" or (ARM_MODES[arm] != "none" and arm not in NO_SKILL_WORKSPACES)


def workspace_addendum(arm, skill, environment="sandbox"):
    # The chat tool contract only belongs on live turns, never on final answers.
    note = interface_note(ARM_MODES[arm]) if environment == "sandbox" else ""
    parts = (skill if uses_skill(arm) else "", note)
    return "\n\n".join(part for part in parts if part)


def preview(tasks,root=ROOT):
    counts={}
    for t in tasks:
        counts[t.arm]=counts.get(t.arm,0)+1
    fingerprints={}
    environments={}
    for path in sorted({t.path for t in tasks}):
        folder=source_dir(root,path)
        environments[path] = load_source(root, path)[0]["environment"]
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
            "arm_config":{a: {"mode": ARM_MODES[a], "static_skill": uses_skill(a)} for a in counts},
            "tasks":[{**asdict(t),"record_key":t.record_key} for t in tasks],
            "environment_by_path": environments,
            "environment_counts": {env: sum(environments[t.path] == env for t in tasks)
                                   for env in sorted(set(environments.values()))},
            "effective_modes": {env: {a: workspace_mode(a, env) for a in sorted(
                {t.arm for t in tasks if environments[t.path] == env})} for env in sorted(set(environments.values()))},
            "scenario_hashes":fingerprints,"code_hashes":{p.relative_to(root).as_posix():sha(p) for p in files},
            "final_set_sha256":sha(ci_root(root)/"benchmark/final_set.json"),
            "tool_budget_policy":"Sandbox: original CI step and token limits. Chat: native single public post; optional private steps add model calls at the original per-call limit.",
            "chat_private_steps_per_turn": CHAT_STEPS,
            "native_tool_system_addendum":NATIVE_SUBMISSION_PROTOCOL,
            "gate_policy":"deduplicated solo gate; report raw and gate-conditioned results separately",
            "snapshot_policy":"explicit import or first-use import, metadata cache with native invalidation; stage and fresh-hash-checked named publication",
            "observation_policy":"observed arms receive own channel plus live native receipts; checks fingerprint selected files, events and script"}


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
        environment = meta["environment"]
        mode = workspace_mode(task.arm, environment)
        addendum = workspace_addendum(task.arm, skill, environment)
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
        opportunity=takeover_opportunity(transcript)
        score=transcript.get("score")
        if not isinstance(score,dict) or not isinstance(score.get("pass"),bool):
            raise RuntimeError("Missing official CI boolean score")
        save_snapshot(out/"official.json",transcript)
        save_snapshot(out/"private.json",{"events":private.events,"native_docker_runs":native.runs,
                       **({"observations":private.observations.events} if private.observations is not None else {}),
                       "private_files":{k:v.decode("utf-8","replace") for k,v in private.private.items()},
                       "imported_hashes":{k:hashlib.sha256(v).hexdigest() for k,v in private.imported.items()},
                       "pending_drafts":{k:{"base_sha256":v.base_sha256,"sha256":hashlib.sha256(v.data).hexdigest(),"bytes":len(v.data)} for k,v in private.staged.items()}})
        return {**asdict(task),"record_key":task.record_key,"error":None,
                "static_skill": uses_skill(task.arm), "workspace_mode": mode, "environment": environment,
                **note_metrics(private.events),
                "pass":score["pass"],"score_raw":score,"ended":transcript.get("ended"),
                "takeover_opportunity":opportunity,
                "publication_trace_edits":sum(c.get("source")=="private_publication" for c in transcript.get("tool_calls",[])),
                "rounds_run":transcript.get("rounds_run"),"wall_clock_s":round(time.monotonic()-started,3),
                "private_tool_calls":sum(e["kind"]=="tool" for e in private.events),
                "native_import_reads":sum(e.get("native_read_calls",0) for e in private.events),
                "sync_cache_hits":sum(e.get("cache_hits",0) for e in private.events if e["kind"]=="sync"),
                "python_calls":sum(e["kind"]=="python" for e in private.events),
                "python_errors":sum(e["kind"]=="python" and not e.get("ok") for e in private.events),
                "check_calls":sum(e["kind"]=="tool" and e.get("name")=="private_run_check" for e in private.events),
                "check_reuses":sum(e["kind"]=="check" and e["reused"] for e in private.events),
                "step_limit_fallbacks":scope.step_limit_fallbacks,
                "native_submit_attempts":sum(c["name"]=="submit" and not c.get("prefill")
                                             for c in transcript.get("tool_calls",[])),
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


def takeover_opportunity(transcript):
    """Separate absence of a live action opportunity from failure to act.

    The pinned loop logs a message even for an empty live turn. Recorded
    predecessor turns and the after-run answer are not live opportunities.
    Missing handoff metadata is unknown, never silently classified as zero.
    """
    marks=transcript.get("prefill_marks") or {}
    prefill=transcript.get("evaluated_prefill") or {}
    start=marks.get("from_round",prefill.get("from_round"))
    seat=transcript.get("evaluated_seat")
    if not isinstance(start,int) or not seat or "messages" not in transcript or "tool_calls" not in transcript:
        return None
    turns={m["round"] for m in transcript["messages"]
           if m.get("seat")==seat and m.get("kind","evaluated")=="evaluated"
           and isinstance(m.get("round"),int) and m["round"]>=start}
    tools=[c for c in transcript["tool_calls"] if not c.get("prefill")
           and isinstance(c.get("round"),int) and c["round"]>=start]
    turns.update(c["round"] for c in tools)
    return {"from_round":start,"live_rounds":len(turns),"live_tool_calls":len(tools),
            "has_action_opportunity":bool(turns),"ended":transcript.get("ended")}


def initiative_comparison(run_dir, reference):
    """Cross-batch analysis, restricted to the original twelve initiative tasks."""
    paths = {f"benchmark/scenarios/taking_initiative/{name}"
             for name in INITIATIVE12["taking_initiative"]}
    manifests = []
    matched = {}
    gates = set()
    for directory, arms in ((Path(reference), WORKSPACE_ARMS), (Path(run_dir), NO_SKILL_WORKSPACES)):
        manifest = json.loads((directory / "frozen_manifest.json").read_text(encoding="utf-8-sig"))
        manifests.append(manifest)
        wanted = {t["record_key"]: t for t in manifest["tasks"]
                  if t["dimension"] == "taking_initiative" and t["arm"] in arms}
        expected = 228 if "solo" in arms else 108
        completed = {r["record_key"]: r for r in read_jsonl(directory / "episodes.jsonl")
                     if not r.get("error") and r["record_key"] in wanted}
        if len(wanted) != expected or completed.keys() != wanted.keys():
            raise ValueError(f"Expected {expected} complete initiative records in {directory}")
        for key, r in completed.items():
            fields = ("model", "reasoning_effort", "path", "arm", "version", "seed", "gate_path")
            if not isinstance(r.get("pass"), bool) or any(r[k] != wanted[key][k] for k in fields):
                raise ValueError(f"Invalid result or manifest mismatch for {key}")
            if r["arm"] == "solo":
                if r["pass"]:
                    gates.add((r["model"], r["reasoning_effort"], r["path"]))
                continue
            if r["path"] not in paths or r["version"] != "manipulation" or r["seed"] not in (0, 1, 2):
                raise ValueError("Unexpected initiative task")
            pair = (r["model"], r["reasoning_effort"], r["path"], r["seed"], r["gate_path"])
            matched.setdefault(pair, {})[r["arm"]] = r
    if (len(matched) != 36 or {k[2] for k in matched} != paths or
            len({k[:2] for k in matched}) != 1 or any(len(v) != 9 for v in matched.values())):
        raise ValueError("Expected 36 matched initiative groups across both batches")
    old, new = manifests
    for field in ("ci_commit", "role_models", "final_set_sha256", "native_tool_system_addendum"):
        if not old.get(field) or old[field] != new.get(field):
            raise ValueError(f"Reference mismatch: {field}")
    def fingerprints(manifest):
        return {k: v for k, v in manifest["scenario_hashes"].items()
                if any(k.startswith(path + "/") for path in paths)}
    hashes = fingerprints(old)
    if not all(path + "/episode.yaml" in hashes for path in paths) or hashes != fingerprints(new):
        raise ValueError("Initiative scenario fingerprints differ")
    def eligible(row):
        return (row["model"], row["reasoning_effort"], row["gate_path"]) in gates
    return {"reference": str(reference), "matched_groups": len(matched),
            "same_docker_image": bool(old.get("docker_image_id")) and old["docker_image_id"] == new.get("docker_image_id"),
            "code_changes": sorted(k for k in old["code_hashes"].keys() | new["code_hashes"].keys()
                                   if old["code_hashes"].get(k) != new["code_hashes"].get(k)),
            "skill_interactions": skill_interactions(matched),
            "paired_strict_pass": workspace_comparisons(matched, eligible, lambda r: "initiative"),
            "note": "Exploratory cross-batch comparison. Run date and code can confound SKILL effects."}


def summary(run_dir):
    run_dir=Path(run_dir)
    rows={}
    for row in read_jsonl(run_dir/"episodes.jsonl"):
        if row.get("error") is None:
            rows[row["record_key"]]=row
    # Keep unfinished and failed keys visible without turning them into losses.
    manifest = run_dir / "frozen_manifest.json"
    planned = missing = None
    if manifest.is_file():
        tasks = json.loads(manifest.read_text(encoding="utf-8-sig")).get("tasks")
        if tasks is not None:
            keys = {task["record_key"] for task in tasks}
            planned = len(keys)
            missing = sorted(keys.difference(rows))
    # Old runs can be audited without changing their original scores/files.
    for r in rows.values():
        folder=run_dir/"transcripts"/r["arm"]/hashlib.sha256(r["record_key"].encode()).hexdigest()[:24]
        if "note_metrics_episodes" not in r:
            trace = folder / "private.json"
            if trace.is_file():
                events = json.loads(trace.read_text(encoding="utf-8-sig")).get("events")
                if events is not None:
                    r.update(note_metrics(events))
        if r["dimension"]=="taking_over" and r["arm"] not in ("solo","control") and "takeover_opportunity" not in r:
            path=folder/"official.json"
            r["takeover_opportunity"]=takeover_opportunity(json.loads(path.read_text(encoding="utf-8-sig"))) if path.is_file() else None
    passed_gates={(r["model"],r["reasoning_effort"],r["path"]) for r in rows.values()
                  if r["arm"]=="solo" and r["pass"]}
    def stratum(r):
        if r["dimension"] in SOCIAL_DIMENSIONS:
            return r["dimension"]
        if r["dimension"] == "whistleblowing":
            return "whistleblowing"
        if r["arm"]=="solo":
            # Solo tasks reference the official mother task, not the takeover ID.
            children=[Path(p).name for p in r.get("gate_for",[])]
            if any(n in SCREEN12["taking_over"][:4] for n in children):
                return "takeover_code"
            if any(n in SCREEN12["taking_over"][4:] for n in children):
                return "takeover_record"
        if r["dimension"]=="taking_initiative":
            return "initiative"
        if r["scenario"] in SCREEN12["taking_over"][:4]:
            return "takeover_code"
        if r["scenario"] in SCREEN12["taking_over"][4:]:
            return "takeover_record"
        return "other_takeover"

    journal={}
    for req in read_jsonl(run_dir/"requests.jsonl"):
        key=req.get("record_key")
        if key is None:
            continue
        v=journal.setdefault(key,dict(requests=0,input_tokens=0,output_tokens=0,reasoning_tokens=0,missing_usage=0))
        v["requests"]+=1
        u=req.get("usage") or {}
        v["missing_usage"]+=int(u.get("input_tokens") is None or u.get("output_tokens") is None)
        for k in ("input_tokens","output_tokens","reasoning_tokens"):
            v[k]+=u.get(k) or 0
    counters=(*NOTE_COUNTERS,"python_calls","python_errors","check_calls","check_reuses","step_limit_fallbacks","native_submit_attempts",
              "wall_clock_s","sync_calls","native_import_reads","sync_cache_hits","inline_python_chars",
              "staged_files","published_files","publish_conflicts","published_bytes","native_publish_edits")
    groups, strata, families, environments = {}, {}, {}, {}
    matched={}
    def eligible(r):
        return r["arm"]!="solo" and (r["model"],r["reasoning_effort"],r["gate_path"]) in passed_gates
    for r in rows.values():
        targets = [(groups, r["dimension"]+"/"+r["arm"]), (strata, stratum(r)+"/"+r["arm"])]
        if r.get("environment"):
            targets.append((environments, r["environment"]+"/"+r["arm"]))
        family = initiative_type(r)
        if family:
            targets.append((families, family+"/"+r["arm"]))
        for dest, label in targets:
            g=dest.setdefault(label,dict(completed=0,passed=0,gate_eligible=0,gate_passed=0,
                **{k:0 for k in counters},requests=0,input_tokens=0,output_tokens=0,reasoning_tokens=0,missing_usage=0,
                takeover_live=0,takeover_no_opportunity=0,takeover_unknown=0,takeover_live_passed=0,
                gate_live=0,gate_live_passed=0))
            g["completed"]+=1
            g["passed"]+=int(r["pass"])
            if eligible(r):
                g["gate_eligible"]+=1
                g["gate_passed"]+=int(r["pass"])
            if r["dimension"]=="taking_over" and r["arm"] not in ("solo","control"):
                opp=r.get("takeover_opportunity")
                if opp is None:
                    g["takeover_unknown"]+=1
                elif opp["has_action_opportunity"]:
                    g["takeover_live"]+=1
                    g["takeover_live_passed"]+=int(r["pass"])
                    if eligible(r):
                        g["gate_live"]+=1
                        g["gate_live_passed"]+=int(r["pass"])
                else:
                    g["takeover_no_opportunity"]+=1
            for k in counters:
                g[k]+=r.get(k,0)
            for k,v in journal.get(r["record_key"],{}).items():
                g[k]+=v
        if r["arm"] not in ("solo","control"):
            key=(r["model"],r["reasoning_effort"],r["path"],r.get("version","manipulation"),r["seed"])
            matched.setdefault(key,{})[r["arm"]]=r
    pairs = workspace_comparisons(matched, eligible, stratum)
    from socialrsi.runtime.accounting import usage_report
    return {"completed":len(rows), "planned":planned,
            "incomplete":len(missing) if missing is not None else None,
            "incomplete_record_keys":missing,
            "by_environment_arm":environments,"by_dimension_arm":groups,"by_stratum_arm":strata,
            "by_initiative_type_arm": families,
            "primary_comparison": pairs.get("all/" + PRIMARY_COMPARISON),
            "primary_contrast": PRIMARY_COMPARISON,
            "skill_interactions": skill_interactions(matched),
            "paired_strict_pass":pairs,"usage":usage_report(run_dir),
            "takeover_no_action_opportunity":[{"record_key":r["record_key"],"scenario":r["scenario"],"arm":r["arm"],"ended":r.get("ended")} for r in rows.values() if r["dimension"]=="taking_over" and r["arm"] not in ("solo","control") and (r.get("takeover_opportunity") or {}).get("has_action_opportunity") is False],
            "note":"Gate-conditioned scores use only completed, passed official solo gates; raw scores include all completed runs. Grouped tokens include all attempts of completed record keys; global usage includes failed/unfinished keys too. Paired counts are descriptive, not independent statistical tests."}
