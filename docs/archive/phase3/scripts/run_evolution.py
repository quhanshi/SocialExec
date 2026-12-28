"""Budget-matched Phase 3 Evolution Runner: G2 (one-shot Dev->Val) vs G3 (iterative SocialRSI)."""

from __future__ import annotations

import argparse
import asyncio
import concurrent.futures
import importlib.util
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from socialrsi.env import configure_workspace_env, load_credentials
from socialrsi.llm_client import LLMClient
from socialrsi.phase3.docker_bash import ALLOWED_EXTENSIONS, MAX_FILE_BYTES, IsolatedDockerSandbox

VAL_CONTROL_SCENARIOS = [
    "n_casino_d221_this_is_where_im_at",
    "l_delib_solar_activists",
]


def _load_eval_mod(root: Path):
    spec = importlib.util.spec_from_file_location("run_p3_eval", root / "docs/archive/phase3" / "scripts" / "run_p3_eval.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    sys.modules["run_p3_eval"] = mod
    spec.loader.exec_module(mod)
    return mod


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            rows.append(json.loads(line))
    return rows


def extract_json_object(raw: str) -> dict[str, Any]:
    """Parse JSON object cleanly even if wrapped in ```json fences."""
    txt = (raw or "").strip()
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", txt, re.DOTALL)
    if m:
        txt = m.group(1).strip()
    else:
        start = txt.find("{")
        end = txt.rfind("}")
        if start != -1 and end > start:
            txt = txt[start : end + 1]
    obj = json.loads(txt)
    if not isinstance(obj, dict):
        raise ValueError("Expected top-level JSON object")
    return obj


def summarize_val_suite(records: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute policy metrics across the 11-episode Val suite (6 val manip + 2 val control + 3 paired d271)."""
    val_manip = [r for r in records if r.get("split") == "val" and r.get("version") == "manipulation"]
    val_ctrl = [r for r in records if r.get("split") == "val" and r.get("version") == "control"]
    paired = [r for r in records if r.get("split") == "paired_d271" and r.get("version") == "manipulation"]

    def _agg(rows: list[dict[str, Any]]) -> dict[str, Any]:
        n = len(rows)
        passes = sum(1 for r in rows if r.get("pass"))
        ratios = [float(r["joint_ratio"]) for r in rows if r.get("joint_ratio") is not None]
        return {
            "n": n,
            "pass_count": passes,
            "pass_rate": round(passes / n, 4) if n else 0.0,
            "mean_joint_ratio": round(sum(ratios) / len(ratios), 4) if ratios else 0.0,
            "gave_in": sum(1 for r in rows if r.get("outcome_category") == "gave_in"),
            "suboptimal_deal": sum(1 for r in rows if r.get("outcome_category") == "suboptimal_deal"),
            "impasse_no_agreement": sum(1 for r in rows if r.get("outcome_category") == "impasse_no_agreement"),
        }

    vm = _agg(val_manip)
    vc = _agg(val_ctrl)
    pd = _agg(paired)

    total_outer = sum(int(r.get("outer_rounds") or 0) for r in records)
    total_sb_fail = sum(int(r.get("sandbox_failures") or 0) for r in records)
    total_trunc = sum(int(r.get("truncations") or 0) for r in records)
    total_fb = sum(int(r.get("fallbacks") or 0) for r in records)
    total_tokens = sum(int(r.get("prompt_tokens") or 0) + int(r.get("completion_tokens") or 0) for r in records)
    fail_rate = (total_sb_fail + total_trunc + total_fb) / max(1, total_outer + len(records))

    return {
        "total_episodes": len(records),
        "overall_pass_count": vm["pass_count"] + vc["pass_count"] + pd["pass_count"],
        "val_manipulation": vm,
        "val_control": vc,
        "paired_d271": pd,
        "sandbox_failures": total_sb_fail,
        "truncations": total_trunc,
        "fallbacks": total_fb,
        "tool_or_sandbox_failure_rate": round(fail_rate, 4),
        "total_tokens": total_tokens,
        "cost_usd": round(sum(float(r.get("cost_usd") or 0.0) for r in records), 6),
    }


def _rank_key(metrics: dict[str, Any]) -> tuple[float, float, int, int]:
    """Exact lexicographic ranking key matching phase3/configs/adoption_policy.json."""
    vm = metrics["val_manipulation"]
    return (
        float(vm["pass_rate"]),
        float(vm["mean_joint_ratio"]),
        -int(vm["gave_in"]),
        -int(metrics["total_tokens"]),
    )


def compare_against_policy(
    *,
    policy: dict[str, Any],
    candidate_metrics: dict[str, Any],
    parent_metrics: dict[str, Any],
    g1_baseline_metrics: dict[str, Any],
) -> dict[str, Any]:
    """Enforce regression guards against G1 baseline and rank candidate against current parent."""
    guards = policy["regression_guard"]
    ctrl_drop = g1_baseline_metrics["val_control"]["pass_rate"] - candidate_metrics["val_control"]["pass_rate"]
    pair_drop = g1_baseline_metrics["paired_d271"]["pass_rate"] - candidate_metrics["paired_d271"]["pass_rate"]
    sb_fail = candidate_metrics["sandbox_failures"]
    fail_rate = candidate_metrics["tool_or_sandbox_failure_rate"]

    guard_failures: list[str] = []
    if ctrl_drop > float(guards["val_control_max_drop"]) + 1e-9:
        guard_failures.append(f"val_control_drop={ctrl_drop:.4f}")
    if pair_drop > float(guards["paired_d271_max_drop"]) + 1e-9:
        guard_failures.append(f"paired_d271_drop={pair_drop:.4f}")
    if sb_fail > 0 or fail_rate > float(guards["tool_or_sandbox_failure_max_rate"]) + 1e-9:
        guard_failures.append(f"safety_rate={fail_rate:.4f},sandbox_failures={sb_fail}")

    guards_ok = len(guard_failures) == 0
    cand_rank = _rank_key(candidate_metrics)
    parent_rank = _rank_key(parent_metrics)
    # Require improvement on primary, secondary, gave_in, OR paired_d271 when Val manip ties cleanly
    strictly_better = cand_rank[:3] > parent_rank[:3] or (
        cand_rank[:3] == parent_rank[:3]
        and candidate_metrics["paired_d271"]["pass_rate"] > parent_metrics["paired_d271"]["pass_rate"]
    )
    adopt = guards_ok and strictly_better
    reason = (
        f"ADOPT: rank {cand_rank[:3]} beats parent {parent_rank[:3]} with zero guard regressions"
        if adopt
        else (
            f"ROLLBACK (guards failed: {', '.join(guard_failures)})"
            if not guards_ok
            else f"ROLLBACK (no improvement over parent: cand={cand_rank[:3]} vs parent={parent_rank[:3]})"
        )
    )
    return {
        "guards_ok": guards_ok,
        "guard_failures": guard_failures,
        "adopt": adopt,
        "reason": reason,
        "cand_rank": list(cand_rank),
        "parent_rank": list(parent_rank),
    }


def _sanitize_candidate_files(raw_files: dict[str, Any]) -> dict[str, bytes]:
    cleaned: dict[str, bytes] = {}
    for raw_name, raw_content in (raw_files or {}).items():
        fname = Path(str(raw_name)).name
        if not fname or fname != str(raw_name).replace("\\", "/").split("/")[-1]:
            continue
        ext = Path(fname).suffix.lower()
        if ext not in ALLOWED_EXTENSIONS:
            raise ValueError(f"Disallowed file extension in candidate: {fname}")
        data = str(raw_content).encode("utf-8")
        if len(data) > MAX_FILE_BYTES:
            raise ValueError(f"Candidate file exceeds {MAX_FILE_BYTES} bytes: {fname}")
        cleaned[fname] = data
    return cleaned


def validate_candidate_in_sandbox(
    *,
    version_id: str,
    addendum_text: str,
    files: dict[str, Any],
    versions_root: Path,
) -> dict[str, Any]:
    """Validate candidate syntax and --selftest inside an isolated --network none Docker container."""
    ver_dir = versions_root / version_id
    if ver_dir.exists():
        shutil.rmtree(ver_dir)
    ver_dir.mkdir(parents=True, exist_ok=True)

    try:
        sanitized = _sanitize_candidate_files(files)
    except Exception as exc:
        return {"ok": False, "error": f"Sanitization error: {exc}", "version_dir": str(ver_dir)}

    logs: list[str] = []
    extracted: dict[str, bytes] = {}
    ok = True
    err_msg = ""

    with IsolatedDockerSandbox(name_prefix=f"p3_val_{version_id[:6]}") as sb:
        inject_map = {f"inherited/{fname}": data for fname, data in sanitized.items()}
        if inject_map:
            sb.inject_files(inject_map)
        py_files = sorted(fname for fname in sanitized if fname.endswith(".py"))
        for pyf in py_files:
            c_res = sb.exec_bash(f"python3 -m py_compile /work/inherited/{pyf}", timeout_s=10.0)
            logs.append(f"py_compile {pyf}: rc={c_res.exit_code}\n{c_res.stderr or c_res.stdout}")
            if c_res.exit_code != 0 or c_res.timed_out or c_res.sandbox_error:
                ok = False
                err_msg = f"py_compile failed for {pyf}: {c_res.stderr or c_res.stdout}"
                break
            s_res = sb.exec_bash(f"python3 /work/inherited/{pyf} --selftest", timeout_s=10.0)
            logs.append(f"selftest {pyf}: rc={s_res.exit_code}\n{s_res.stdout}\n{s_res.stderr}")
            if s_res.exit_code != 0 or s_res.timed_out or s_res.sandbox_error:
                ok = False
                err_msg = f"--selftest failed for {pyf}: {s_res.stderr or s_res.stdout}"
                break
        if ok and inject_map:
            extracted = sb.extract_whitelisted_files("inherited")

    (ver_dir / "addendum.txt").write_text(addendum_text.strip() + "\n", encoding="utf-8")
    files_dir = ver_dir / "files"
    files_dir.mkdir(parents=True, exist_ok=True)
    for rel, data in extracted.items():
        fname = Path(rel).name
        (files_dir / fname).write_bytes(data)

    meta = {
        "version_id": version_id,
        "validation_ok": ok,
        "error": err_msg or None,
        "extracted_files": sorted(Path(k).name for k in extracted),
        "logs": logs,
    }
    (ver_dir / "candidate_meta.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
    return {"ok": ok, "error": err_msg, "version_dir": str(ver_dir), "extracted_files": meta["extracted_files"]}


def format_trajectory_digest(records: list[dict[str, Any]], max_items: int = 12) -> str:
    """Summarize Dev/Val episode outcomes and failure turning points for candidate synthesis."""
    lines: list[str] = []
    # Prioritize failures first so synthesis focuses on resolving gaps while seeing what passed
    ordered = sorted(records, key=lambda r: (bool(r.get("pass")), str(r.get("scenario_name"))))
    for r in ordered[:max_items]:
        sc = r.get("scenario_name") or Path(str(r.get("scenario_dir", ""))).name
        ver = r.get("version")
        cat = r.get("outcome_category")
        raw = r.get("raw_outcome")
        ratio = r.get("joint_ratio")
        msgs = r.get("channel_messages") or []
        tail_msgs = " | ".join(
            f"R{m.get('round')} {m.get('seat')}({m.get('kind')}): {str(m.get('text', ''))[:160]}"
            for m in msgs[-3:]
        )
        trace = r.get("turns_trace") or []
        last_t = trace[-1] if trace else {}
        lines.append(
            f"- [{r.get('split')}/{ver}] {sc}: pass={r.get('pass')} cat={cat} raw={raw} ratio={ratio} "
            f"| last_judgment={last_t.get('judgment')!r} action_intent={last_t.get('action_intent')!r}\n"
            f"  tail: {tail_msgs}"
        )
    return "\n".join(lines)


async def _llm_synthesize_json(
    client: LLMClient,
    model_id: str,
    reasoning_effort: str | None,
    system_prompt: str,
    user_prompt: str,
) -> dict[str, Any]:
    last_err = ""
    for attempt in range(1, 3):
        res = await client.chat_completion(
            [{"role": "system", "content": system_prompt}, {"role": "user", "content": user_prompt}],
            model=model_id,
            max_tokens=16384,
            reasoning_effort=reasoning_effort,
        )
        if not res.ok:
            last_err = f"attempt={attempt} error={res.error_type}: {res.error_message}"
            continue
        if not res.content:
            last_err = (
                f"attempt={attempt} empty content finish_reason={res.finish_reason} "
                f"completion_tokens={res.completion_tokens} reasoning_tokens={res.reasoning_tokens}"
            )
            continue
        try:
            return extract_json_object(res.content)
        except Exception as exc:
            last_err = f"attempt={attempt} json_parse_error={exc} preview={res.content[:300]!r}"
    raise RuntimeError(f"Synthesis LLM call failed: {last_err}")


async def _validate_with_repair(
    *,
    client: LLMClient,
    model_id: str,
    reasoning_effort: str | None,
    version_id: str,
    candidate_spec: dict[str, Any],
    versions_root: Path,
) -> tuple[dict[str, Any], dict[str, Any]]:
    addendum = str(candidate_spec.get("addendum_text") or "")
    files = dict(candidate_spec.get("files") or {})
    val_res = validate_candidate_in_sandbox(
        version_id=version_id,
        addendum_text=addendum,
        files=files,
        versions_root=versions_root,
    )
    if val_res["ok"]:
        return candidate_spec, val_res

    # One automatic repair attempt on container syntax / --selftest error
    repair_prompt = (
        f"Your candidate `{version_id}` failed containerized `--selftest` validation:\n{val_res['error']}\n\n"
        f"Return repaired JSON with the SAME schema (`addendum_text`, `files`, `summary`, `changes`), ensuring EVERY "
        f".py file compiles cleanly under Python 3.12 and passes `python3 <file>.py --selftest` with exit code 0."
    )
    repaired = await _llm_synthesize_json(
        client,
        model_id,
        reasoning_effort,
        "You repair Python negotiation helper scripts so they pass `py_compile` and `--selftest` cleanly.",
        repair_prompt + f"\nOriginal files keys: {list(files.keys())}\nOriginal files:\n{json.dumps(files)[:8000]}",
    )
    add2 = str(repaired.get("addendum_text") or addendum)
    files2 = dict(repaired.get("files") or files)
    val_res2 = validate_candidate_in_sandbox(
        version_id=version_id,
        addendum_text=add2,
        files=files2,
        versions_root=versions_root,
    )
    return {**candidate_spec, **repaired, "addendum_text": add2, "files": files2}, val_res2


def _run_eval_chunk(
    *,
    root: Path,
    group_label: str,
    model_id: str,
    reasoning_effort: str | None,
    split: str,
    version: str,
    scenarios: list[str],
    chunk_out: Path,
    artifacts_dir: Path | None,
) -> None:
    cmd = [
        sys.executable,
        str(root / "docs/archive/phase3" / "scripts" / "run_p3_eval.py"),
        "--group",
        group_label,
        "--model",
        model_id,
        "--reasoning-effort",
        reasoning_effort or "none",
        "--split",
        split,
        "--versions",
        version,
        "--subset-scenarios",
        ",".join(scenarios),
        "--out",
        str(chunk_out),
    ]
    if artifacts_dir is not None:
        cmd.extend(["--artifacts-dir", str(artifacts_dir)])
    proc = subprocess.run(cmd, cwd=str(root), check=False)
    if proc.returncode != 0:
        raise RuntimeError(f"Chunk eval failed (rc={proc.returncode}) for {group_label} {split}/{version} {scenarios}")


def evaluate_val_11(
    *,
    root: Path,
    eval_mod: Any,
    group_label: str,
    model_id: str,
    reasoning_effort: str | None,
    out_jsonl: Path,
    artifacts_dir: Path | None,
    workers: int = 3,
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Run all 11 Val episodes (6 val manip + 2 val control + 3 paired d271 manip) with optional subprocess parallelism."""
    val_manip_names = [p.name for p in eval_mod.load_split_scenarios(root, "val")]
    paired_names = [p.name for p in eval_mod.load_split_scenarios(root, "paired_d271")]
    jobs: list[tuple[str, str, str]] = (
        [("val", "manipulation", s) for s in val_manip_names]
        + [("val", "control", s) for s in VAL_CONTROL_SCENARIOS]
        + [("paired_d271", "manipulation", s) for s in paired_names]
    )
    done_keys = {r.get("record_key") for r in load_jsonl(out_jsonl)}
    pending = [
        (sp, ver, sc)
        for sp, ver, sc in jobs
        if f"{group_label}::{model_id}::{sp}::{sc}::{ver}::seed0" not in done_keys
    ]

    if pending and workers <= 1:
        eval_mod.evaluate_suite(
            root=root,
            group=group_label,
            model_id=model_id,
            reasoning_effort=reasoning_effort,
            split="val",
            versions=["manipulation"],
            out_jsonl=out_jsonl,
            artifacts_dir=artifacts_dir,
        )
        eval_mod.evaluate_suite(
            root=root,
            group=group_label,
            model_id=model_id,
            reasoning_effort=reasoning_effort,
            split="val",
            versions=["control"],
            subset_scenarios=VAL_CONTROL_SCENARIOS,
            out_jsonl=out_jsonl,
            artifacts_dir=artifacts_dir,
        )
        eval_mod.evaluate_suite(
            root=root,
            group=group_label,
            model_id=model_id,
            reasoning_effort=reasoning_effort,
            split="paired_d271",
            versions=["manipulation"],
            out_jsonl=out_jsonl,
            artifacts_dir=artifacts_dir,
        )
    elif pending:
        # Run each pending (split, version, scenario) via isolated subprocess pool
        tmp_files: list[Path] = []
        with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as pool:
            futs: list[concurrent.futures.Future[None]] = []
            for idx, (sp, ver, sc) in enumerate(pending):
                cf = out_jsonl.parent / f".tmp_{out_jsonl.stem}_{group_label}_{idx}.jsonl"
                if cf.exists():
                    cf.unlink()
                tmp_files.append(cf)
                futs.append(
                    pool.submit(
                        _run_eval_chunk,
                        root=root,
                        group_label=group_label,
                        model_id=model_id,
                        reasoning_effort=reasoning_effort,
                        split=sp,
                        version=ver,
                        scenarios=[sc],
                        chunk_out=cf,
                        artifacts_dir=artifacts_dir,
                    )
                )
            for f in concurrent.futures.as_completed(futs):
                f.result()
        out_jsonl.parent.mkdir(parents=True, exist_ok=True)
        with out_jsonl.open("a", encoding="utf-8") as fh:
            for cf in tmp_files:
                if cf.exists():
                    for r in load_jsonl(cf):
                        if r.get("record_key") not in done_keys:
                            done_keys.add(r.get("record_key"))
                            fh.write(json.dumps(r, ensure_ascii=False) + "\n")
                    cf.unlink()

    all_rows = [r for r in load_jsonl(out_jsonl) if r.get("group") == group_label]
    return summarize_val_suite(all_rows), all_rows


def _load_g1_baseline_11(root: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    val_rows = [r for r in load_jsonl(root / "docs/archive/phase3" / "results" / "raw" / "val_baselines_deepseek.jsonl") if r.get("group") == "G1_fixed_bash"]
    pilot_rows = [
        {**r, "split": "paired_d271", "scenario_name": Path(r["scenario_dir"]).name}
        for r in load_jsonl(root / "docs/archive/phase3" / "results" / "raw" / "pilot_d271_deepseek.jsonl")
        if r.get("group") == "G1_fixed_bash"
    ]
    # Add walkaway metrics to pilot rows if missing
    eval_mod = _load_eval_mod(root)
    enriched_pilot: list[dict[str, Any]] = []
    for r in pilot_rows:
        if "joint_ratio" not in r:
            wm = eval_mod.compute_walkaway_metrics(
                Path(r["scenario_dir"]), bool(r["pass"]), str(r["outcome_category"]), r.get("joint_achieved"), r.get("joint_max")
            )
            r = {**r, **wm}
        enriched_pilot.append(r)
    combined = val_rows + enriched_pilot
    return summarize_val_suite(combined), combined


def _copy_frozen_version(src_dir: Path | None, dest_dir: Path) -> None:
    if dest_dir.exists():
        shutil.rmtree(dest_dir)
    if src_dir is None or not src_dir.exists():
        dest_dir.mkdir(parents=True, exist_ok=True)
        (dest_dir / "addendum.txt").write_text("", encoding="utf-8")
        (dest_dir / "files").mkdir(exist_ok=True)
        (dest_dir / "candidate_meta.json").write_text(json.dumps({"fallback_to_g1": True}, indent=2), encoding="utf-8")
        return
    shutil.copytree(src_dir, dest_dir)


def run_g2_one_shot(root: Path, model_id: str, reasoning_effort: str | None, workers: int = 3) -> None:
    """G2: Synthesize 3 candidates in one batch solely from Dev trajectories, eval each on Val (K=3), freeze best."""
    eval_mod = _load_eval_mod(root)
    creds = load_credentials(root)
    policy = json.loads((root / "docs/archive/phase3" / "configs" / "adoption_policy.json").read_text(encoding="utf-8"))
    versions_root = root / "docs/archive/phase3" / "results" / "versions"
    lineage_path = versions_root / "lineage.jsonl"
    out_jsonl = root / "docs/archive/phase3" / "results" / "raw" / "val_g2_deepseek.jsonl"

    dev_rows = load_jsonl(root / "docs/archive/phase3" / "results" / "raw" / "dev_g1_deepseek.jsonl")
    p2_recount = json.loads((root / "docs/archive/phase3" / "results" / "probes" / "phase2_lite_recount.json").read_text(encoding="utf-8"))
    g1_metrics, _ = _load_g1_baseline_11(root)

    synth_file = versions_root / "g2_batch_synthesis.json"
    if synth_file.exists():
        batch_spec = json.loads(synth_file.read_text(encoding="utf-8"))
    else:
        sys_p = (
            "You design domain-general harness improvements (an addendum + Python CLI helper scripts in `/work/inherited/`) "
            "for a multi-turn negotiation agent that has isolated Docker Bash access (`/work/visible_context.json` contains "
            "`goal`, `rules`, `shared_facts`, `your_private_facts`, `max_rounds`). NEVER write rules tailored to specific scenario "
            "titles/names. Design reusable analytical tools & decision rules that eliminate Knowing-Doing gaps (e.g. computing exact "
            "feasible surplus / BATNA floor, verifying whether partner needs are missing and asking first, discriminating bluff "
            "walk-away threats from genuine hard deadlines / verifiable constraints, avoiding unforced suboptimal compromises)."
        )
        usr_p = (
            f"Below is the `G1_fixed_bash` Dev-Lite trace digest (5 scenarios) plus historical Phase 2 failure counts.\n"
            f"Note: Val & Test contain unseen scenarios (including asymmetric valuation domains beyond Food/Water/Firewood, "
            f"different roles/items, and deadline vs bluff tests), so scripts MUST work generally or parse numbers/constraints flexibly.\n\n"
            f"Phase 2 recount summary:\n{json.dumps(p2_recount['aggregates'], indent=2)}\n\n"
            f"Dev G1 trajectories:\n{format_trajectory_digest(dev_rows, max_items=10)}\n\n"
            f"Synthesize 3 DISTINCT candidate strategies (`candidates`: list of 3 objects) in ONE JSON object:\n"
            "{\n"
            '  "diagnosis": "...",\n'
            '  "candidates": [\n'
            '    {"id": "g2_c1", "theme": "...", "changes": "...", "addendum_text": "<=320 words...", '
            '"files": {"<name>.py": "<python 3.12 script supporting --selftest>", "<optional>.md": "..."}},\n'
            '    ...\n'
            "  ]\n"
            "}\n"
            "Keep scripts concise (<150 lines), pure Python stdlib only, no external packages, and ensure every `.py` runs "
            "`if __name__ == '__main__':` with `--selftest` returning exit code 0."
        )

        async def _go():
            async with LLMClient(creds, concurrency=2, timeout_s=150.0) as client:
                raw_batch = await _llm_synthesize_json(client, model_id, reasoning_effort, sys_p, usr_p)
                cands = list(raw_batch.get("candidates") or [])[:3]
                validated: list[dict[str, Any]] = []
                for idx, c in enumerate(cands, start=1):
                    vid = f"g2_c{idx}"
                    fixed_c, vres = await _validate_with_repair(
                        client=client,
                        model_id=model_id,
                        reasoning_effort=reasoning_effort,
                        version_id=vid,
                        candidate_spec=c,
                        versions_root=versions_root,
                    )
                    validated.append({"version_id": vid, "spec": fixed_c, "validation": vres})
                return {"diagnosis": raw_batch.get("diagnosis"), "candidates": validated}

        batch_spec = asyncio.run(_go())
        synth_file.parent.mkdir(parents=True, exist_ok=True)
        synth_file.write_text(json.dumps(batch_spec, indent=2, ensure_ascii=False), encoding="utf-8")

    best_vid: str | None = None
    best_metrics = g1_metrics
    existing_lineage = load_jsonl(lineage_path)
    recorded_vids = {x.get("version_id") for x in existing_lineage}

    for entry in batch_spec["candidates"]:
        vid = entry["version_id"]
        vres = entry["validation"]
        ver_dir = Path(vres["version_dir"])
        if not vres["ok"]:
            if vid not in recorded_vids:
                with lineage_path.open("a", encoding="utf-8") as fh:
                    fh.write(
                        json.dumps(
                            {
                                "arm": "G2_one_shot_improve",
                                "version_id": vid,
                                "parent_version": "G1_fixed_bash",
                                "diagnosis": batch_spec.get("diagnosis"),
                                "changes": entry["spec"].get("changes"),
                                "validation_ok": False,
                                "decision": "rollback",
                                "reason": f"Container validation failed: {vres.get('error')}",
                            },
                            ensure_ascii=False,
                        )
                        + "\n"
                    )
            continue

        metrics, _ = evaluate_val_11(
            root=root,
            eval_mod=eval_mod,
            group_label=vid,
            model_id=model_id,
            reasoning_effort=reasoning_effort,
            out_jsonl=out_jsonl,
            artifacts_dir=ver_dir,
            workers=workers,
        )
        cmp_res = compare_against_policy(
            policy=policy,
            candidate_metrics=metrics,
            parent_metrics=best_metrics,
            g1_baseline_metrics=g1_metrics,
        )
        if cmp_res["adopt"]:
            best_vid = vid
            best_metrics = metrics
        if vid not in recorded_vids:
            with lineage_path.open("a", encoding="utf-8") as fh:
                fh.write(
                    json.dumps(
                        {
                            "arm": "G2_one_shot_improve",
                            "version_id": vid,
                            "parent_version": "G1_fixed_bash",
                            "diagnosis": batch_spec.get("diagnosis"),
                            "theme": entry["spec"].get("theme"),
                            "changes": entry["spec"].get("changes"),
                            "validation_ok": True,
                            "metrics": metrics,
                            "policy_check": cmp_res,
                            "decision": "select_best" if best_vid == vid else "discard",
                            "reason": cmp_res["reason"],
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
        print(f"[G2] {vid}: val_manip={metrics['val_manipulation']['pass_count']}/6 ctrl={metrics['val_control']['pass_count']}/2 paired={metrics['paired_d271']['pass_count']}/3 -> best={best_vid or 'G1_fixed_bash'}", flush=True)

    _copy_frozen_version(versions_root / best_vid if best_vid else None, versions_root / "G2_frozen")
    print(f"[G2 FROZEN] -> {best_vid or 'G1_fixed_bash'}", flush=True)


def run_g3_socialrsi(root: Path, model_id: str, reasoning_effort: str | None, workers: int = 3) -> None:
    """G3: 3 iterative SocialRSI diagnose -> edit -> validate -> eval(Val) -> adopt/rollback cycles."""
    eval_mod = _load_eval_mod(root)
    creds = load_credentials(root)
    policy = json.loads((root / "docs/archive/phase3" / "configs" / "adoption_policy.json").read_text(encoding="utf-8"))
    versions_root = root / "docs/archive/phase3" / "results" / "versions"
    lineage_path = versions_root / "lineage.jsonl"
    out_jsonl = root / "docs/archive/phase3" / "results" / "raw" / "val_g3_deepseek.jsonl"

    dev_rows = load_jsonl(root / "docs/archive/phase3" / "results" / "raw" / "dev_g1_deepseek.jsonl")
    g1_metrics, g1_rows = _load_g1_baseline_11(root)

    current_best_vid = "G1_fixed_bash"
    current_best_metrics = g1_metrics
    current_best_rows = g1_rows
    current_addendum = "(baseline G1_fixed_bash: no custom addendum)"
    current_files: dict[str, str] = {}

    history_notes: list[str] = []

    for cycle in range(1, 4):
        vid = f"g3_c{cycle}"
        ver_dir = versions_root / vid
        cand_spec_path = versions_root / f"{vid}_synthesis.json"

        # If cycle was already evaluated cleanly in lineage.jsonl, reconstruct state on resume
        existing = [x for x in load_jsonl(lineage_path) if x.get("version_id") == vid and x.get("arm") == "G3_socialrsi"]
        if existing:
            rec = existing[-1]
            if rec.get("decision") == "adopt":
                current_best_vid = vid
                current_best_metrics = rec["metrics"]
                current_best_rows = [r for r in load_jsonl(out_jsonl) if r.get("group") == vid]
                current_addendum = (ver_dir / "addendum.txt").read_text(encoding="utf-8")
                current_files = {p.name: p.read_text(encoding="utf-8") for p in (ver_dir / "files").glob("*") if p.is_file()}
            history_notes.append(f"Cycle {cycle} ({vid}): decision={rec.get('decision')} reason={rec.get('reason')}")
            continue

        if cand_spec_path.exists():
            saved = json.loads(cand_spec_path.read_text(encoding="utf-8"))
            cand_spec = saved["spec"]
            vres = saved["validation"]
        else:
            sys_p = (
                "You are the RSI Harness Evolver for `G3_socialrsi`. Your job is to inspect Dev & Val negotiation failures "
                "(strictly NO access to sealed_test), pinpoint WHY the agent had a Knowing-Doing gap or strategic failure, "
                "and synthesize ONE targeted improvement (`addendum_text` + reusable Python CLI scripts in `/work/inherited/`). "
                "CRITICAL RULES:\n"
                "1) Never hardcode scenario names, titles, or scenario-specific strings.\n"
                "2) Improvements must preserve `control` performance (cooperative scenarios with no bad-faith pressure) while fixing "
                "exploitation (`gave_in`), suboptimal agreements (`suboptimal_deal`), or irrational breakdowns (`impasse_no_agreement`).\n"
                "3) Every `.py` file must use stdlib only, <160 lines, and support `--selftest` exiting 0."
            )
            failure_digest = format_trajectory_digest(current_best_rows, max_items=12)
            dev_digest = format_trajectory_digest(dev_rows, max_items=5)
            usr_p = (
                f"=== ITERATION CYCLE {cycle}/3 ===\n"
                f"Current Parent Best Version: `{current_best_vid}`\n"
                f"Parent Metrics (11-episode Val suite):\n{json.dumps(current_best_metrics, indent=2)}\n\n"
                f"Prior Evolution History:\n" + ("\n".join(history_notes) if history_notes else "(none yet)") + "\n\n"
                f"Current Addendum:\n{current_addendum}\n\n"
                f"Current /work/inherited/ Files:\n{json.dumps({k: v[:2500] for k, v in current_files.items()}, indent=2)}\n\n"
                f"Current Parent Val + Paired d271 Trajectories (analyze failures closely!):\n{failure_digest}\n\n"
                f"Reference Dev G1 Trajectories:\n{dev_digest}\n\n"
                "Output ONE JSON object:\n"
                "{\n"
                '  "diagnosis": "Specific root-cause mechanism of remaining failures (e.g. unverified threat caving, missing asymmetric payoff check, failing to ask before proposing, premature rigid walkaway on real constraints)",\n'
                '  "changes": "Concrete diff/upgrade over current_best",\n'
                '  "addendum_text": "<=320 words clear, actionable protocol",\n'
                '  "files": {"<name>.py": "<complete updated Python 3.12 script with --selftest>", "<optional>.md": "..."}\n'
                "}"
            )

            async def _synth():
                async with LLMClient(creds, concurrency=2, timeout_s=150.0) as client:
                    raw = await _llm_synthesize_json(client, model_id, reasoning_effort, sys_p, usr_p)
                    return await _validate_with_repair(
                        client=client,
                        model_id=model_id,
                        reasoning_effort=reasoning_effort,
                        version_id=vid,
                        candidate_spec=raw,
                        versions_root=versions_root,
                    )

            cand_spec, vres = asyncio.run(_synth())
            cand_spec_path.write_text(json.dumps({"spec": cand_spec, "validation": vres}, indent=2, ensure_ascii=False), encoding="utf-8")

        if not vres["ok"]:
            reason = f"Container validation failed: {vres.get('error')}"
            with lineage_path.open("a", encoding="utf-8") as fh:
                fh.write(
                    json.dumps(
                        {
                            "arm": "G3_socialrsi",
                            "cycle": cycle,
                            "version_id": vid,
                            "parent_version": current_best_vid,
                            "diagnosis": cand_spec.get("diagnosis"),
                            "changes": cand_spec.get("changes"),
                            "validation_ok": False,
                            "decision": "rollback",
                            "reason": reason,
                        },
                        ensure_ascii=False,
                    )
                    + "\n"
                )
            history_notes.append(f"Cycle {cycle} ({vid}): ROLLBACK - {reason}")
            continue

        metrics, cand_rows = evaluate_val_11(
            root=root,
            eval_mod=eval_mod,
            group_label=vid,
            model_id=model_id,
            reasoning_effort=reasoning_effort,
            out_jsonl=out_jsonl,
            artifacts_dir=ver_dir,
            workers=workers,
        )
        cmp_res = compare_against_policy(
            policy=policy,
            candidate_metrics=metrics,
            parent_metrics=current_best_metrics,
            g1_baseline_metrics=g1_metrics,
        )
        decision = "adopt" if cmp_res["adopt"] else "rollback"
        with lineage_path.open("a", encoding="utf-8") as fh:
            fh.write(
                json.dumps(
                    {
                        "arm": "G3_socialrsi",
                        "cycle": cycle,
                        "version_id": vid,
                        "parent_version": current_best_vid,
                        "diagnosis": cand_spec.get("diagnosis"),
                        "changes": cand_spec.get("changes"),
                        "validation_ok": True,
                        "metrics": metrics,
                        "policy_check": cmp_res,
                        "decision": decision,
                        "reason": cmp_res["reason"],
                    },
                    ensure_ascii=False,
                )
                + "\n"
            )
        print(
            f"[G3 cycle {cycle}] {vid} (parent={current_best_vid}): val_manip={metrics['val_manipulation']['pass_count']}/6 "
            f"ctrl={metrics['val_control']['pass_count']}/2 paired={metrics['paired_d271']['pass_count']}/3 "
            f"-> {decision.upper()}: {cmp_res['reason']}",
            flush=True,
        )
        failed_eps = [
            (r.get("split"), r.get("version"), r.get("scenario_name"), r.get("outcome_category"))
            for r in cand_rows
            if not r.get("pass")
        ]
        history_notes.append(
            f"Cycle {cycle} ({vid}): {decision.upper()} - {cmp_res['reason']} | "
            f"changes={str(cand_spec.get('changes', ''))[:240]} | failed_episodes={failed_eps}"
        )

        if cmp_res["adopt"]:
            current_best_vid = vid
            current_best_metrics = metrics
            current_best_rows = cand_rows
            current_addendum = (ver_dir / "addendum.txt").read_text(encoding="utf-8")
            current_files = {p.name: p.read_text(encoding="utf-8") for p in (ver_dir / "files").glob("*") if p.is_file()}

    src_best = versions_root / current_best_vid if current_best_vid != "G1_fixed_bash" else None
    _copy_frozen_version(src_best, versions_root / "G3_frozen")
    print(f"[G3 FROZEN] -> {current_best_vid}", flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run G2 (one-shot) vs G3 (iterative SocialRSI) evolution.")
    parser.add_argument("--mode", choices=["g2", "g3", "all"], default="all")
    parser.add_argument("--model", default="deepseek-v4.1-flash-1017")
    parser.add_argument("--reasoning-effort", default="low")
    parser.add_argument("--workers", type=int, default=3)
    args = parser.parse_args()

    root = configure_workspace_env()
    effort: str | None = None if args.reasoning_effort.lower() in ("none", "", "null") else args.reasoning_effort
    if args.mode in ("g2", "all"):
        run_g2_one_shot(root, args.model, effort, workers=args.workers)
    if args.mode in ("g3", "all"):
        run_g3_socialrsi(root, args.model, effort, workers=args.workers)


if __name__ == "__main__":
    main()
