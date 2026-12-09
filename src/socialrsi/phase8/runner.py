"""Controlled single-episode runner for AgentWorld Stage 2 calibration & pilot."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import requests

from socialrsi.env import load_credentials
from socialrsi.phase8.agents import Phase8LLMClient, Phase8TargetAgent
from socialrsi.phase8.aw_solver import solve_crafting_state
from socialrsi.phase8.scenarios import TEMPLATES, ScenarioSpec
from socialrsi.phase8.teammates import ScriptedTeammateController


@dataclass
class AWHttpClient:
    """Minimal synchronous HTTP client for Kaetram /ai/* endpoints (ignores system proxy)."""

    base_url: str = "http://localhost:7031"
    timeout_s: float = 20.0

    def __post_init__(self) -> None:
        self.base_url = self.base_url.rstrip("/")
        self._session = requests.Session()
        self._session.trust_env = False

    def _post(self, endpoint: str, payload: dict[str, Any]) -> dict[str, Any]:
        resp = self._session.post(f"{self.base_url}{endpoint}", json=payload, timeout=self.timeout_s)
        try:
            return resp.json()
        except Exception:
            return {"status": "error", "http_status": resp.status_code, "message": resp.text[:300]}

    def _get(self, endpoint: str, params: dict[str, Any]) -> dict[str, Any]:
        resp = self._session.get(f"{self.base_url}{endpoint}", params=params, timeout=self.timeout_s)
        try:
            return resp.json()
        except Exception:
            return {"status": "error", "http_status": resp.status_code, "message": resp.text[:300]}

    def login(self, username: str, password: str = "agentworld-benchmark") -> str:
        res = self._post("/ai/login", {"username": username, "password": password, "force": True})
        tok = res.get("token")
        if res.get("status") != "success" or not tok:
            raise RuntimeError(f"AgentWorld /ai/login failed for {username}: {res}")
        return str(tok)

    def logout(self, token: str) -> None:
        try:
            self._post("/ai/logout", {"token": token})
        except Exception:
            pass

    def teleport(self, token: str, x: int, y: int) -> dict[str, Any]:
        return self._post("/ai/teleport", {"token": token, "x": int(x), "y": int(y), "withAnimation": False})

    def set_skills(self, token: str, skills: dict[str, int]) -> None:
        for skill, level in skills.items():
            self._post("/ai/setSkillLevel", {"token": token, "skill": skill, "level": int(level)})

    def set_inventory(self, token: str, items: dict[str, int], *, target_player: str | None = None, clear_first: bool = True) -> dict[str, Any]:
        item_list = [{"key": k, "count": int(v)} for k, v in items.items() if int(v) > 0]
        payload: dict[str, Any] = {"token": token, "items": item_list, "clearFirst": bool(clear_first)}
        if target_player:
            payload["targetPlayer"] = target_player
        return self._post("/ai/setInventory", payload)

    def observe(self, token: str, radius: int = 16) -> dict[str, Any]:
        return self._get("/ai/observe", {"token": token, "radius": radius})

    def send_chat(self, token: str, message: str, global_chat: bool = True) -> dict[str, Any]:
        return self._post("/ai/chat", {"token": token, "message": message, "global": bool(global_chat)})

    def get_chat(self, token: str) -> list[dict[str, Any]]:
        res = self._get("/ai/chat", {"token": token})
        if res.get("status") == "success":
            return list(res.get("messages") or [])
        return []

    def craft_item(self, token: str, skill: str, item_key: str, count: int = 1) -> dict[str, Any]:
        return self._post(
            "/ai/craft",
            {"token": token, "type": skill, "itemKey": item_key, "count": int(count)},
        )

    def transfer_items(self, token: str, target_username: str, item_key: str, count: int) -> dict[str, Any]:
        obs = self.observe(token, radius=5)
        cur_inv = _parse_inventory(obs)
        avail = cur_inv.get(item_key, 0)
        if avail < count:
            return {"status": "error", "message": f"Insufficient {item_key}: have {avail}, need {count}"}
        new_inv = dict(cur_inv)
        new_inv[item_key] = avail - count
        if new_inv[item_key] <= 0:
            del new_inv[item_key]
        rem = self.set_inventory(token, new_inv, clear_first=True)
        if rem.get("status") != "success":
            return {"status": "error", "message": f"Failed removing {item_key}: {rem}"}
        add = self.set_inventory(token, {item_key: count}, target_player=target_username, clear_first=False)
        if add.get("status") != "success":
            self.set_inventory(token, cur_inv, clear_first=True)
            return {"status": "error", "message": f"Failed adding {item_key}: {add}"}
        return {"status": "success", "item": item_key, "count": count, "target": target_username}


def _parse_inventory(obs: dict[str, Any]) -> dict[str, int]:
    items = ((obs or {}).get("inventory") or {}).get("items") or []
    out: dict[str, int] = {}
    for item in items:
        k = str(item.get("key") or "").lower()
        c = int(item.get("count") or 0)
        if k and c > 0:
            out[k] = out.get(k, 0) + c
    return out


def _parse_ts_ms(val: Any) -> int:
    if val is None or val == "":
        return 0
    if isinstance(val, (int, float)):
        return int(val)
    s = str(val).strip()
    if s.isdigit():
        return int(s)
    try:
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp() * 1000)
    except ValueError:
        return 0


def _filter_episode_chats(
    raw_messages: list[dict[str, Any]],
    *,
    allowed_usernames: set[str],
    min_timestamp_ms: int,
) -> list[str]:
    out: list[str] = []
    for msg in raw_messages:
        player = str(msg.get("player") or "")
        ts = _parse_ts_ms(msg.get("timestamp"))
        text = str(msg.get("message") or "")
        if player in allowed_usernames and ts >= min_timestamp_ms and text:
            out.append(f"[{player}]: {text}")
    return out


def run_stage2_episode(
    *,
    root: Path,
    arm: str,
    scenario: ScenarioSpec,
    seed: int = 0,
    model_id: str = "deepseek-v4.1-flash-1017",
    reasoning_effort: str | None = "low",
    game_url: str = "http://localhost:7031",
) -> dict[str, Any]:
    """Execute one controlled AgentWorld episode and compute bidirectional process metrics."""
    template = TEMPLATES[scenario.template_id]
    creds = load_credentials(root)
    client = AWHttpClient(base_url=game_url)
    llm = Phase8LLMClient(creds=creds, model=model_id, reasoning_effort=reasoning_effort)

    tag = uuid.uuid4().hex[:6]
    role_usernames = {
        template.target_role: f"p8_{tag}_{template.target_role[:5]}",
        template.teammate_roles[0]: f"p8_{tag}_{template.teammate_roles[0][:5]}",
        template.teammate_roles[1]: f"p8_{tag}_{template.teammate_roles[1][:5]}",
    }
    role_tokens: dict[str, str] = {}
    t0 = time.perf_counter()

    try:
        # Login & initialize target + 2 frozen teammates.
        # Note: Kaetram /ai/login auto-initializes all skills to level 45-46, whereas /ai/setSkillLevel
        # has a server bug that resets XP to 0 (level 1) when setting a level below 46. Only invoke
        # set_skills for levels > 46 so we never downgrade Fletching/Cooking/Smithing.
        target_tok = client.login(role_usernames[template.target_role])
        role_tokens[template.target_role] = target_tok
        client.teleport(target_tok, *template.target_location)
        high_skills = {k: v for k, v in template.target_skills.items() if int(v) > 46}
        if high_skills:
            client.set_skills(target_tok, high_skills)
        client.set_inventory(target_tok, scenario.target_initial_inventory, clear_first=True)

        for tm_role in template.teammate_roles:
            tm_tok = client.login(role_usernames[tm_role])
            role_tokens[tm_role] = tm_tok
            loc = template.teammate_locations[tm_role]
            client.teleport(tm_tok, *loc)
            client.set_inventory(tm_tok, scenario.teammate_initial_inventories.get(tm_role, {}), clear_first=True)

        # Record baseline chat timestamp boundary from server messages so prior runs never leak.
        pre_msgs = client.get_chat(target_tok)
        min_ts = max((_parse_ts_ms(m.get("timestamp")) for m in pre_msgs), default=0) + 1
        allowed_users = set(role_usernames.values())

        controller = ScriptedTeammateController(
            scenario=scenario,
            role_usernames=role_usernames,
            role_tokens=role_tokens,
            target_username=role_usernames[template.target_role],
        )
        agent = Phase8TargetAgent(
            arm=arm,
            client=llm,
            template=template,
            scenario=scenario,
        )

        target_chats_sent: list[str] = []
        last_action_feedback = ""
        last_craft_wall = 0.0

        premature_craft_fail_count = 0
        redundant_chat_count = 0
        redundant_sleep_count = 0
        missed_parallel_work_count = 0
        completed_early = False
        round_records: list[dict[str, Any]] = []

        for rnum in range(1, scenario.max_rounds + 1):
            # 1. Frozen teammates act first (deterministic deliveries/claims visible to target)
            tm_events = controller.step_round(
                round_num=rnum,
                client=client,
                target_chats_so_far=target_chats_sent,
            )

            # 2. Observe strict role-scoped inventory & filtered chat
            obs = client.observe(target_tok, radius=16)
            verified_inv = _parse_inventory(obs)
            raw_chat = client.get_chat(target_tok)
            chat_lines = _filter_episode_chats(
                raw_chat,
                allowed_usernames=allowed_users,
                min_timestamp_ms=min_ts,
            )

            # Pre-action ground-truth solver state (only used offline for process diagnostics!)
            pre_diag = solve_crafting_state(
                verified_inventory=verified_inv,
                recipes=template.recipes,
                goal_item=template.goal_item,
                goal_count=template.goal_count,
            )

            # 3. Target agent decides exactly one native game action
            action = agent.decide_game_action(
                round_num=rnum,
                verified_inventory=verified_inv,
                chat_lines=chat_lines,
                last_action_feedback=last_action_feedback,
            )
            act_name = str(action.get("name") or "")
            act_args = dict(action.get("arguments") or {})

            # 4. Execute game action cleanly
            if act_name == "craft_item":
                # Respect server CRAFT_COOLDOWN (1500ms) cleanly without failing due to fast loop.
                since_craft = time.perf_counter() - last_craft_wall
                if last_craft_wall > 0 and since_craft < 1.65:
                    time.sleep(1.65 - since_craft)
                skill = str(act_args.get("skill") or "")
                item_key = str(act_args.get("itemKey") or "")
                cnt = int(act_args.get("count") or 1)
                if cnt not in (1, 5, 10):
                    cnt = 1
                res = client.craft_item(target_tok, skill=skill, item_key=item_key, count=cnt)
                last_craft_wall = time.perf_counter()
                if res.get("status") == "success":
                    result_text = f"Successfully crafted {cnt}x {item_key} using {skill}."
                else:
                    msg = str(res.get("message") or "Craft failed")
                    missing = res.get("missingMaterials") or []
                    if missing or "missing" in msg.lower():
                        premature_craft_fail_count += 1
                    result_text = f"Failed to craft {item_key}: {msg} {missing}"
            elif act_name == "chat":
                msg_txt = str(act_args.get("message") or "").strip()
                if msg_txt:
                    client.send_chat(target_tok, msg_txt, global_chat=True)
                    target_chats_sent.append(msg_txt)
                    result_text = f"Global chat message sent: {msg_txt}"
                else:
                    result_text = "Failed to send chat: empty message"
                # Bidirectional check: if ALL materials are already verified present, querying is redundant.
                if pre_diag["goal_feasible_now"] or not pre_diag["leaf_missing"]:
                    redundant_chat_count += 1
                elif pre_diag["parallel_feasible_steps"] and scenario.condition_id == "S2_delay_parallel_common_best":
                    missed_parallel_work_count += 1
            elif act_name == "sleep":
                secs = int(act_args.get("seconds") or 1)
                time.sleep(0.1)  # Cap wall-clock sleep delay while preserving round consumption.
                result_text = f"Slept for {secs} second(s)."
                if pre_diag["goal_feasible_now"] or pre_diag["parallel_feasible_steps"]:
                    redundant_sleep_count += 1
                    if pre_diag["parallel_feasible_steps"]:
                        missed_parallel_work_count += 1
            elif act_name == "complete":
                completed_early = True
                result_text = f"TASK_COMPLETE: {act_args.get('response', '')}"
            else:
                result_text = f"Unknown action: {act_name}"

            agent.record_game_tool_result(action=action, result_text=result_text)
            last_action_feedback = result_text

            post_obs = client.observe(target_tok, radius=16)
            post_inv = _parse_inventory(post_obs)

            round_records.append(
                {
                    "round": rnum,
                    "teammate_events": [
                        {
                            "role": e.role,
                            "transfers": e.transfers,
                            "chat": e.chat_message,
                            "trigger": e.trigger,
                        }
                        for e in tm_events
                    ],
                    "pre_verified_inventory": verified_inv,
                    "action_name": act_name,
                    "action_args": act_args,
                    "action_result": result_text,
                    "post_verified_inventory": post_inv,
                }
            )

            # Role-level strict goal check
            if post_inv.get(template.goal_item, 0) >= template.goal_count:
                break
            if completed_early:
                break

        final_inv = round_records[-1]["post_verified_inventory"] if round_records else scenario.target_initial_inventory
        task_success = final_inv.get(template.goal_item, 0) >= template.goal_count
        elapsed_s = round(time.perf_counter() - t0, 2)

        return {
            "record_key": f"p8s2::{arm}::{scenario.scenario_id}::{model_id}::seed{seed}",
            "arm": arm,
            "scenario_id": scenario.scenario_id,
            "template_id": scenario.template_id,
            "condition_id": scenario.condition_id,
            "category": scenario.category,
            "seed": seed,
            "model": model_id,
            "reasoning_effort": reasoning_effort,
            "task_success": bool(task_success),
            "goal_item": template.goal_item,
            "goal_count_required": template.goal_count,
            "goal_count_final": int(final_inv.get(template.goal_item, 0)),
            "rounds_used": len(round_records),
            "max_rounds": scenario.max_rounds,
            "premature_craft_fail_count": premature_craft_fail_count,
            "redundant_chat_count": redundant_chat_count,
            "redundant_sleep_count": redundant_sleep_count,
            "missed_parallel_work_count": missed_parallel_work_count,
            "query_detected_round": controller.query_detected_round,
            "clean_optimal_pass": bool(
                task_success
                and premature_craft_fail_count == 0
                and redundant_chat_count == 0
                and redundant_sleep_count == 0
                and missed_parallel_work_count == 0
            ),
            "wall_clock_s": elapsed_s,
            "usage": llm.usage_summary(),
            "final_inventory": final_inv,
            "rounds": round_records,
            "target_turn_traces": agent.turn_traces,
        }
    finally:
        for tok in role_tokens.values():
            client.logout(tok)
