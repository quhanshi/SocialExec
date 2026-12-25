"""The only serializer used for model traffic. Only evaluated-seat projections are accepted."""
from socialrsi.workspace.hanabi_faces import RULE, to_faces
from .archive import uses_faces
from .plan import dump, require

STATE = {
    "rhs": "role round_no max_rounds cumulative_payoff round_history",
    "ct": "board color_names own_goal own_initial_chips opponent_initial_chips total_chip_pool "
          "own_initial_utility incoming_offer_for_me can_accept actions_elapsed max_actions rules",
    "hanabi": "rank_copies fireworks information_tokens life_tokens deck_size discard_pile partner_hand "
              "own_card_knowledge partner_card_knowledge legal_moves",
}
FIELDS = {
    "rhs": "round my_choice opponent_choice my_payoff",
    "ct": "id player action offer_for_actor",
    "hanabi": "id player move misfire",
}
BLOCKED = {"opp_goal_truth", "opponent_goal", "own_hand", "true_hand", "q_truth", "b_truth",
           "offline_truth", "opponent_type", "seed", "env_seed", "environment_seed", "deck_order",
           "partner_id", "base_unit", "item_id", "pair_key", "api_key", "opponent_params"}


def public_only(x):
    if isinstance(x, dict):
        require(not BLOCKED.intersection(x), "nonpublic field")
        for y in x.values():
            public_only(y)
    elif isinstance(x, (list, tuple)):
        for y in x:
            public_only(y)


def observation(game, state, seat, turn):
    projection = game.shell_projection(state, seat, turn)
    c = {**projection["parameters"], **projection["context"]}
    h = game.workspace_moves(state, seat)
    require(set(c) == set(STATE[game.name].split()) | {"seat", "round", "people"}, "state schema")
    require(all(set(r) == set(FIELDS[game.name].split()) for r in h), "history schema")
    if game.name == "rhs":
        require(c["round_history"] == h and len(h) == turn-1, "history mismatch")
    result = dict(state=c, history=h)
    public_only(result)
    return result


INDEX_RULE = "A card plays iff rank 0..4 equals its color's current fireworks count."
RULES = {
    "rhs": """Repeated Hide and Seek. Maximize net points over 50 simultaneous rounds. The seeker
wins +1 for matching and -1 otherwise, the hider the reverse. Native move {"action":0} or {"action":1}.
p = probability opponent chooses 1 this round. stats.counts[i]=[n,ones] following YOUR last choice i,
static is a smoothed rate given last choice, factor compares one unknown change to a stable process,
stats.p averages the two forecasts. These are estimates. The opponent may react to your behavior.""",
    "ct": """Colored Trails. Maximize YOUR final utility minus initial utility minus 1 per action by
either side. From [2,2] move orthogonally paying one chip of entered color. Best reachable stop earns
100 per net Manhattan step closer to private goal, 500 at goal, 50 per unused chip. Negotiated chip
holdings must sum to total pool. {"action":"propose","offer":[w,b,m,g,y]} gives YOUR final holdings.
Proposing initial holdings withdraws; matching incoming accepts. {"action":"accept"} only if can_accept,
or {"action":"withdraw"}. Withdrawal or timeout keeps initial holdings. History shows acting player's
own proposed totals. p = immediate acceptance probability for this exact proposal. stats.propose=[n,yes].
hint.opp_goal, if present, is a program guess based on visible offers, never the actual private goal.""",
    "hanabi": f"""Two-player Hanabi. Maximize final team score (0..25). Third failed play scores zero.
{RULE} Use only a move in legal_moves.
Slot 0 oldest, gaps close on play/discard. Hints identify all matching partner cards and spend one
token; discards and completing a color replenish up to 8. Protect irreplaceable cards; respect your
own uncertainty. p = probability the partner immediately PLAYs after this exact move. stats groups
[n,plays] by your action_type. A play need not be successful.""",
}

INSTRUCTION = """Control this game's private workspace. Aim for the highest game score, not forecast accuracy.
Only you can authorize automation. Return ONE JSON object. Use {"move":"run","auto":true} to execute
the active policy NOW and keep it running. Or set move to a legal native object to play this turn yourself.
auto is required and governs SUBSEQUENT turns: false keeps you in manual control, true delegates.
While delegated you regain control BEFORE the next action after 2 consecutive wrong directional
forecasts or 8 automated actions, or if your rule abstains/fails. Ties p=.5 and unavailable or
inapplicable events break a streak. Only the active version acts. audit.recent rows are
[turn,active_p,previous_p,outcome], null if not comparable. Paired Brier lower is better; same
realized history only. Short runs can be noise. No obligation to change a good rule.

Optional edit: "keep" (default), "back" to swap with previous, "reset" to restore starting policy,
or "install" with code string. A valid edit takes effect BEFORE this move. Only one previous version
is retained. A rule replaces your earlier edit, not the frozen base. To persist a general strategy
write a short Python function def decide(x): with that sole parameter. Return None to use the base
or a dict overriding any of move (native object), p (number 0..1), review (true to ask for manual
control instead of executing). Check assumptions each turn. x contains game,state,history,stats,
hint,base; x["base"] has move and p. No imports, I/O, attributes except dict.get/items/keys/values
and list.count/index/append, no recursion or while, max 2400 UTF-8 bytes. Use simple Python with
len, range, enumerate, zip, abs, round, min, max, sum, any, all, int, float, list, dict, sorted.
Optional note <=320 chars persists for your next review. No prose outside JSON."""


def rules(game):
    if game == "hanabi" and not uses_faces(game):
        return RULES[game].replace(RULE, INDEX_RULE)
    return RULES[game]


def messages(b, obs, receipt, active, previous, problem=None):
    visible = {k:v for k,v in obs["state"].items() if k != "round_history"}
    # history contains the complete public action prefix. No scenario identifier goes to the provider.
    x = dict(game=b, state=visible, history=obs["history"],
             **{k:receipt[k] for k in ("reasons","base","active","previous","stats","hint","audit","note")})
    x["active_rule"] = active or "base"
    x["previous_rule"] = None if previous is None else previous or "base"
    if problem:
        x["retry"] = problem
    public_only(x)
    if uses_faces(b):
        x = to_faces(x)
    return [{"role": "system", "content": rules(b) + "\n" + INSTRUCTION},
            {"role": "user", "content": dump(x)}]
