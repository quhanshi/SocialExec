Save and run a comparison in one Bash call when alternatives depend on the other player's reply. This runnable example only demonstrates the format. Before using it for a decision, choose your own legal candidates and replace the dummy probabilities and zero values with your estimates.

## CT

```bash
python -m w compare <<'PY'
import w
from itertools import product, islice
c = w.c
pool = product(*(range(n+1) for n in c['total_chip_pool']))
skip = [c['own_initial_chips'], c['incoming_offer_for_me']]
offers = (list(x) for x in pool if list(x) not in skip)
actions = [{'action':'propose', 'offer':v} for v in islice(offers, 2)]
def outcomes(a):
    if a['action'] != 'propose' or c['actions_elapsed']+1 >= c['max_actions']:
        return {'end': (1, 0)}
    return {'accept': (1/3, 0), 'withdraw': (1/3, 0), 'propose': (1/3, 0)}
w.branches(actions, outcomes)
PY
```

## RHS

```bash
python -m w compare <<'PY'
import w
actions = [{'action':0}, {'action':1}]
def outcomes(a):
    return {0:(0.5, 0), 1:(0.5, 0)}
w.branches(actions, outcomes)
PY
```
