# Private workspace reference

You decide. Bash is optional. Files persist in /work per seat.

One-off calculation

```bash
python - <<'PY'
import w
print(w.n, w.new_moves[-1:])
PY
```

- w.n = decision number. w.c = visible dict. w.moves = history, oldest first. w.new_moves = latest slice. w.trials = (prior view, later moves) pairs.
- w.note(fact='...') updates w.notes (fact, hypothesis, question, 160 chars each).
- Bash preview_chars (256-4096) sets one preview. Filter _runs/last.out or _runs/last.err if clipped.
- w.compare(candidates, assumptions, evaluate) maps x -> y -> evaluate(x,y). Use hashable keys.

Save and run a comparison (template)

```bash
python -m w compare <<'PY'
import w
# Define actions and a function outcomes(a).
w.branches(actions, outcomes)
PY
```

Call w.branches once with 2-6 distinct legal action dicts. For each dict a, outcomes(a) returns {reply:(probability, own_value)}. Use your estimates. Probabilities sum to 1 per action. Higher value is better.
compare.py reruns within budget. Refresh from w.c, check feedback, replace as above or rename to stop.
For forecasts, python -m w saves stdin as auto.py. Call w.test({'r':f}) there.

## RHS

w.c keys include role, round_no, max_rounds, cumulative_payoff, round_history (= w.moves). Rows have round, my_choice, opponent_choice, my_payoff.
actions=[{'action':0},{'action':1}] without labels. Read a['action']. Return {0:(1-p,u0),1:(p,u1)}. Same p for both simultaneous choices. Values depend on a.
Forecast f(my,opp) takes prior choice lists and predicts 0 or 1.

## RHS domain

Call domain as a separate tool (no CLI). {"field":"my_choice","lag":1} groups opponent counts [0,1] by your previous choice.

## CT

w.c keys include board (color indices), color_names, own_goal, rules, own_initial_chips, opponent_initial_chips, total_chip_pool, own_initial_utility, incoming_offer_for_me, can_accept, actions_elapsed, max_actions. Moves have id, player, action, offer_for_actor (actor holdings).
{'action':'propose','offer':v} takes your five final counts as a list. Use {'action':'withdraw'} for initial holdings, {'action':'accept'} for incoming if can_accept.
For immediate ends including the action limit return {'end':(1,net)}. Else {'accept':(p,net),'withdraw':(q,loss),'propose':(1-p-q,continuation)}. Count all action fees.
Forecast f(view) returns 'accept', 'withdraw' or 'propose'.

## CT domain

Call domain as a separate tool (no CLI). {"offers_from":0} queries priced proposals. In Python w.offers lists [your holding, net if accepted, chips changed from incoming or initial, prior counters]. The host checks terminal values.
