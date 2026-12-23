"""Second-pass native scoring and public risk diagnostics for the development transfers.

This pass replays only actions, without loading the candidate program. It never supplies
the computed probabilities, critical-discard labels or scores to a player.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from reports.SocialExec_20261220.p62.verify import opening
from reports.SocialExec_20261220.p66.core import canonical, frozen, read, save_table, table
from reports.SocialExec_20261220.p67 import world
from socialrsi.agents.socialexec_checks.constraints import failure, play_status
from socialrsi.workspace.domain import hanabi_evidence

from .transfer import HERE, RUN, dev


def actions(rows):
    path = HERE / "transfer_actions.json"
    if path.exists():
        return read(path)
    result = {}
    for line in rows:
        if line["shared_with"]:
            continue
        file = RUN / "rollouts" / line["rule"] / line["item"] / (line["mode"] + ".json")
        raw = read(file)
        assert raw["sha256"] == line["sha256"]
        key = "/".join(line[k] for k in ("rule", "item", "mode"))
        result[key] = dict(moves=[step["action"] for step in raw["steps"]],
                           alternatives=[dict(turn=x["turn"], base=x["base"], alt=x["alt"], status=x["status"])
                                         for x in raw["steps"] if x["alt"]])
    return frozen(path, result)


def replay(task, key, path, comparisons):
    rule, item, source = key.split("/")
    seat = task["evaluated_seat"]
    alternatives = {a["turn"]: a for a in path["alternatives"]}
    assert len(comparisons) >= 1 and source in {line["mode"] for line in comparisons}
    misfires = changed = new_misfires = 0
    checks = []
    with opening(task) as (engine, state):
        for idx, move in enumerate(path["moves"], 1):
            assert not engine.is_terminal(state) and engine.current_actor(state) == seat
            alt = alternatives.get(idx)
            if alt:
                c = engine.shell_projection(state, seat, idx)["parameters"]
                assert alt["base"] != alt["alt"] and alt["status"] == play_status(c, alt["alt"])
                assert alt["base"] in c["legal_moves"] and alt["alt"] in c["legal_moves"]
                for line in comparisons:
                    selected = alt["base"] if failure(c, alt["alt"], line["mode"]) else alt["alt"]
                    assert move == selected
                if alt["alt"]["action_type"] == "PLAY":
                    risk = hanabi_evidence(c, {})["playable"][alt["alt"]["card_index"]]
                    if alt["status"] == "certain":
                        assert risk == 1.0
                    elif alt["status"] == "impossible":
                        assert risk == 0.0
                    checks.append(dict(rule=rule, item=item, path=source, turn=idx, status=alt["status"],
                                       selected=int(move == alt["alt"]), visible_playable=risk))
            effects = world.advance(engine, state, seat, move)
            misfires += effects["misfire"]
            if alt and move != alt["base"]:
                new_misfires += effects["misfire"]
                changed += 1
        score, end = world.outcome(engine, state)
    for line in comparisons:
        assert float(line["score"]) == score and line["end"] == end
        assert int(line["turns"]) == len(path["moves"]) and canonical(path["moves"]) == line["path_sha256"]
        assert int(line["misfires"]) == misfires and int(line["new_misfires"]) == new_misfires
        assert int(line["changed"]) == changed and int(line["proposed"]) == len(alternatives)
    return checks


def main():
    rows = table(HERE / "transfer.csv")
    logs = actions(rows)
    tasks = {t["item_id"]: t for t, _ in dev()}
    grouped = {}
    for x in rows:
        k = "/".join((x["rule"], x["item"], x["shared_with"] or x["mode"]))
        grouped.setdefault(k, []).append(x)
    assert set(grouped) == set(logs)
    with ThreadPoolExecutor(max_workers=2) as pool:
        pending = [pool.submit(replay, tasks[k.split("/")[1]], k, logs[k], grouped[k]) for k in sorted(logs)]
        checks = [row for job in pending for row in job.result()]
    save_table(HERE / "risk.csv", checks)
    print(len(logs), "native executions verified across", len(rows), "comparisons and",
          sum(len(doc["moves"]) for doc in logs.values()), "actions")
    uncertain = [x["visible_playable"] for x in checks if x["status"] == "uncertain"]
    print(len(uncertain), "mixed identity sets,", uncertain.count(0), "with probability 0 and",
          uncertain.count(1), "with probability 1")


if __name__ == "__main__":
    main()
