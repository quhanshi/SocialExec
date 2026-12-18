"""Offline NCP sampling. No solution, scores or generator IDs enter model prompts."""
from collections import Counter, defaultdict
from hashlib import sha256
from itertools import permutations, product
from random import Random


def shape(subgoals):
    """Canonicalize typed co-reference up to entity renaming and subgoal order."""
    groups = defaultdict(list)
    for g in subgoals:
        args = [g[k] for k in ("item", "attribute", "value", "fo_character", "so_character") if k in g]
        static = (g["class"], g["neg"], g["visible"], tuple((v["kind"], v.get("value")) for v in args))
        groups[static].append(tuple((v["kind"], v["id"]) for v in args if "id" in v))

    def normalize(order):
        names = defaultdict(dict)
        return tuple(tuple(names[k].setdefault(v, len(names[k])) for k, v in row)
                     for block in order for row in block)

    labels = sorted(groups)
    orders = product(*(permutations(groups[label]) for label in labels))
    canonical = ([(key, len(groups[key])) for key in labels], min(map(normalize, orders)))
    return sha256(repr(canonical).encode()).hexdigest()[:20]


def sample(tasks, per_context=4):
    """Prefer shapes absent from screening. Balance contexts, lengths, orders and compositions."""
    signatures = {t.goal_id: shape(t.subgoals) for t in tasks}
    seen = {signatures[t.goal_id] for t in tasks if t.split != "holdout"}
    pool = [t for t in tasks if t.split == "holdout"]
    rng = Random(181217)
    rng.shuffle(pool)
    contexts = sorted({t.context_name for t in pool})
    chosen, used, counts = [], set(), Counter()
    for _ in range(per_context):
        rng.shuffle(contexts)
        for context in contexts:
            options = [t for t in pool if t.context_name == context and signatures[t.goal_id] not in used]
            if not options:
                continue
            def strata(t):
                return t.goal_length, t.belief_order, t.belief_composition
            pick = min(options, key=lambda t: (signatures[t.goal_id] in seen, counts[strata(t)]))
            chosen.append(pick)
            used.add(signatures[pick.goal_id])
            counts[strata(pick)] += 1
    return chosen, signatures, seen
