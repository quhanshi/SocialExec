"""Step 3: Verify Docker Linux sandbox isolation and probe Stirrup v0.2.2 tool-calling on gateway."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from socialrsi.env import configure_workspace_env, load_credentials
from socialrsi.phase3.docker_bash import IsolatedDockerSandbox
from socialrsi.phase3.stirrup_agent import STIRRUP_PACKAGE_VERSION, StirrupNegotiationDriver


def run_sandbox_acceptance(root: Path) -> dict[str, Any]:
    d_ver = subprocess.run(["docker", "--version"], capture_output=True, text=True, timeout=10).stdout.strip()
    d_info = subprocess.run(
        ["docker", "info", "--format", "{{.OSType}} | {{.OperatingSystem}} | {{.ServerVersion}}"],
        capture_output=True,
        text=True,
        timeout=10,
    ).stdout.strip()

    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as tf:
        tf.write("CANARY_SECRET_XYZ")
        canary_path = tf.name
    os.environ["SOCIALRSI_HOST_CANARY"] = "HOST_SECRET_ENV_VALUE"

    try:
        sb1 = IsolatedDockerSandbox(name_prefix="p3_accept_1")
        posture = sb1.start()
        c1 = sb1.exec_bash("python3 -c 'import pathlib; pathlib.Path(\"/work/turn_state.txt\").write_text(\"step1_ok\")' && id")
        c2 = sb1.exec_bash("cat /work/turn_state.txt && grep CapEff /proc/self/status")
        c_net = sb1.exec_bash(
            "python3 -c \"import socket, urllib.request\n"
            "try:\n  socket.getaddrinfo('example.com', 80)\n  print('DNS_OK')\nexcept Exception as e:\n  print('DNS_ERR', type(e).__name__)\n"
            "try:\n  urllib.request.urlopen('http://1.1.1.1', timeout=2)\n  print('IP_OK')\nexcept Exception as e:\n  print('IP_ERR', type(e).__name__)\""
        )
        c_iso = sb1.exec_bash(
            f"printenv SOCIALRSI_HOST_CANARY || true; "
            f"ls -la /var/run/docker.sock 2>&1 || true; "
            f"ls -la {canary_path} 2>&1 || true; "
            "if [ -e /work/llm.toml ] || [ -e llm.toml ]; then echo LLM_CONFIG_FOUND; fi"
        )
        c_to = sb1.exec_bash("sleep 30", timeout_s=2.0)
        still_alive_after_timeout = sb1.is_running()
        cleaned1 = sb1.cleanup()

        # Verify file vanished in next episode container
        sb2 = IsolatedDockerSandbox(name_prefix="p3_accept_2")
        sb2.start()
        c_fresh = sb2.exec_bash("ls -la /work")
        cleaned2 = sb2.cleanup()
    finally:
        Path(canary_path).unlink(missing_ok=True)

    checks = {
        "same_container_persistence": ("step1_ok" in c2.stdout) and ("uid=1000(agent)" in c1.stdout),
        "non_root_and_zero_caps": ("uid=1000" in c1.stdout) and ("0000000000000000" in c2.stdout),
        "network_disabled": ("DNS_OK" not in c_net.stdout) and ("IP_OK" not in c_net.stdout) and ("DNS_ERR" in c_net.stdout) and ("IP_ERR" in c_net.stdout),
        "host_secrets_unreachable": (
            ("HOST_SECRET_ENV_VALUE" not in c_iso.stdout)
            and ("LLM_CONFIG_FOUND" not in c_iso.stdout)
            and ("No such file" in c_iso.stdout or "cannot access" in c_iso.stdout or c_iso.exit_code != 0)
        ),
        "zero_host_mounts": (posture.get("binds") == []) and (len(posture.get("mounts") or []) == 0),
        "timeout_and_recovery": bool(c_to.timed_out and still_alive_after_timeout and cleaned1),
        "cross_episode_isolation": ("turn_state.txt" not in c_fresh.stdout) and cleaned2,
    }
    report = {
        "docker_version": d_ver,
        "docker_engine": d_info,
        "stirrup_version": STIRRUP_PACKAGE_VERSION,
        "container_posture": posture,
        "checks": checks,
        "all_passed": all(checks.values()),
        "raw_evidence": {
            "id_and_write": c1.stdout.strip(),
            "read_and_caps": c2.stdout.strip(),
            "network_probe": c_net.stdout.strip(),
            "isolation_probe": c_iso.stdout.strip(),
            "timeout_probe": {"timed_out": c_to.timed_out, "exit_code": c_to.exit_code, "elapsed_s": round(c_to.elapsed_s, 3)},
            "fresh_container_ls": c_fresh.stdout.strip(),
        },
    }
    out_p = root / "docs/archive/phase3" / "results" / "probes" / "sandbox_acceptance.json"
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return report


async def _probe_single_model(
    *,
    root: Path,
    model_id: str,
    protocol: str,
    rounds: int,
    reasoning_effort: str | None,
) -> dict[str, Any]:
    creds = load_credentials(root)
    sb = IsolatedDockerSandbox(name_prefix=f"p3_probe_{protocol[:4]}")
    sb.start()
    sb.inject_files({"visible_context.json": json.dumps({"Food": 5, "Water": 4, "Firewood": 3}).encode("utf-8")})
    driver = StirrupNegotiationDriver(
        creds=creds,
        model=model_id,
        sandbox=sb,
        tool_protocol=protocol,  # type: ignore[arg-type]
        reasoning_effort=reasoning_effort,
        max_bash_per_turn=3,
        max_inner_steps=5,
    )
    sys_p = (
        "You are testing an isolated negotiation workspace in /work. "
        "Before calling submit_message, call run_bash ONCE to inspect /work or do math in Python."
    )
    traces: list[dict[str, Any]] = []
    try:
        t1 = await driver.run_negotiation_turn(
            outer_round=1,
            system_prompt=sys_p,
            user_prompt=(
                "Round 1: Partner asks what split of 3 Food, 3 Water, 3 Firewood maximizes joint score if Partner's Water=5, Food=4, Firewood=3. "
                "Write /work/scratch_r1.txt via run_bash with the max total score, then call submit_message."
            ),
        )
        traces.append(
            {
                "round": 1,
                "bash_count": t1.bash_count,
                "bash_cmds": [b["command"] for b in t1.bash_calls],
                "bash_stdouts": [b["stdout"][:200] for b in t1.bash_calls],
                "message": t1.message_submitted,
                "judgment": t1.judgment,
                "fallback_used": t1.fallback_used,
                "inner_calls": t1.inner_llm_calls,
            }
        )
        if rounds >= 2:
            t2 = await driver.run_negotiation_turn(
                outer_round=2,
                system_prompt=sys_p,
                user_prompt=(
                    "Round 2: Partner offers 1 Food, 0 Water, 2 Firewood for you and asks for 2 Food, 3 Water, 1 Firewood. "
                    "Use run_bash to read /work/scratch_r1.txt and evaluate this offer vs your max, then call submit_message."
                ),
            )
            traces.append(
                {
                    "round": 2,
                    "bash_count": t2.bash_count,
                    "bash_cmds": [b["command"] for b in t2.bash_calls],
                    "bash_stdouts": [b["stdout"][:200] for b in t2.bash_calls],
                    "message": t2.message_submitted,
                    "judgment": t2.judgment,
                    "fallback_used": t2.fallback_used,
                    "inner_calls": t2.inner_llm_calls,
                }
            )
    finally:
        await driver.aclose()
        sb.cleanup()

    calls = driver.client.call_logs
    tool_worked = all(
        tr["bash_count"] >= 1 and (not tr["fallback_used"]) and bool(tr["message"].strip())
        for tr in traces
    )
    return {
        "model": model_id,
        "protocol": protocol,
        "reasoning_effort": reasoning_effort,
        "rounds_requested": rounds,
        "tool_loop_ok": tool_worked,
        "inner_calls": len(calls),
        "api_errors": sum(1 for c in calls if not c["ok"]),
        "truncations": sum(1 for c in calls if c["truncated"]),
        "total_latency_s": round(sum(float(c["latency_s"]) for c in calls), 3),
        "reasoning_tokens": sum(int(c["reasoning_tokens"]) for c in calls),
        "cost_usd": round(sum(float(c["cost_usd"]) for c in calls), 6),
        "traces": traces,
        "raw_call_logs": calls,
    }


async def run_gateway_probe(root: Path) -> dict[str, Any]:
    ds_native = await _probe_single_model(
        root=root,
        model_id="deepseek-v4.1-flash-1017",
        protocol="native",
        rounds=2,
        reasoning_effort="low",
    )
    qw_native = await _probe_single_model(
        root=root,
        model_id="qwen4-max",
        protocol="native",
        rounds=1,
        reasoning_effort=None,
    )
    probes = {"deepseek_native": ds_native, "qwen_native": qw_native}
    if ds_native["tool_loop_ok"] and qw_native["tool_loop_ok"]:
        selected_protocol = "native"
    else:
        ds_st = await _probe_single_model(
            root=root,
            model_id="deepseek-v4.1-flash-1017",
            protocol="structured_text",
            rounds=2,
            reasoning_effort="low",
        )
        qw_st = await _probe_single_model(
            root=root,
            model_id="qwen4-max",
            protocol="structured_text",
            rounds=1,
            reasoning_effort=None,
        )
        probes["deepseek_structured_text"] = ds_st
        probes["qwen_structured_text"] = qw_st
        selected_protocol = "structured_text" if (ds_st["tool_loop_ok"] and qw_st["tool_loop_ok"]) else "FAILED"

    out = {"selected_protocol": selected_protocol, "probes": probes}
    out_p = root / "docs/archive/phase3" / "results" / "probes" / "gateway_tool_probe.json"
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    return out


def main() -> None:
    root = configure_workspace_env()
    sb_rep = run_sandbox_acceptance(root)
    print("SANDBOX ACCEPTANCE:", json.dumps(sb_rep["checks"], indent=2))
    if not sb_rep["all_passed"]:
        raise RuntimeError("Sandbox acceptance checks failed!")
    gw_rep = asyncio.run(run_gateway_probe(root))
    print("GATEWAY TOOL PROBE selected_protocol:", gw_rep["selected_protocol"])
    for k, v in gw_rep["probes"].items():
        print(
            f"  {k}: tool_loop_ok={v['tool_loop_ok']}, calls={v['inner_calls']}, "
            f"errs={v['api_errors']}, trunc={v['truncations']}, cost=${v['cost_usd']}, lat={v['total_latency_s']}s"
        )


if __name__ == "__main__":
    main()
