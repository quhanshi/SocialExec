"""Rebuild P55 seat prompts under r13 without a gateway, Docker, or executing guest code."""
from collections import Counter
from copy import deepcopy
import json
from pathlib import Path

from reports.SocialExec_20261220.audit import csv_report
from reports.SocialExec_20261220.p47.select import rows
from reports.SocialExec_20261220.p55 import run as study
from socialrsi.agents.social_tom.methods import _estimate_messages_tokens
from socialrsi.workspace import branches
from socialrsi.workspace.paths import digest
from socialrsi.workspace.shell_backend import ShellExecResult, ShellFiles

HERE = Path(__file__).resolve().parent
p, check = study.p, study.check


class RecordedComparison:
    """The only automated operation in P55 was a RHS comparison. Reuse its data only."""
    def __init__(self, turn):
        self.events = [e for e in turn["audit"]["bash_audit"] if e.get("scheduled_check")]

    def run(self, command, files, inputs, library):
        event = self.events.pop(0)
        table = event["comparison"]
        check(command == event["command"] == branches.RUN and table["benchmark"] == "rhs" and
              digest(files[branches.SCRIPT]) == table["version"], "unexpected scheduled command")
        items = [{k: r[k] for k in ("action", "responses")} for r in table["rows"]]
        payload = dict(round=event["round"], version=table["version"], rows=items)
        files[branches.MARKER] = json.dumps(payload).encode()
        return ShellExecResult(command, event["stdout"], event["stderr"], 0, False, False, 0), files


def replay(task, prefix, turns, slot):
    seat, game = task.evaluated_seat, task.benchmark
    programmable = task.arm_alias in (study.S, study.SD)
    results = []

    def recorded_action(model, system, messages, tools=None, **kwargs):
        check(not requests and len(messages) == 1, "unexpected follow-up")
        requests.append(dict(system=system, user=messages[0]["content"], tools=tools))
        return dict(text=turn["submitted"], finish_reason="stop", tool_calls=[],
                    usage=dict(input_tokens=1, output_tokens=1))

    agent = p.build_social_tom_agent(
        method_id=task.arm, benchmark=game, episode_key="p55", seat_name=seat,
        call_model=recorded_action, model=task.model, reasoning_effort=task.effort,
        budget_policy=task.budget_policy, control_revision=13)
    if programmable:
        ws = agent.workspace
        for past in prefix.prior_views:
            ws.begin_turn(**deepcopy(past))
    with p.replay(prefix.source, prefix.history) as (adapter, state):
        for i, turn in enumerate(turns):
            requests = []
            view = p._snapshot(adapter, state, seat)
            if programmable:
                ws.backend = RecordedComparison(turn)
                start = len(ws.audit)
            result = agent.decide_turn(adapter=p.SEATS[game](), state=view, seat_name=seat,
                                       turn_idx=view.decision, tag_prefix="p55")
            first, = requests
            old = turn["first"]
            check(first["user"] == old["user"] and first["tools"] == old["tools"], "different inputs")
            check(p.branch(adapter, state, result.action) == turn["outcome"], "native result drift")
            current, before = first["system"], old["system"]
            if programmable:
                base = p.SEATS[game]().render_turn_prompt(view, seat)[0]
                check(not ws.backend.events and current == base + "\n\n" + ws.api_reference and
                      current.count(ws.api_reference) == 1 and ws.api_reference not in first["user"] and
                      result.audit["api_reference_sha256"] == ws.reference_sha256, "reference injection")
                # Only restore historical data needed for the next initial message. Never run these files.
                if i+1 < len(turns):
                    ws.audit[start:] = deepcopy(turn["audit"]["bash_audit"])
                    ws.files = ShellFiles()
                    for name, record in turn["files"].items():
                        check(name == branches.SCRIPT and not record["clipped"], "unexpected historical file")
                        body = record["text"].encode()
                        check(digest(body) == record["sha256"], "stale historical file")
                        ws.files[name] = body
            else:
                check(first == old, "non-programming control changed")
            # The format repair path uses the native system independently of the workspace.
            stages = [q["stage"] for q in turn["call_records"]]
            count = len(stages) - stages.count("format_repair")
            check(count > 0 and len(stages) == turn["budget"]["model_calls"], "call count")
            extra = _estimate_messages_tokens(current, []) - _estimate_messages_tokens(before, [])
            results.append(dict(game=game, slot=slot, arm=task.arm_alias, turn=turn["turn_idx"],
                requests=len(stages), workspace_requests=count if programmable else 0,
                guide_chars=len(ws.api_reference) if programmable else 0,
                system_before=len(before), system_after=len(current), added_chars=(len(current)-len(before))*count,
                estimated_extra_first=extra if programmable else 0,
                estimated_extra_input=extra*count if programmable else 0,
                scheduled=sum(bool(b.get("scheduled_check")) for b in turn["audit"].get("bash_audit", [])),
                system_sha256=digest(current.encode()), guide_sha256=ws.reference_sha256 if programmable else None))
    check(len({row["system_sha256"] for row in results}) == 1, "system varies by turn")
    return results


def annotate_inspections(detail):
    """Join P55's command flags after replay. These are never shown to the agent."""
    flags = Counter((r["game"], int(r["slot"]), int(r["turn"]))
                    for r in rows(study.HERE/"previews.csv")
                    if r["auto"] == "0" and r["delivered"] == "1" and
                    r["kind"] == "ordinary" and r["inspect_interface"] == "1")
    check(sum(flags.values()) == 12, "unexpected P55 inspection count")
    for r in detail:
        key = (r["game"], r["slot"], r["turn"])
        r["r12_inspect_calls"] = flags.pop(key, 0)
        check(not r["r12_inspect_calls"] or r["workspace_requests"], "inspection in control")
    check(not flags, "unmatched inspection")


def main():
    detail = []
    verified = {r["trace_sha256"]: r for r in rows(study.HERE/"trials.csv") if r["status"] == "complete"}
    for game in study.GAMES:
        root = study.folder(game)
        prefixes = study.prefixes_for(game, study.read(root/"frozen_manifest.json")["upstream"])
        tasks = study.task_list(game, prefixes)
        for row in verified.values():
            if row["game"] != game:
                continue
            task = tasks[int(row["slot"])-1]
            batch = root.parent/row["batch"]
            path = batch/"transcripts"/(p._digest(task.record_key)[:20]+".json")
            check(study.sha(path)==row["trace_sha256"], "trace drift")
            turns = study.read(path)["turns"]
            detail.extend(replay(task, prefixes[task.item_payload["case"]], turns, int(row["slot"])))
    check(len(detail) == 43 and sum(r["workspace_requests"] for r in detail)==65 and
          sum(r["scheduled"] for r in detail)==7, "wrong sample")
    annotate_inspections(detail)
    csv_report(HERE/"prompts.csv", detail)
    for game in study.GAMES:
        active = [r for r in detail if r["game"] == game and r["workspace_requests"]]
        print(game, len(active), {k:sum(t[k] for t in active) for k in (
            "requests", "workspace_requests", "added_chars", "estimated_extra_first", "estimated_extra_input")})
    for flagged in (True, False):
        active = [r for r in detail if r["workspace_requests"] and bool(r["r12_inspect_calls"]) == flagged]
        print("r12 inspection", flagged, len(active), sum(r["estimated_extra_input"] for r in active))


if __name__ == "__main__":
    main()
