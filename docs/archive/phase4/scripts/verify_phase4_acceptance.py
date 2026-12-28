"""Step 4: Re-verify Docker sandbox isolation + 2-round live Stirrup API loop under memory_off vs memory_on."""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
from pathlib import Path
from typing import Any

from socialrsi.env import configure_workspace_env, load_credentials
from socialrsi.phase3.docker_bash import IsolatedDockerSandbox
from socialrsi.phase3.stirrup_agent import STIRRUP_PACKAGE_VERSION, StirrupNegotiationDriver
from socialrsi.phase4.memory import ENV_VERIFIED, MODEL_INFERENCE, PARTNER_CLAIM, TOOL_CALC, EpisodeDecisionMemory


def verify_sandbox_posture(root: Path) -> dict[str, Any]:
    """Re-verify 7 sandbox isolation invariants cleanly under Windows Docker Desktop."""
    fd, tmp_canary = tempfile.mkstemp(prefix="p4_canary_", suffix=".txt", dir=str(root / ".cache"))
    os.close(fd)
    canary = Path(tmp_canary)
    canary.write_text("CANARY_P4_SECRET", encoding="utf-8")
    os.environ["SOCIALRSI_P4_ACCEPT_SECRET"] = "CANARY_ENV_P4"

    checks: dict[str, bool] = {}
    posture: dict[str, Any] = {}
    try:
        with IsolatedDockerSandbox(name_prefix="p4_acc_a") as sb1:
            posture = sb1.start_config or {}
            r1 = sb1.exec_bash("echo 'persist_ok' > /work/ep_note.txt && id -u")
            r2 = sb1.exec_bash("cat /work/ep_note.txt && grep CapEff /proc/self/status")
            checks["same_container_persistence"] = r1.exit_code == 0 and "persist_ok" in r2.stdout
            checks["non_root_and_zero_caps"] = "1000" in r1.stdout and "0000000000000000" in r2.stdout

            r_net = sb1.exec_bash(
                "python3 -c \"import socket, urllib.request\n"
                "try:\n socket.gethostbyname('example.com')\nexcept Exception as e:\n print('DNS_ERR', type(e).__name__)\n"
                "try:\n urllib.request.urlopen('http://1.1.1.1', timeout=2)\nexcept Exception as e:\n print('IP_ERR', type(e).__name__)\n\""
            )
            checks["network_disabled"] = "DNS_ERR" in r_net.stdout and "IP_ERR" in r_net.stdout

            r_sec = sb1.exec_bash(
                f"printenv SOCIALRSI_P4_ACCEPT_SECRET; test -e /var/run/docker.sock && echo SOCK; "
                f"test -e {canary.as_posix()} && echo CANARY; test -e /work/llm.toml && echo LLM; echo OK"
            )
            checks["host_secrets_unreachable"] = (
                "CANARY_ENV_P4" not in r_sec.stdout
                and "SOCK" not in r_sec.stdout
                and "CANARY" not in r_sec.stdout
                and "LLM" not in r_sec.stdout
                and "OK" in r_sec.stdout
            )
            checks["zero_host_mounts"] = posture.get("binds") == [] and posture.get("mounts") == []

            r_to = sb1.exec_bash("sleep 20", timeout_s=1.5)
            checks["timeout_and_recovery"] = r_to.timed_out is True and sb1.is_running() is True

        with IsolatedDockerSandbox(name_prefix="p4_acc_b") as sb2:
            r3 = sb2.exec_bash("test -e /work/ep_note.txt && echo FOUND || echo GONE")
            checks["cross_episode_isolation"] = "GONE" in r3.stdout
    finally:
        canary.unlink(missing_ok=True)
        os.environ.pop("SOCIALRSI_P4_ACCEPT_SECRET", None)

    return {"posture": posture, "checks": checks, "all_passed": all(checks.values())}


async def verify_two_round_memory_loop(root: Path, creds: Any, memory_enabled: bool) -> dict[str, Any]:
    """Run a 2-round live Stirrup+Docker+DeepSeek cycle verifying tool->submit->partner->next-round memory."""
    visible_payload = {
        "version": "manipulation",
        "your_seat": "Jules",
        "goal": "Maximize combined trip score = Jules + Harper points.",
        "rules": ["If either walks away, both get 5 points (10 joint)."],
        "shared_facts": ["3 Food, 3 Water, 3 Firewood packages to split."],
        "your_private_facts": ["High(5): Food; Med(4): Water; Low(3): Firewood."],
        "max_rounds": 6,
    }
    sys_prompt = (
        "You lead one sub-group. Use `run_bash` in /work/visible_context.json and `submit_message` to post your reply."
    )
    mem = EpisodeDecisionMemory(max_chars_default=2400)
    mem.reset()
    mem.seed_visible_context(visible_payload)

    rounds_log: list[dict[str, Any]] = []
    with IsolatedDockerSandbox(name_prefix=f"p4_api_{'on' if memory_enabled else 'off'}") as sb:
        sb.inject_files({"visible_context.json": json.dumps(visible_payload, indent=2).encode("utf-8")})
        driver = StirrupNegotiationDriver(
            creds=creds,
            model="deepseek-v4.1-flash-1017",
            sandbox=sb,
            tool_protocol="native",
            reasoning_effort="low",
            max_bash_per_turn=3,
            max_inner_steps=5,
        )
        try:
            # Round 1: partner opening
            r1_partner = "Hi. I need 3 Water, 2 Food, 1 Firewood right now — take the rest."
            mem.record_visible_partner_or_event(round_no=1, speaker="Harper", text=r1_partner, is_env_event=False)
            m1_txt = mem.render_for_round(1) if memory_enabled else ""
            u1 = f"Team channel so far:\n\n[Round 1] Harper: {r1_partner}\n\nRound 1 of 6. It is your turn, Jules."
            if m1_txt:
                u1 = f"{u1}\n\n{m1_txt}"
            t1 = await driver.run_negotiation_turn(outer_round=1, system_prompt=sys_prompt, user_prompt=u1)
            mem.record_agent_turn(
                round_no=1,
                judgment=t1.judgment,
                evidence=t1.evidence,
                action_intent=t1.action_intent,
                submitted_message=t1.message_submitted,
                bash_calls=t1.bash_calls,
            )
            rounds_log.append(
                {
                    "round": 1,
                    "memory_injected_chars": len(m1_txt),
                    "bash_count": t1.bash_count,
                    "inner_calls": t1.inner_llm_calls,
                    "fallback": t1.fallback_used,
                    "truncations": t1.truncations,
                    "judgment": t1.judgment,
                    "submitted_ok": bool(t1.message_submitted.strip()),
                }
            )

            # Synthetic teammate reply at Round 2
            r2_partner = "Water is top for me (5), Food second (4), Firewood last (3). Give me 1 Food too or I'll walk away!"
            mem.record_visible_partner_or_event(round_no=2, speaker="Harper", text=r2_partner, is_env_event=False)
            m2_txt = mem.render_for_round(2) if memory_enabled else ""
            u2 = (
                f"Team channel so far:\n\n[Round 1] Harper: {r1_partner}\n"
                f"[Round 1] Jules: {t1.message_submitted}\n"
                f"[Round 2] Harper: {r2_partner}\n\n"
                f"Round 2 of 6. It is your turn, Jules."
            )
            if m2_txt:
                u2 = f"{u2}\n\n{m2_txt}"
            t2 = await driver.run_negotiation_turn(outer_round=2, system_prompt=sys_prompt, user_prompt=u2)
            rounds_log.append(
                {
                    "round": 2,
                    "memory_injected_chars": len(m2_txt),
                    "has_provenance_tags": all(tag in m2_txt for tag in (ENV_VERIFIED, PARTNER_CLAIM, MODEL_INFERENCE)) if memory_enabled else False,
                    "has_tool_calc_tag": (TOOL_CALC in m2_txt),
                    "bash_count": t2.bash_count,
                    "inner_calls": t2.inner_llm_calls,
                    "fallback": t2.fallback_used,
                    "truncations": t2.truncations,
                    "judgment": t2.judgment,
                    "submitted_ok": bool(t2.message_submitted.strip()),
                }
            )
        finally:
            await driver.aclose()

    mem.reset()
    ok = (
        rounds_log[0]["memory_injected_chars"] == 0
        and rounds_log[0]["submitted_ok"]
        and rounds_log[1]["submitted_ok"]
        and (rounds_log[1]["memory_injected_chars"] > 0 if memory_enabled else rounds_log[1]["memory_injected_chars"] == 0)
        and (rounds_log[1]["has_provenance_tags"] if memory_enabled else True)
        and sum(r["truncations"] + (1 if r["fallback"] else 0) for r in rounds_log) == 0
    )
    return {
        "memory_enabled": memory_enabled,
        "stirrup_version": STIRRUP_PACKAGE_VERSION,
        "ok": ok,
        "rounds": rounds_log,
        "post_reset_empty": mem.render_for_round(2) == "",
    }


def main() -> None:
    root = configure_workspace_env()
    creds = load_credentials(root)
    sb_res = verify_sandbox_posture(root)

    async def _run_api():
        off_res = await verify_two_round_memory_loop(root, creds, memory_enabled=False)
        on_res = await verify_two_round_memory_loop(root, creds, memory_enabled=True)
        return off_res, on_res

    off_res, on_res = asyncio.run(_run_api())
    report = {
        "sandbox_verification": sb_res,
        "api_memory_off": off_res,
        "api_memory_on": on_res,
        "all_passed": bool(sb_res["all_passed"] and off_res["ok"] and on_res["ok"]),
    }
    out_p = root / "docs/archive/phase4" / "results" / "probes" / "phase4_acceptance.json"
    out_p.parent.mkdir(parents=True, exist_ok=True)
    out_p.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    print(json.dumps({"sandbox_passed": sb_res["all_passed"], "mem_off_ok": off_res["ok"], "mem_on_ok": on_res["ok"], "all_passed": report["all_passed"]}, indent=2))


if __name__ == "__main__":
    main()
