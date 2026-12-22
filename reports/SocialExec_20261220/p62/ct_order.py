"""CT post-game order test. Use every pair of distinct displayed offers at untouched openings."""
from __future__ import annotations

from collections import Counter
from itertools import permutations

from reports.SocialExec_20261220.p60.verify import write

from .analyze import GROUP, verified
from .ct_paths import path
from .run import ARMS, HERE, STUDY, check, p, read


def next_higher(shown):
    """Break price ties using display order. No realized response is an input."""
    base = shown[0]["net"]
    return min((i for i, x in enumerate(shown) if x["net"] > base),
               key=lambda i: shown[i]["net"], default=None)


def classify(first, sequence):
    """Separate an immediate deal from a later reply to the same fallback."""
    check(first[0] == "propose" and first[:2] == sequence[:2], "Different initial response")
    if first[1] != "propose":
        check(len(sequence) == 2, "Continued after termination")
        return "not_reached"
    if sequence[2] == "accept":
        check(len(sequence) == 3, "Continued after accepting the incoming allocation")
        return "matched_counter"
    check(sequence[2] == "propose" and sequence[3] in ("propose", "accept", "withdraw"),
          "Missing second reply")
    return sequence[3]


def contrasts(batch):
    verified(batch)
    root = STUDY / batch
    for game in sorted(p.read_jsonl(root / "episodes.jsonl"), key=lambda r:r["pair_key"]):
        if game["arm"] != ARMS["SD"] or game["evaluated_seat"] != "P0":
            continue
        trace = read(root / game["trace"])
        check(trace["events"][0]["player"] == "P0", "Expected no incoming demand")
        shown = trace["turns"][0]["audit"]["deliberation"]["visible_checks"]["shown"]
        offers = [x["holding"] for x in shown]
        check(len(offers) == len({tuple(x) for x in offers}) and len(offers) >= 2, "Unexpected opening menu")
        higher = next_higher(shown)
        single = [path(game, [x]) for x in offers]
        for i, j in permutations(range(len(offers)), 2):
            score, line = path(game, [offers[i], offers[j]])
            later = classify(single[i][1].split(), line.split())
            direct, baseline = single[j]
            yield dict(group=GROUP[batch], item=game["item_id"], other=game["other_roles"],
                       first_rank=i+1, later_rank=j+1, first_net=shown[i]["net"], later_net=shown[j]["net"],
                       first_offer=offers[i], later_offer=offers[j], next_then_top=(i == higher and j == 0),
                       reply_to_first=line.split()[1], reply_to_later=later, reply_if_direct=baseline.split()[1],
                       direct=direct, after_first=score, delta=score-direct, path=line, direct_path=baseline,
                       r17=game["primary_score"])


def main():
    rows = [r for b in ("ct_repeat_a", "ct_repeat_b", "ct_dev_a", "ct_dev_b") for r in contrasts(b)]
    check(len({r["item"] for r in rows}) == 10 and
          len(rows) == len({(r["item"], r["first_rank"], r["later_rank"]) for r in rows}),
          "Unexpected opening coverage")
    for group in ("ct_repeat", "ct_dev"):
        sub = [r for r in rows if r["group"] == group]
        first = {(r["item"], r["first_rank"]): r["reply_to_first"] for r in sub}
        print(group, "first", Counter(first.values()), "later", Counter(r["reply_to_later"] for r in sub))
    write(HERE / "ct_order.csv", rows)


if __name__ == "__main__":
    main()
