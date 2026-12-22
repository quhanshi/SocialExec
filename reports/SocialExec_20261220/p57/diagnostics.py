"""Additional descriptive checks on executed commands and their visible receipts."""
import json
import re

from reports.SocialExec_20261220.p55 import preview
from .run import check


def priced_lines(text, holding, utility):
    """Restrict to observed rows that pair an OWN holding with its price; exclude P0 and unlabeled vectors."""
    own = str(list(holding))
    vector = f"(?:{re.escape(own)}|{re.escape(str(tuple(holding)))})"
    # The observed columns are utility [length] holding; (utility, [length or other utility,] holding ...);
    # P1util x P0util y P1ch ...; or holding own_goal U x. A price alone is insufficient.
    pattern = re.compile(
        rf"^(?:{utility}(?: \d+)? |(?:\d+ )?\({utility}, (?:\d+, )?|P1util {utility} P0util -?\d+ P1ch ){vector}"
        rf"|{vector} own_goal U {utility}\b")
    return sum(bool(pattern.search(line.strip())) for line in text.splitlines())


def inspect(turn, detail, tag, view, offers, out):
    logs = turn["audit"]["bash_audit"]
    types = turn["audit"]["bash_summary"]["classifications"]
    visible = default_visible = False
    missing = detail["unexecuted"]
    scripts = sum(k=="script_execution" for k in types)
    computed = int(bool(scripts or detail["computation"]))
    first_state = int(bool(logs and types[0]=="print_history_only" and re.search(r"\bw\.c\b",logs[0]["command"])
                           and logs[0]["result_delivered"]))
    # Use this evaluator only on b32. Replay finds the unique best outcome; it is an accepted proposal.
    if detail.get("choice") is not None:
        row, = [x for x in offers if x["slot"]==tag["slot"] and x["best"]]
        holding = json.loads(row["offer"])
        utility = row["native_score"] + view["own_initial_utility"] + (view["actions_elapsed"]+2)*view["rules"]["action_cost"]
        for e in logs:
            receipt = preview.ordinary(e)
            if not receipt or not e["result_delivered"]:
                continue
            raw, actual, default = (priced_lines(s,holding,utility) for s in (e["stdout"],receipt[0],receipt[1]))
            if not (raw or actual or default):
                continue
            check(raw>=max(actual,default),"invented quote")
            visible |= actual>0
            default_visible |= default>0
            out.setdefault("priced",[]).append(dict(**tag,call=e["call"],holding=row["offer"],own_utility=utility,
                raw=raw, visible=actual, default_visible=default, chosen=row["chosen"], score=detail.get("score"),
                receipt_sha256=e["receipt_sha256"]))
    return dict(first_state=first_state, first_audited_call=logs[0]["call"] if logs else None,
                first_state_chars=logs[0]["receipt_chars"] if first_state else 0,
                print_calls=types.count("print_history_only"), scripts=scripts, computed=computed,
                cap_used=int(detail["tool_calls"]==4), missing_execution=int(missing>0),
                tried_upper=int(bool(detail["tried"] or missing)), priced_best_shown=int(visible),
                priced_best_default=int(default_visible), priced_best_added=int(visible and not default_visible),
                priced_best_chosen=int(visible and detail.get("selected_best",False)))
