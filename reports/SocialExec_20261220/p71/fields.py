"""Replay logged field-access failures on the exact projected inputs. No model calls.

The substitutions here are regression fixtures. They never modify live commands, agents,
or the archived trajectory. A clean exit says nothing about the strategy's value.
"""
from __future__ import annotations

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
import json
import re

from reports.SocialExec_20261220.p65.verify import start, workspace
from reports.SocialExec_20261220.p66.core import read, save_table
from reports.SocialExec_20261220.p67 import world
from reports.SocialExec_20261220.p69.verify import check_view
from reports.SocialExec_20261220.p70 import design
from socialrsi.agents.socialexec_checks.views import error_hint, view_hint
from socialrsi.workspace.paths import digest

from .transfer import HERE


def fixture(cmd):
    """Repair the projected types only, never derive a policy or a final action here."""
    if "ci[x] for x in row" in cmd:
        return "board_index", cmd.replace("ci[x] for x in row", "x for x in row")
    if "ci=idx[board[nr][nc]]" in cmd:
        return "board_index", cmd.replace("ci=idx[board[nr][nc]]", "ci=board[nr][nc]")
    if "for h in w.moves:" in cmd and "h['action_type']" in cmd:
        return "legal_moves", cmd.replace("for h in w.moves:", "for h in c['legal_moves']:")
    if "moves=w.moves" in cmd and "m['action_type']" in cmd and "partner_hand" in cmd:
        return "actions_and_cards", (cmd.replace("moves=w.moves", "moves=c['legal_moves']")
            .replace("c['partner_hand'][i].startswith(m['color'])", "c['partner_hand'][i]['color']==m['color']")
            .replace("ar=int(card[-1])-1", "ar=card['rank']"))
    if "w.remaining_counts(" in cmd:
        return "signals_module", re.sub(
            r"\bw\.(remaining_counts|possible_identities|playable_probability|hint_updated_entry|knowledge_forces_playable)\(",
            r"signals.\1(", cmd)
    if "import w, numpy as np" in cmd and "r['opponent']" in cmd and "np." not in cmd:
        return "stdlib_and_history", (cmd.replace("import w, numpy as np", "import w")
            .replace("'opponent'", "'opponent_choice'").replace("'you'", "'my_choice'"))
    if "r[-1] for r in w.c.get('round_history'" in cmd:
        return "round_record", cmd.replace("r[-1] for r in", "r['opponent_choice'] for r in")
    if "r['opponent']" in cmd:
        return "binary_history", cmd.replace("r['opponent']", "r['opponent_choice']").replace("r['you']", "r['my_choice']")
    if "h.get('opponent'," in cmd:
        return "binary_history", (cmd.replace("h.get('opponent',", "h.get('opponent_choice',")
                                    .replace("h.get('you',", "h.get('my_choice',"))
    if "int(x) for x in (w.trials" in cmd:
        return "trial_shape", cmd.replace("int(x) for x in (w.trials", "x[0] for x in (w.trials")
    return "unclassified", cmd


def replay(case):
    directory = design.RUN / "turns" / design.key(case, "adaptive")
    turns = [read(p) for p in sorted(directory.glob("*.json"))]
    target = max((t["turn"] for t in turns if t["errors"]), default=0)
    if not target:
        return []
    spec = case.task.manifest_entry()
    ws = workspace(spec, case.template, case.image)
    signals = re.findall(r"^def ([a-zA-Z]\w*)\(", ws.files["signals.py"].decode(), re.M)
    rows = []
    with world.opening(spec) as (engine, state):
        for t in turns[:target]:
            check_view(engine, state, ws.seat, t)
            start(ws, engine, state, t["turn"])
            context = json.loads(ws._inputs["context.json"])
            moves = engine.workspace_moves(state, ws.seat)
            hint = view_hint(context, moves, signals)
            for event in t["bash"]:
                if event["exit_code"] == 0 or event.get("scheduled_check"):
                    continue
                assert {k: digest(v) for k, v in ws._inputs.items()} == event["input_sha256"]
                cmd = event["command"]
                category, revised = fixture(cmd)
                helped = bool(error_hint(event["stderr"], context, moves, signals))
                row = dict(key=design.key(case, "adaptive"), turn=t["turn"], slot=event["call"],
                           category=category, before=digest(cmd.encode()), after=digest(revised.encode()),
                           hint_chars=len(hint), field_help=helped, original_error=event["stderr"].splitlines()[-1][:180]
                           if event["stderr"] else "", reproduced=False, clean_exit=False)
                if category != "unclassified":
                    for slot, code in (("original", cmd), ("revised", revised)):
                        result, _ = ws.backend.run(code, ws.files, ws._inputs, ws._lib)
                        assert not result.timed_out and not result.sandbox_error and not result.snapshot_error
                        if slot == "original":
                            row["reproduced"] = (result.exit_code == event["exit_code"] and
                                                 result.stderr.splitlines()[-1] == event["stderr"].splitlines()[-1])
                        else:
                            row["clean_exit"] = result.exit_code == 0
                            if result.exit_code:
                                row["remaining"] = result.stderr.splitlines()[-1][:180]
                rows.append(row)
                print(row["key"], row["turn"], category, row["reproduced"], row["clean_exit"],
                      row.get("remaining", ""), flush=True)
            assert world.advance(engine, state, ws.seat, t["action"]) == t["effects"]
    return rows


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--partial", action="store_true")
    args = parser.parse_args()
    cases = design.panel()
    if not args.partial:
        assert all(design.finished(c, "adaptive").exists() for c in cases)
    with ThreadPoolExecutor(max_workers=2) as pool:
        rows = [r for group in pool.map(replay, cases) for r in group]
    if not args.partial:
        save_table(HERE / "fields.csv", rows)


if __name__ == "__main__":
    main()
