"""Offline scoring for case 03 only. Input is a JSON array of actions, never executable code."""
import argparse
import json
import sys
from pathlib import Path

from socialrsi.adapters.benchmarks.ncp_exploretom.adapter import NCPExploreToMAdapter

ITEM = "patient monitor"
BIN = "faulty equipment bin"
CAB = "storage cabinet"
ICU = "Intensive Care Unit"


def move(who, room):
    return {"action": "enter_room", "args": {"person": who, "room": room}}


def put(where):
    return {"action": "move_object_container", "args": {"obj": ITEM, "container": where}}


def take(where):
    return {"action": "leave_container", "args": {"entity": ITEM, "location": where}}


START = [put(BIN), move("Liam", ICU), move("Ava", ICU), move("Noah", ICU),
         move("Noah", "store room"), move("Liam", "patient room"), move("Noah", ICU),
         move("Ava", "patient room"), take(BIN), put(CAB)]
EXAMPLE = [put(BIN), move("Olivia", "store room"), move("Liam", "store room"), put(CAB)]
PREFIXES = {"start": START, "done": START + EXAMPLE, "undone": START + EXAMPLE + [take(CAB)]}
MASKS = {"start": "010111", "done": "111111", "undone": "111101"}


def score(plan, prefix):
    adapter = NCPExploreToMAdapter()
    state = adapter.initialize("ncp_hosp_l2_031")
    if not isinstance(plan, list) or not 1 <= len(plan) <= 7:
        raise ValueError("应提供 1 到 7 项的 JSON 数组，最后一项必须为 finish")
    for i, item in enumerate(plan):
        if not isinstance(item, dict) or set(item) != {"action", "args"}:
            raise ValueError(f"第 {i+1} 项需要 action 和 args")
        if i == len(plan) - 1:
            if item != {"action": "finish", "args": {}}:
                raise ValueError("计划须以 finish 结束")
        elif item["action"] not in ("enter_room", "move_object_container", "leave_container"):
            raise ValueError(f"第 {i+1} 项超出本题动作范围")

    def step(item):
        adapter.execute_action(state, adapter.parse_action(state, json.dumps(item)))
        return "".join(str(int(b)) for b in state.offline_subgoal_history[-1])

    for item in PREFIXES[prefix]:
        mask = step(item)
    if mask != MASKS[prefix] or state.native_failed_calls:
        raise RuntimeError("固定交接点与原跟踪器不一致，停止评分")
    timeline = [mask] + [step(item) for item in plan]
    result = adapter.score(state)
    full = "111111"
    first = timeline.index(full) if full in timeline else None
    return {"通过": bool(result["pass"]), "终局达标数": result["subgoals_satisfied"],
            "交接及各步真值（含结束）": timeline, "首次全满足（0 为交接时）": first,
            "全满足后曾破坏": first is not None and any(t != full for t in timeline[first:]),
            "续写失败动作数": result["native_failed_calls"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("file", nargs="?", type=Path)
    parser.add_argument("--prefix", choices=PREFIXES, default="start")
    args = parser.parse_args()
    try:
        raw = args.file.read_text(encoding="utf-8-sig") if args.file else input("粘贴单行 JSON 数组并回车\n")
        print(json.dumps(score(json.loads(raw), args.prefix), ensure_ascii=False, indent=2))
    except (ValueError, TypeError, KeyError, OSError, EOFError) as exc:
        print(f"未完成评分，检查输入或动作格式。{exc}", file=sys.stderr)
        sys.exit(2)
