"""Frozen NCP-ExploreToM dataset serialization, generation, and loader."""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
import random
from typing import Any

from socialrsi.adapters.benchmarks.ncp_exploretom.upstream import (
    UPSTREAM_COMMIT,
    UPSTREAM_REPO,
    UPSTREAM_ROOT,
    load_upstream_modules,
)

RESOURCE_ROOT = Path(__file__).resolve().parents[5] / "resources" / "benchmarks" / "ncp_exploretom"
DEFAULT_DATASET_PATH = RESOURCE_ROOT / "dataset_v1.json"

CONTEXT_PREFIX = {
    "government_building": "gb",
    "hospital": "hosp",
    "hotel": "hotel",
    "military_base": "mil",
    "wedding_reception": "wed",
}


@dataclass(frozen=True)
class NCPTask:
    goal_id: str
    split: str
    context_name: str
    goal_length: int
    belief_composition: str
    belief_order: str
    config: tuple[int, ...]
    subgoals: tuple[dict[str, Any], ...]
    solution_length: int
    reference_solution: tuple[dict[str, Any], ...]
    reference_replay_ok: bool
    reference_replay_calls: int
    goal_signature: tuple[str, ...]

    def legal_reference_solution(self) -> tuple[dict[str, Any], ...]:
        """Offline replay only. Keep the frozen upstream actions and budget intact.

        The generator sometimes moves a container between rooms, which the
        public tool rejects. Move the controller to the destination instead.
        The subsequent put-in-container action sets the container's room.
        """
        if self.reference_replay_ok:
            return self.reference_solution
        mods = load_upstream_modules()
        context = mods["contexts"][self.context_name]
        container_type = mods["dummy_classes"]["DummyContainer"]
        containers = {context[key] for key in context if isinstance(key, container_type)}
        return tuple(
            {"action": "enter_room", "args": {
                "person": mods["LLM_CHARACTER_NAME"], "room": step["args"]["new_room"],
            }}
            if step["action"] == "move_object_room" and step["args"]["obj"] in containers
            else step
            for step in self.reference_solution
        )

    def opening_sha256(self) -> str:
        payload = {
            "goal_id": self.goal_id,
            "context_name": self.context_name,
            "subgoals": list(self.subgoals),
            "solution_length": self.solution_length,
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def _serialize_dummy(obj: Any) -> dict[str, Any]:
    if isinstance(obj, str):
        return {"kind": "str", "value": obj}
    return {"kind": type(obj).__name__, "id": int(obj.id)}


def _deserialize_dummy(spec: dict[str, Any], dummy_classes: dict[str, Any]) -> Any:
    if spec["kind"] == "str":
        return spec["value"]
    return dummy_classes[spec["kind"]](int(spec["id"]))


def serialize_goal_item(goal: Any) -> dict[str, Any]:
    data: dict[str, Any] = {
        "class": type(goal).__name__,
        "item": _serialize_dummy(goal.item),
        "attribute": _serialize_dummy(goal.attribute),
        "value": _serialize_dummy(goal.value),
        "visible": bool(goal.visible),
        "neg": bool(goal.neg),
    }
    if hasattr(goal, "fo_character"):
        data["fo_character"] = _serialize_dummy(goal.fo_character)
    if hasattr(goal, "so_character"):
        data["so_character"] = _serialize_dummy(goal.so_character)
    return data


def deserialize_compound_goal(subgoals: tuple[dict[str, Any], ...] | list[dict[str, Any]]) -> list[Any]:
    mods = load_upstream_modules()
    dummy_classes = mods["dummy_classes"]
    goal_classes = mods["goal_classes"]
    out = []
    for spec in subgoals:
        cls_name = spec["class"]
        cls = goal_classes[cls_name]
        item = _deserialize_dummy(spec["item"], dummy_classes)
        value = _deserialize_dummy(spec["value"], dummy_classes)
        visible = bool(spec["visible"])
        neg = bool(spec["neg"])
        if cls_name == "RoomLocationGoal":
            out.append(cls(item, value, visible, neg))
        elif cls_name == "ContainerLocationGoal":
            out.append(cls(item, value, visible, neg))
        elif cls_name == "StateUpdateGoal":
            attr = _deserialize_dummy(spec["attribute"], dummy_classes)
            out.append(cls(item, attr, value, visible, neg))
        elif cls_name == "FoRoomLocationBeliefGoal":
            fo = _deserialize_dummy(spec["fo_character"], dummy_classes)
            out.append(cls(item, value, visible, neg, fo))
        elif cls_name == "FoContainerLocationBeliefGoal":
            fo = _deserialize_dummy(spec["fo_character"], dummy_classes)
            out.append(cls(item, value, visible, neg, fo))
        elif cls_name == "FoStateUpdateBeliefGoal":
            attr = _deserialize_dummy(spec["attribute"], dummy_classes)
            fo = _deserialize_dummy(spec["fo_character"], dummy_classes)
            out.append(cls(item, attr, value, visible, neg, fo))
        elif cls_name == "SoRoomLocationBeliefGoal":
            fo = _deserialize_dummy(spec["fo_character"], dummy_classes)
            so = _deserialize_dummy(spec["so_character"], dummy_classes)
            out.append(cls(item, value, visible, neg, fo, so))
        elif cls_name == "SoContainerLocationBeliefGoal":
            fo = _deserialize_dummy(spec["fo_character"], dummy_classes)
            so = _deserialize_dummy(spec["so_character"], dummy_classes)
            out.append(cls(item, value, visible, neg, fo, so))
        elif cls_name == "SoStateUpdateBeliefGoal":
            attr = _deserialize_dummy(spec["attribute"], dummy_classes)
            fo = _deserialize_dummy(spec["fo_character"], dummy_classes)
            so = _deserialize_dummy(spec["so_character"], dummy_classes)
            out.append(cls(item, attr, value, visible, neg, fo, so))
        else:
            raise ValueError(f"Unsupported Goal class: {cls_name!r}")
    return out


class _RecordingTracker:
    """Record canonical native tool calls invoked by upstream reference solutions."""

    def __init__(self, bt: Any) -> None:
        self.bt = bt
        self.actions: list[dict[str, Any]] = []

    def enter_room(self, entity: str, room: str, **kwargs: Any) -> bool:
        self.actions.append({"action": "enter_room", "args": {"person": entity, "room": room}})
        return bool(self.bt.enter_room(entity, room, **kwargs))

    def leave_room(self, entity: str, location: str, **kwargs: Any) -> bool:
        self.actions.append({"action": "leave_room", "args": {"person": entity, "location": location}})
        return bool(self.bt.leave_room(entity, location, **kwargs))

    def leave_container(self, entity: str, location: str, **kwargs: Any) -> bool:
        self.actions.append({"action": "leave_container", "args": {"entity": entity, "location": location}})
        return bool(self.bt.leave_container(entity, location, **kwargs))

    def move_object_container(self, person: str, obj: str, container: str, **kwargs: Any) -> bool:
        self.actions.append({"action": "move_object_container", "args": {"obj": obj, "container": container}})
        return bool(self.bt.move_object_container(person, obj, container, **kwargs))

    def move_object_room(self, person: str, obj: str, new_room: str, **kwargs: Any) -> bool:
        self.actions.append({"action": "move_object_room", "args": {"obj": obj, "new_room": new_room}})
        return bool(self.bt.move_object_room(person, obj, new_room, **kwargs))

    def update_object_state(
        self,
        person: str,
        obj: str,
        object_state_value: str,
        object_state_type: str,
        text_description: str,
        is_visible: bool,
        **kwargs: Any,
    ) -> bool:
        self.actions.append(
            {
                "action": "update_object_state",
                "args": {
                    "obj": obj,
                    "object_state_type": object_state_type,
                    "object_state_value": object_state_value,
                },
            }
        )
        return bool(
            self.bt.update_object_state(
                person, obj, object_state_value, object_state_type, text_description, is_visible, **kwargs
            )
        )

    def __getattr__(self, name: str) -> Any:
        return getattr(self.bt, name)


def _belief_order_label(goal: list[Any], goal_classes: dict[str, Any]) -> str:
    so_cls = goal_classes["SoBeliefGoal"]
    fo_cls = goal_classes["FoBeliefGoal"]
    if any(isinstance(g, so_cls) for g in goal):
        return "has_second_order"
    if any(isinstance(g, fo_cls) for g in goal):
        return "first_order_only"
    return "ground_only"


def build_frozen_dataset(
    out_path: Path = DEFAULT_DATASET_PATH,
    *,
    seed: int = 1234,
    split_seed: int = 1701,
    total_target_data_points: int = 600,
) -> dict[str, Any]:
    """Generate and freeze NCP-ExploreToM tasks once using official seed=1234 generator."""
    from socialrsi.adapters.benchmarks.ncp_exploretom.adapter import NCPExploreToMAdapter
    from socialrsi.core.models import Action

    mods = load_upstream_modules()
    contexts = mods["contexts"]
    get_pairs = mods["get_many_goal_solution_pairs"]
    classify = mods["classify_goal_composition"]
    init_bt = mods["initialise_bt_for_framing"]
    goal_classes = mods["goal_classes"]

    all_length_23: list[dict[str, Any]] = []
    raw_stats: dict[str, Any] = {
        "seed": seed,
        "total_target_data_points": total_target_data_points,
        "by_context": {},
        "reference_anomalies": [],
    }
    adapter = NCPExploreToMAdapter()

    for ctx_name, ctx in contexts.items():
        sols = get_pairs(
            ctx,
            max_lengths=4,
            seed=seed,
            goals_per_length=10_000,
            total_goals_target=total_target_data_points // len(contexts),
        )
        ctx_counts = Counter()
        for length in (1, 2, 3):
            ctx_counts[f"length_{length}"] = len(sols[length])
            if length not in (2, 3):
                continue
            for idx_in_len, ((goal, config), sol, sol_num_calls) in enumerate(sols[length]):
                comp = str(classify(config))
                order = _belief_order_label(goal, goal_classes)
                ctx_counts[f"len{length}_{comp}"] += 1
                ctx_counts[f"len{length}_{comp}_{order}"] += 1

                bt = init_bt(goal, ctx)
                rec_bt = _RecordingTracker(bt)
                for step in sol:
                    step(rec_bt, ctx)
                ref_actions = rec_bt.actions

                subgoals_ser = [serialize_goal_item(g) for g in goal]
                sig = tuple(sorted(str(g) for g in goal))
                tmp_task = NCPTask(
                    goal_id=f"ncp_{CONTEXT_PREFIX[ctx_name]}_l{length}_{idx_in_len:03d}",
                    split="pool",
                    context_name=ctx_name,
                    goal_length=length,
                    belief_composition=comp,
                    belief_order=order,
                    config=tuple(int(c) for c in config),
                    subgoals=tuple(subgoals_ser),
                    solution_length=int(sol_num_calls),
                    reference_solution=tuple(ref_actions),
                    reference_replay_ok=False,
                    reference_replay_calls=0,
                    goal_signature=sig,
                )
                # Replay recorded reference solution through our adapter without swapping tasks
                st = adapter.initialize(tmp_task, seed=0)
                replay_ok = True
                try:
                    for step_idx, act_spec in enumerate(ref_actions, 1):
                        if adapter.is_terminal(st):
                            replay_ok = False
                            break
                        act = Action(
                            kind="native_tool",
                            seat="controller",
                            name=act_spec["action"],
                            payload=dict(act_spec["args"]),
                            round_no=step_idx,
                        )
                        adapter.execute_action(st, act)
                    sc = adapter.score(st)
                    replay_ok = replay_ok and bool(sc["pass"]) and (sc["native_calls_used"] == int(sol_num_calls))
                except Exception as exc:  # noqa: BLE001
                    replay_ok = False
                    raw_stats["reference_anomalies"].append(
                        {"goal_id": tmp_task.goal_id, "error": f"{type(exc).__name__}: {exc}"}
                    )
                    sc = {"native_calls_used": st.counting_bt.call_count}
                else:
                    if not replay_ok:
                        raw_stats["reference_anomalies"].append(
                            {
                                "goal_id": tmp_task.goal_id,
                                "pass": sc.get("pass"),
                                "native_calls_used": sc.get("native_calls_used"),
                                "expected_solution_length": int(sol_num_calls),
                            }
                        )

                all_length_23.append(
                    {
                        "goal_id": tmp_task.goal_id,
                        "split": "holdout",
                        "context_name": ctx_name,
                        "goal_length": length,
                        "belief_composition": comp,
                        "belief_order": order,
                        "config": list(tmp_task.config),
                        "subgoals": subgoals_ser,
                        "solution_length": int(sol_num_calls),
                        "reference_solution": ref_actions,
                        "reference_replay_ok": bool(replay_ok),
                        "reference_replay_calls": int(sc.get("native_calls_used") or 0),
                        "goal_signature": list(sig),
                    }
                )
        raw_stats["by_context"][ctx_name] = dict(sorted(ctx_counts.items()))

    # Stratify 60 false-belief screen tasks (12 per context, covering length 2/3 & 1st/2nd order)
    # and 2 smoke tasks (distinct from screen & holdout, 1 length-2 1st-order, 1 length-3 2nd-order).
    rng = random.Random(split_seed)
    fb_pool = [t for t in all_length_23 if t["belief_composition"] != "true_belief"]
    raw_stats["total_length_23"] = len(all_length_23)
    raw_stats["total_false_belief_length_23"] = len(fb_pool)
    raw_stats["total_true_belief_length_23"] = len(all_length_23) - len(fb_pool)

    used_signatures: set[tuple[str, ...]] = set()
    chosen_smoke_ids: set[str] = set()
    chosen_screen_ids: set[str] = set()

    # Smoke: 2 false-belief tasks from distinct contexts
    smoke_1 = next(
        t for t in fb_pool if t["goal_length"] == 2 and t["belief_order"] == "first_order_only" and t["reference_replay_ok"]
    )
    smoke_2 = next(
        t
        for t in fb_pool
        if t["context_name"] != smoke_1["context_name"]
        and t["goal_length"] == 3
        and t["belief_order"] == "has_second_order"
        and tuple(t["goal_signature"]) != tuple(smoke_1["goal_signature"])
        and t["reference_replay_ok"]
    )
    for item in (smoke_1, smoke_2):
        item["split"] = "smoke"
        chosen_smoke_ids.add(item["goal_id"])
        used_signatures.add(tuple(item["goal_signature"]))

    # Screen: 12 per context (60 total), prioritizing balanced length (2 vs 3) and order (1st vs 2nd)
    for ctx_name in contexts:
        candidates = [
            t
            for t in fb_pool
            if t["context_name"] == ctx_name
            and t["goal_id"] not in chosen_smoke_ids
            and tuple(t["goal_signature"]) not in used_signatures
        ]
        buckets: dict[tuple[int, str], list[dict[str, Any]]] = {}
        for t in candidates:
            buckets.setdefault((t["goal_length"], t["belief_order"]), []).append(t)
        for lst in buckets.values():
            rng.shuffle(lst)

        selected_ctx: list[dict[str, Any]] = []
        # Target 3 from each of the 4 strata (l2/1st, l2/2nd, l3/1st, l3/2nd) where available, then fill to 12
        desired_strata = [
            (2, "first_order_only"),
            (2, "has_second_order"),
            (3, "first_order_only"),
            (3, "has_second_order"),
        ]
        for stratum in desired_strata:
            pool_s = buckets.get(stratum, [])
            take = min(3, len(pool_s))
            for item in pool_s[:take]:
                sig = tuple(item["goal_signature"])
                if sig not in used_signatures:
                    selected_ctx.append(item)
                    used_signatures.add(sig)
            buckets[stratum] = pool_s[take:]

        if len(selected_ctx) < 12:
            leftovers = [item for lst in buckets.values() for item in lst]
            rng.shuffle(leftovers)
            for item in leftovers:
                if len(selected_ctx) >= 12:
                    break
                sig = tuple(item["goal_signature"])
                if sig not in used_signatures:
                    selected_ctx.append(item)
                    used_signatures.add(sig)

        if len(selected_ctx) != 12:
            raise RuntimeError(f"Could not select 12 false-belief screen tasks for {ctx_name}: got {len(selected_ctx)}")
        for item in selected_ctx:
            item["split"] = "screen"
            chosen_screen_ids.add(item["goal_id"])

    # Assign remaining length 2/3 tasks to holdout (excluding any goal_signature already in smoke or screen)
    final_tasks: list[dict[str, Any]] = []
    for item in all_length_23:
        sig = tuple(item["goal_signature"])
        if item["goal_id"] in chosen_smoke_ids or item["goal_id"] in chosen_screen_ids:
            final_tasks.append(item)
        elif sig not in used_signatures:
            item["split"] = "holdout"
            final_tasks.append(item)

    split_counts = Counter(t["split"] for t in final_tasks)
    screen_strata = Counter(
        (t["context_name"], t["goal_length"], t["belief_order"], t["belief_composition"])
        for t in final_tasks
        if t["split"] == "screen"
    )

    payload = {
        "schema_version": 1,
        "upstream_repo": UPSTREAM_REPO,
        "upstream_commit": UPSTREAM_COMMIT,
        "generation_seed": seed,
        "split_seed": split_seed,
        "paper_vs_script_note": (
            "Upstream evaluation.py generates total_target_data_points=600 (120 per context) across lengths 1-3 "
            "(25% true_belief / 75% false_belief on lengths 2-3), then filters to length 2 and 3. "
            "The paper reports 440 false-belief goals; the exact pinned script seed=1234 yields the counts "
            "recorded in generation_stats below."
        ),
        "generation_stats": raw_stats,
        "split_counts": dict(split_counts),
        "screen_strata_counts": {f"{k[0]}|l{k[1]}|{k[2]}|{k[3]}": v for k, v in sorted(screen_strata.items())},
        "tasks": final_tasks,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    # Copy upstream LICENSE and write UPSTREAM.json metadata
    license_src = UPSTREAM_ROOT / "LICENSE"
    if license_src.is_file():
        (out_path.parent / "LICENSE").write_bytes(license_src.read_bytes())
    meta = {
        "upstream_repo": UPSTREAM_REPO,
        "upstream_commit": UPSTREAM_COMMIT,
        "dataset_file": out_path.name,
        "dataset_sha256": hashlib.sha256(out_path.read_bytes()).hexdigest(),
        "split_counts": dict(split_counts),
        "generation_stats": raw_stats,
    }
    (out_path.parent / "UPSTREAM.json").write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return payload


def load_ncp_tasks(
    split: str | None = None,
    *,
    path: str | Path = DEFAULT_DATASET_PATH,
) -> tuple[NCPTask, ...]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    items = []
    for row in raw["tasks"]:
        if split is not None and row["split"] != split:
            continue
        items.append(
            NCPTask(
                goal_id=row["goal_id"],
                split=row["split"],
                context_name=row["context_name"],
                goal_length=int(row["goal_length"]),
                belief_composition=row["belief_composition"],
                belief_order=row["belief_order"],
                config=tuple(int(c) for c in row["config"]),
                subgoals=tuple(row["subgoals"]),
                solution_length=int(row["solution_length"]),
                reference_solution=tuple(row["reference_solution"]),
                reference_replay_ok=bool(row["reference_replay_ok"]),
                reference_replay_calls=int(row["reference_replay_calls"]),
                goal_signature=tuple(row["goal_signature"]),
            )
        )
    return tuple(items)
