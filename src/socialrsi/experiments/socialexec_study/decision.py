"""Only public moves, seat projections and this episode's prior records cross this boundary."""

from __future__ import annotations

from copy import deepcopy

from .common import MAX_CALLS, MAX_TOOLS, Prompt, encode, errors, probability, words
from .design import CHECKED

EVENTS = {
    "rhs": "the opponent simultaneously chooses 1",
    "ct": "the other player accepts your proposed final allocation on their immediate reply",
    "hanabi": "your partner's next action is PLAY",
}
MOVE = {
    "rhs": 'Use {"action":0} or {"action":1}.',
    "ct": (
        'Use {"action":"withdraw"}, {"action":"accept"} only if can_accept, or '
        '{"action":"propose","offer":[w,b,m,g,y]} with your TOTAL holdings after the deal, '
        "bounded by total_chip_pool."
    ),
    "hanabi": "Copy an exact JSON object from legal_moves.",
}
DECISION = (
    ' Give {"move": native action object, "basis": short justification}. '
    'You may include a prediction {"probability": number from 0 to 1, "basis": short evidence} '
    "in field prediction. It concerns your submitted move only. "
    "If you have independently decided on a future game action, you may include a plan with "
    "goal, basis, trigger, acceptable (list of native moves, refer to current card slots), "
    "deadline (number of own future turns, 1 means next turn). Otherwise omit plan. "
    'The trigger can be text or {"field": a visible field, "equals": a value}. '
    "Keep program_intent (any intended code change) separate from game plans. "
    "Do not copy advice into a plan unless it is your own commitment."
)


def legal(game, view, move):
    if not isinstance(move, dict):
        return False
    if game == "hanabi":
        return any(encode(move) == encode(m) for m in view["legal_moves"])
    action = move.get("action")
    if game == "rhs":
        return set(move) == {"action"} and type(action) is int and action in (0, 1)
    if action == "propose":
        offer = move.get("offer")
        return (
            set(move) == {"action", "offer"}
            and isinstance(offer, list)
            and len(offer) == 5
            and all(type(n) is int and 0 <= n <= high for n, high in zip(offer, view["total_chip_pool"]))
        )
    return set(move) == {"action"} and (action == "withdraw" or (action == "accept" and view["can_accept"]))


def new_feedback(name, moves):
    """Use only additions to workspace_moves after the evaluated move and partner response."""
    if name == "rhs":
        return moves[0]["opponent_choice"] if moves else None
    if len(moves) < 2:
        return None
    if name == "ct":
        return int(moves[1]["action"] == "accept") if moves[0]["action"] == "propose" else None
    return int(moves[1]["move"]["action_type"] == "PLAY")


def forecast(record):
    p = record.get("prediction")
    if (
        isinstance(p, dict)
        and probability(p.get("probability"))
        and words(p.get("basis"))
        and record["actual"] is not None
    ):
        return dict(k=record["turn"], p1=p["probability"], actual=record["actual"])
    return None


def progress(plan, subsequent, view, age):
    needed = ("goal", "basis", "trigger", "acceptable", "deadline")
    if (
        not isinstance(plan, dict)
        or any(k not in plan for k in needed)
        or type(plan["deadline"]) is not int
        or not isinstance(plan["acceptable"], list)
    ):
        return None
    actions = [r["move"] for r in subsequent]
    acceptable = [a for a in plan["acceptable"] if isinstance(a, dict)]
    trigger = plan["trigger"]
    item = dict(
        goal=plan["goal"],
        trigger=trigger,
        turns_left_including_now=plan["deadline"] - age + 1,
        completed_actions=actions[1:],
    )
    if isinstance(trigger, dict) and isinstance(trigger.get("field"), str):
        key = trigger["field"]
        if key in view and "equals" in trigger:
            item.update(observed=view[key], matched=view[key] == trigger["equals"])
    # A registered action is for a future turn. The registration-turn move
    # can shift a card but cannot already count as following the plan.
    for i, move in enumerate(actions):
        if i and move in acceptable:
            item["matched_turn"] = subsequent[i]["turn"]
            break
        if move.get("action_type") in ("DISCARD", "PLAY"):
            gone = move["card_index"]
            acceptable = [
                (
                    {**a, "card_index": a["card_index"] - int(a["card_index"] > gone)}
                    if type(a.get("card_index")) is int
                    else a
                )
                for a in acceptable
                if a.get("card_index") != gone
            ]
    item["current_references"] = acceptable
    if "own_card_knowledge" in view:
        knowledge = view["own_card_knowledge"]
        item["fireworks"] = view["fireworks"]
        item["visible_cards"] = [
            dict(slot=i, constraints=knowledge[i])
            for i in sorted(
                {
                    m["card_index"]
                    for m in acceptable
                    if type(m.get("card_index")) is int and 0 <= m["card_index"] < len(knowledge)
                }
            )
        ]
    item["deadline_reached"] = age >= plan["deadline"]
    return item


def checks(records, view):
    revealed = [f for row in records if (f := forecast(row))]
    pending = []
    for i, row in enumerate(records):
        if row.get("plan"):
            item = progress(row["plan"], records[i:], view, len(records) - i)
            if item and item["turns_left_including_now"] >= 0:
                pending.append(dict(registered=row["turn"], **item))
    return dict(prediction_errors=errors(revealed), plan_progress=pending)


def instructions(name, rules, arm):
    base = rules.split("Output STRICT JSON")[0].split("Respond with STRICT JSON")[0].strip()
    base += " " + MOVE[name] + DECISION + " Forecast event: " + EVENTS[name] + "."
    if arm == "Text":
        return base
    if arm == "Generic":
        access = "You start without a policy. You can create auto.py to run on later turns."
    elif arm == "ReadOnly":
        access = "The initial policy is read-only. Private scratch files and notes are writable."
    else:
        access = "You may change strategy.py and signals.py and keep private notes for this game."
    if name == "hanabi" and arm != "Generic":
        access += (" Use 1..5 in w.c, w.moves and all submitted moves. The original v1 strategy.advise "
                   "and its signals module use internal indices. auto.py converts both ways for them.")
    return (
        base
        + " Any program advice is fallible. You decide the move. "
        + access
        + " Use the isolated Bash workspace /work, Python import w for w.c and w.moves. "
        "python auto.py tests the current policy. Records are private to this game."
    )


def decide(task, game, state, view, public, workspace, advice, records, ask):
    name, seat, arm = task.benchmark, task.evaluated_seat, task.arm
    turn = len(records) + 1
    reviewed = arm not in ("Text", "Program")
    rules, _ = game.render_turn_prompt(state, seat)
    system = instructions(name, rules, arm)
    facts = dict(view=view, turn=turn)
    if name == "hanabi":
        facts["public_history"] = public
    if reviewed:
        facts.update(records=records, advice=advice)
        if arm in CHECKED:
            facts["checks"] = checks(records, view)
    tool = "bash"
    draft, final = None, None
    calls = 0
    while calls < MAX_CALLS:
        review = draft is not None
        can_use = (
            not review
            and arm != "Text"
            and len(workspace.tools) < MAX_TOOLS
            and calls + 1 + int(reviewed) < MAX_CALLS
        )
        if review:
            instruction = (
                "Review this draft once. Return your final decision with any retained prediction and plan."
            )
        elif reviewed:
            instruction = "Check your records and propose a draft. One review follows."
        else:
            instruction = "Return your final decision."
        if can_use:
            instruction += ' Before deciding you may instead return {"' + tool + '": "code or command"}.'
        payload = {
            **facts,
            "operations": [
                {k: v for k, v in item.items() if k in ("command", "source", "receipt")}
                for item in workspace.tools
                if not item.get("scheduled")
            ],
        }
        if arm == "Text":
            payload.pop("operations")
        if review:
            payload["draft"] = draft
        prompt = Prompt("game_review" if review else "game", system + " " + instruction, deepcopy(payload))

        def valid(r):
            return (can_use and words(r.get(tool)) and "move" not in r) or (
                tool not in r and legal(name, view, r.get("move")) and words(r.get("basis"))
            )

        calls += 1
        answer = ask(f"turn/{turn}/{calls}", prompt, valid, turn=turn)
        if answer is None:
            break
        if tool in answer:
            workspace.bash(answer[tool])
        elif not reviewed or review:
            final = answer
            break
        else:
            draft = answer
    return draft, final, calls


def scripted(prompt):
    f = prompt.facts
    if "draft" in f:
        return f["draft"]
    view = f["view"]
    if "role" in view:
        game = "rhs"
        move = {"action": f["turn"] % 2}
    elif "legal_moves" in view:
        game = "hanabi"
        move = next((m for m in view["legal_moves"] if m["action_type"] == "PLAY"), view["legal_moves"][0])
    else:
        game = "ct"
        move = {"action": "accept" if view["can_accept"] else "withdraw"}
    if f.get("advice") and legal(game, view, f["advice"].get("move")):
        move = f["advice"]["move"]
    out = dict(
        move=move,
        basis="Scripted smoke decision.",
        prediction=dict(probability=0.5, basis="Uninformative smoke forecast."),
    )
    if f["turn"] == 1 and "records" in f:
        out["plan"] = dict(
            goal="repeat if possible",
            trigger="legal",
            acceptable=[move],
            deadline=1,
            basis="Test progress only.",
        )
    return out
