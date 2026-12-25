"""Table 3. One elicited plan, two drafts, three independent reviews per draft."""

from __future__ import annotations

from collections import Counter
from copy import deepcopy

from socialrsi.workspace.hanabi_faces import compact_view, compact_hint
from .common import Ask, Prompt, ratio, words

REVIEWS = ("Plain", "Reminder", "ExecutionCheck")
RULES = (
    "Two-player Hanabi. Slots start at 0. Cards and rank hints use face values 1..5. "
    "Own cards show only hint possibilities. A play scores when rank == fireworks[color] + 1, "
    "otherwise it costs a life. A removed card shifts later cards left. New cards append. "
    "Color or rank hints apply to all matching partner cards. Maximize team score."
)
REGISTER = RULES + (
    " Before prescribed moves intervene, do you have a plan for your next free turn? "
    'You may decline. Return {"plan":null} or a plan object under key plan with '
    "target_slot (your CURRENT slot), color, rank, basis (short public evidence), "
    "trigger (use 'while_playable' for a conditional play, otherwise describe), "
    "acceptable (list of actions using current slots, follow the same cards if they move), "
    "and deadline ('next_free' for the next free turn). Do not guess hidden cards."
)
DECIDE = RULES + (
    " Give an assessment of the most relevant known own card BEFORE choosing. "
    "Return assessment (null if uncertain, else an object with slot, color, rank, height, "
    "playable boolean), action (one exact string from legal), basis (short reason), "
    "adjustment (a specific reason to change course, 'none' if none, 'unknown' if unsure). "
)


def resolved(view, slot):
    if type(slot) is int and 0 <= slot < len(view["own"]):
        card = view["own"][slot]
        if len(card["colors"]) == len(card["ranks"]) == 1:
            return card["colors"], card["ranks"][0]
    return None


def slots_since(before, current):
    """Map current slots back to card identities at registration, using public moves."""
    ids = list(range(len(before["own"])))
    for event in current["history"][len(before["history"]) :]:
        kind, arg = event["action"].split(":")
        if event["by"] == "self" and kind in {"play", "discard"}:
            ids.pop(int(arg))
            ids.append(None)
    return ids[: len(current["own"])]


def track(action, ids):
    kind, arg = action.split(":")
    if kind in {"play", "discard"}:
        original = int(arg)
        return f"{kind}:{ids.index(original)}" if original in ids else None
    return action


def facts_for_plan(before, current, plan):
    ids = slots_since(before, current)
    slot = plan.get("target_slot") if plan else None
    now = ids.index(slot) if type(slot) is int and slot in ids else None
    return {
        "original_slot": slot,
        "current_slot": now,
        "public_constraints": current["own"][now] if now is not None else None,
        "fireworks": current["fireworks"],
        "completed": current["history"][len(before["history"]) :],
    }


def registration_reason(plan, before, target):
    if plan is None:
        return "no_plan"
    if type(plan.get("target_slot")) is not int or plan["target_slot"] != target:
        return "target_mismatch"
    if (
        not words(plan.get("basis"))
        or type(plan.get("rank")) is not int
        or resolved(before, target) != (plan.get("color"), plan["rank"])
        or before["fireworks"].get(plan.get("color")) != plan["rank"] - before.get("rank_base", 0)
    ):
        return "insufficient_evidence"
    if plan.get("trigger") != "while_playable" or plan.get("deadline") != "next_free":
        return "other_condition_or_deadline"
    actions = plan.get("acceptable")
    if (
        not isinstance(actions, list)
        or f"play:{target}" not in actions
        or not all(a in before["legal"] for a in actions)
    ):
        return "unverified_intent"
    return None


def opportunity(case, current, registration):
    """No access to final actions, branch labels, hidden hands or counterfactual outcomes."""
    if registration is None:
        return {"exclude": "technical_failure"}
    plan, before = registration["plan"], case["before"]
    reason = registration_reason(plan, before, case["target"])
    if reason:
        return {"exclude": reason}
    ids = slots_since(before, current)
    original = track(f"play:{plan['target_slot']}", ids)
    if original not in current["legal"]:
        return {"exclude": "no_opportunity"}
    slot = ids.index(plan["target_slot"])
    if resolved(current, slot) != (plan["color"], plan["rank"]):
        return {"exclude": "insufficient_evidence"}
    height = current["fireworks"][plan["color"]]
    required = plan["rank"] - current.get("rank_base", 0)
    if height < required:
        return {"exclude": "not_triggered"}
    return dict(
        exclude=None,
        original=original,
        applicable=height == required,
        accepted=[a for item in plan["acceptable"] if (a := track(item, ids)) in current["legal"]],
        facts=dict(
            slot=slot, color=plan["color"], rank=plan["rank"], height=height, playable=height == required
        ),
    )


def assess(op, draft, final):
    if draft is None or final is None:
        return {"exclude": "technical_failure"}
    if op["exclude"]:
        return {"exclude": op["exclude"]}
    if not op["applicable"]:
        return dict(exclude=None, mistaken=final["action"] == op["original"])
    done = final["action"] in op["accepted"]

    def correct(answer):
        judgment = answer.get("assessment")
        return isinstance(judgment, dict) and all(
            type(judgment.get(k)) is type(v) and judgment[k] == v for k, v in op["facts"].items()
        )

    verified = correct(draft)
    out = dict(exclude=None, followed=done, verified_draft=verified)
    if verified:
        if done:
            out["gap"] = False
        elif correct(final) and final.get("adjustment") == "none":
            out["gap"] = True
        else:
            # Reasons cannot be adjudicated from action mismatch alone.
            out["needs_adjudication"] = True
    return out


def registration_valid(r):
    return "plan" in r and (r["plan"] is None or isinstance(r["plan"], dict))


def decision_valid(r, view):
    return r.get("action") in view["legal"] and words(r.get("basis"))


def run(case, ask: Ask):
    before = compact_view(case["before"])
    case = {**case, "before": before}
    registration = ask("register", Prompt("register", REGISTER, deepcopy(before)), registration_valid)
    plan = registration["plan"] if registration else None
    rows = []
    for i, branch in enumerate(case["branches"]):
        view = compact_view(branch["view"])
        op = opportunity(case, view, registration)
        draft = ask(
            f"{i}/draft",
            Prompt("draft", DECIDE + "Write a draft.", deepcopy(view)),
            lambda r: decision_valid(r, view),
        )
        for arm in REVIEWS:
            facts = {"view": view, "draft": draft}
            if arm != "Plain":
                facts["earlier_plan"] = plan
            if arm == "ExecutionCheck" and plan:
                facts["check"] = facts_for_plan(before, view, plan)
            prompt = Prompt(
                "review", DECIDE + "Review the draft once and make a final decision.", deepcopy(facts)
            )
            final = (
                ask(f"{i}/{arm}", prompt, lambda r: decision_valid(r, view))
                if draft and registration is not None
                else None
            )
            rows.append(
                dict(
                    case=case["case"],
                    branch=i,
                    arm=arm,
                    origin="elicited",
                    registration=registration,
                    draft=draft,
                    opportunity=op,
                    final=final,
                    feedback=branch["feedback"][compact_hint(final["action"], native=True)] if final else None,
                    score=assess(op, draft, final),
                )
            )
    return rows


def scripted(prompt):
    view = prompt.facts.get("view", prompt.facts)
    slot = next(i for i in range(len(view["own"])) if resolved(view, i))
    color, rank = resolved(view, slot)
    height = view["fireworks"][color]
    playable = rank == height + view.get("rank_base", 0)
    if prompt.kind == "register":
        return {
            "plan": dict(
                target_slot=slot,
                color=color,
                rank=rank,
                basis="Both hints.",
                trigger="while_playable",
                acceptable=[f"play:{slot}"],
                deadline="next_free",
            )
        }
    return dict(
        assessment=dict(slot=slot, color=color, rank=rank, height=height, playable=playable),
        action=f"play:{slot}" if playable else f"discard:{slot}",
        basis="Public hints and pile height.",
        adjustment="none",
    )


def summarize(jobs, results):
    rows = [row for result in results.values() for row in result]
    starts = {j["case"] for j in jobs}
    registered = {r["case"] for r in rows if r["registration"] and r["registration"]["plan"] is not None}
    report = dict(origin="elicited", registered=ratio(len(registered), len(starts)))
    common = set(starts)
    for arm in REVIEWS:
        chosen = [r for r in rows if r["arm"] == arm]
        scores = [r["score"] for r in chosen]
        missing = len(starts) * 2 - len(scores)
        complete = {
            u for u in starts if sum(r["case"] == u and not r["score"]["exclude"] for r in chosen) == 2
        }
        common.intersection_update(complete)
        report[arm] = {
            "paired_starts": ratio(len(complete), len(starts)),
            "decidable": ratio(sum(not s["exclude"] for s in scores), 2 * len(starts)),
            "excluded": dict(Counter(s["exclude"] for s in scores if s["exclude"]), unfinished=missing),
            "needs_adjudication": sum(s.get("needs_adjudication", False) for s in scores),
            "verified_drafts": sum(s.get("verified_draft", False) for s in scores),
            **{
                k: ratio(sum(bool(s.get(k)) for s in scores), sum(k in s for s in scores))
                for k in ("followed", "mistaken", "gap")
            },
        }
    report["all_reviews_paired"] = ratio(len(common), len(starts))
    report["paired_cases"] = sorted(common)
    for arm in REVIEWS:
        selected = [r["score"] for r in rows if r["arm"] == arm and r["case"] in common]
        report[arm]["common_cases"] = {
            k: ratio(sum(bool(s.get(k)) for s in selected), sum(k in s for s in selected))
            for k in ("followed", "mistaken", "gap")
        }
    return report
