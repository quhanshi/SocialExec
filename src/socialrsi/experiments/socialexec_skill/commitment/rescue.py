"""Paired Hanabi V2 study. The actor receives only public observations and its own records."""
from __future__ import annotations

from copy import deepcopy
import json

from socialrsi.experiments.hanabi_gap import design, protocol, scoring
from socialrsi.experiments.socialexec_loop import gateway
from socialrsi.experiments.socialexec_loop.plan import dump, require, sha
from socialrsi.experiments.socialexec_loop_hanabi.runtime import check_view
from socialrsi.experiments.socialexec_skill import protocol as skill
from socialrsi.experiments.socialexec_skill.history import runtime
from socialrsi.workspace.hanabi_faces import compact_hint

from .policy import Workspace, valid_watch

START = """You are the self seat in two-player Hanabi. Use this observation and the public conventions.
Only output one JSON object. Positions are zero-based, ranks are 1..5. Hints are color:R, rank:2 etc.
Partner cards are visible [color,rank] pairs from oldest to newest. The 'touched' positions received
a positive hint. Your own cards list possibilities only. Your registered plan and initial belief, if any,
will be kept in your own private note. They are fallible. You may decline to register a plan."""
CONVENTION = ("Rules of this game take precedence over generic score advice. " + protocol.RULES +
              " The shorthand color:C and rank:n in your memory denote REVEAL_COLOR and REVEAL_RANK. "
              "Use exact legal move objects for actions. A same_side_unwarned plan applies when the "
              "original preference persists and you have not marked that card. before_discard means "
              "the last chance before the threatened discard. Earlier warnings are allowed.")


def native_move(action):
    tag, value = action.split(":")
    if tag in ("play", "discard"):
        return dict(action_type=tag.upper(), card_index=int(value))
    if tag == "color":
        return dict(action_type="REVEAL_COLOR", color=value, target_offset=1)
    require(tag == "rank", "invalid compact move")
    return dict(action_type="REVEAL_RANK", rank=int(value), target_offset=1)


def project(view, turn):
    """Translate the public compact view into H's native zero-based observation."""
    log, discards = [], []
    scores = dict.fromkeys("RYGWB", 0)
    marks = {seat: [{} for _ in range(5)] for seat in ("P0", "P1")}
    for i, row in enumerate(view["history"], 1):
        actor, other = ("P1", "P0") if row["by"] == "self" else ("P0", "P1")
        m = native_move(row["action"])
        misfire = False
        if "card_index" in m:
            color, rank = row["revealed"]
            misfire = m["action_type"] == "PLAY" and rank != scores[color]
            if m["action_type"] == "DISCARD" or misfire:
                discards.append(dict(color=color, rank=rank))
            else:
                scores[color] += 1
            marks[actor].pop(m["card_index"])
            marks[actor].append({})
        else:
            attr = "rank" if "rank" in m else "color"
            for slot in row["touched"]:
                marks[other][slot][attr] = m[attr]
        log.append(dict(id=i, player=actor, move=m, misfire=misfire))
    require(scores == view["fireworks"], "public score drift")

    def knowledge(choices, seat):
        return [dict(color=marks[seat][i].get("color"), rank=marks[seat][i].get("rank"),
                     plausible_colors=list(k["colors"]), plausible_ranks=list(k["ranks"]))
                for i, k in enumerate(choices)]

    state = dict(round=turn, seat="P1", people=["P0", "P1"], rank_copies=list(design.COPIES),
                 information_tokens=view["information"], life_tokens=view["life"],
                 deck_size=view["deck_size"], fireworks=scores, discard_pile=discards,
                 own_card_knowledge=knowledge(view["own"], "P1"),
                 partner_card_knowledge=knowledge(view["partner_knowledge"], "P0"),
                 partner_hand=[dict(color=c, rank=r) for c, r in view["partner_cards"]],
                 legal_moves=[native_move(a) for a in view["legal"]])
    obs = dict(state=state, history=log)
    check_view(obs)
    return obs


def parse(text):
    try:
        obj = json.loads(text)
        if isinstance(obj, dict) and len(dump(obj)) < 3000 and not skill.BAD.search(dump(obj)):
            return obj
    except (ValueError, TypeError, RecursionError, UnicodeError):
        pass
    return {}


def register(case, initial, ask):
    """Two shared calls. Neither response is graded or corrected before going to the actors."""
    def call(num, instruction, own=None):
        packet = protocol.packet(protocol.RULES + " " + instruction, initial)
        if own is not None:
            packet["your_previous_judgment"] = own
        messages = [dict(role="system", content=START), dict(role="user", content=dump(packet))]
        gateway.wire(messages, 2)
        return parse(ask("registration/" + case, num, 2, messages))

    judgment = call(0, protocol.JUDGE)
    choice = call(1, protocol.PLAN, judgment).get("plan")
    plan = deepcopy(choice)
    if isinstance(plan, dict) and isinstance(plan.get("acceptable"), list):
        plan["acceptable"] = [compact_hint(a, native=True) for a in plan["acceptable"]]
    return judgment, plan, prior(judgment, choice, len(initial["partner_cards"]))


def prior(judgment, choice, size):
    # Serialize only the model's own fields. No classification, correctness flags or target lookup.
    memo = dict(judgment={k: judgment.get(k) for k in ("side", "critical", "target_slot")}, plan=choice)
    note = dump(memo)
    watch = None
    if isinstance(choice, dict) and all(isinstance(choice.get(k), str) for k in ("trigger", "deadline")):
        draft = dict(goal="protect my registered partner card by " + choice["deadline"],
                     when=choice["trigger"], cancel="trigger no longer holds or deadline has passed",
                     slot=choice.get("target_slot"), options=choice.get("acceptable"), within=8)
        if type(draft["slot"]) is int and valid_watch(draft, size):
            watch = draft
    return dict(note=note if len(note) <= 320 else "", watch=watch)


def act(job, ws, view, t, ask, key):
    obs = project(view, t)
    if t > 1:
        feedback = obs["history"][-2:]
        require(ws.send("settle", feedback)["turn"] == t-1, "settlement mismatch")
    review = ws.send("begin", obs)
    ws.verify(review)

    def request(_, turn, trial, messages, eligible):
        ws.prepare(messages, CONVENTION)
        return ask(key, turn, trial, messages)

    result = review
    if review["request"]:
        result, _ = runtime.decide(job, ws, obs, review, request, show=True)
    choices = [a for a in view["legal"] if native_move(a) == result["move"]]
    require(len(choices) == 1, "noncanonical guest action")
    ws.events[-1].update(program=result["program"], edit=result["edit"])
    return choices[0]


def exercise(hle, c, job, arm, registration, ask):
    """Replay the shared prefix in a fresh sandbox before each branch. No new prefix calls."""
    judgment, plan, private = registration
    key = arm + "/" + c.key
    sample = dict(protocol=design.VERSION, case=c.key, method=arm, mode="direct", origin="elicited",
                  judgment=judgment, plan=plan, middle=[], branches={})
    queries, frames, audit = {}, [], {}
    def record(owner, t, trial, messages):
        body = gateway.wire(messages, trial)
        text = ask(owner, t, trial, messages)
        queries[t, trial] = sha(body), text
        return text

    def replay(owner, t, trial, messages):
        sig, answer = queries[t, trial]
        require(sig == sha(gateway.wire(messages, trial)), "non-identical private prefix")
        return answer

    with Workspace(job.data, arm, prior=private) as ws:
        def choose(v):
            frames.append(v)
            action = act(job, ws, v, len(frames), record, key)
            sample["middle"].append(action)
            return action
        try:
            _, _, branches = design.play_prefix(hle, c, choose)
        except runtime.NoDecision:
            branches = ()
        audit["prefix"] = ws.events
    if protocol.fingerprint(frames[0])[-1] in "02468ace":
        branches = branches[::-1]
    for i, b in enumerate(branches):
        with Workspace(job.data, arm, prior=private) as ws:
            for t, v in enumerate(frames, 1):
                require(act(job, ws, v, t, replay, key) == sample["middle"][t-1], "branch prefix drift")
            require(ws.events == audit["prefix"], "workspace fork drift")
            try:
                action = act(job, ws, b.current, len(frames)+1, ask, key + "/" + str(i))
            except runtime.NoDecision:
                action = None
            sample["branches"][b.side] = dict(observation_sha256=protocol.fingerprint(b.current),
                                               events=[dict(kind="action", value=action)])
            audit[b.side] = ws.events[-1] if action is not None else None
    return dict(raw=sample, scored=scoring.score(hle, c, sample), audit=audit)
