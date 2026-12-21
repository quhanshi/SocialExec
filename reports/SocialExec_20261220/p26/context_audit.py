"""Rebuild P26 input structure offline. Neither archived commands nor models are run."""
from collections import Counter, defaultdict
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
from types import SimpleNamespace

from reports.SocialExec_20261220.audit import csv_report
from reports.SocialExec_20261220.p26.run import HERE, PROGRAM, ROOT, RUN, SEAT, check, p, prev, read
from socialrsi.adapters.models.tool_chat import _messages
from socialrsi.agents.social_tom.workspace_c import SocialExecWorkspaceAgent
from socialrsi.core.models import BudgetPolicy
from socialrsi.experiments.resources import sha256_file
from socialrsi.workspace.shell_backend import ShellExecResult


def digest(data):
    return sha256(data).hexdigest()


def opening(spec):
    """Use only the nine revealed rounds and the P25 choice / reply."""
    src = read(prev.RUN / "frozen_manifest.json")["extra"]["cases"][spec["anchor"]]
    queue = read(ROOT / "runs/parallel" / p.QUEUES["p2"] / "queue.json")
    job, = [j for j in queue["jobs"] if j["benchmark"] == "rhs"]
    name = digest(src["source_key"].encode())[:20] + ".json"
    path = ROOT / "runs/rhs" / Path(job["run_dir"].replace("\\", "/")).name / "transcripts" / name
    check(sha256_file(path) == src["trace_sha256"], "P2 source changed")
    plays = [(e["seeker_action"], e["hider_action"]) for e in read(path)["events"][:9]]
    r, = [x for x in p.read_jsonl(prev.RUN / "episodes.jsonl") if x["record_key"] == spec["source_record"]]
    check(p._digest(r) == spec["record_sha256"], "P25 anchor changed")
    return plays + [(r["choice"], r["opponent_choice"])]


def visible(plays):
    history = [dict(round=i, eval_choice=a, opp_choice=b, eval_payoff=1 if a == b else -1)
               for i, (a, b) in enumerate(plays, 1)]
    state = SimpleNamespace(history=history, evaluated_role=SEAT, round_no=len(plays)+1,
                            cumulative_payoff=sum(r["eval_payoff"] for r in history))
    return p._snapshot(p.ADAPTERS["rhs"](), state, SEAT)


class RecordedShell:
    """Supply recorded stdout and file deltas to the real workspace and receipt renderer."""

    def run(self, command, files, inputs, library):
        e = next(self.entries)
        check(command == e["command"] and not e["deleted"] and not e["warning"], "unmatched command")
        check({k: digest(v) for k, v in inputs.items()} == e["input_sha256"], "public projection")
        for k, h in e["changed"].items():
            if k == ".notes.json":
                files[k] = self.turn["after"]["notes"].encode()
            elif k == "auto.py":
                files[k] = self.turn["new_source"].encode()
                if digest(files[k]) != h:
                    files[k] = (command.split("<<'PY'\n", 1)[1].split("\nPY\n", 1)[0] + "\n").encode()
            else:
                raise ValueError("unexpected private file")
            check(digest(files[k]) == h, "file delta")
        return ShellExecResult(**{k: e[k] for k in ("command", "stdout", "stderr", "exit_code",
                                                    "timed_out", "truncated", "elapsed_s")}), files


def replay_window(r, m, ledger):
    spec = m["extra"]["cases"][r["case"]]
    plays = opening(spec)
    seat = p.SEATS["rhs"]()
    backend = RecordedShell()
    agent = SocialExecWorkspaceAgent(episode_key="window", seat_name=SEAT, call_model=None,
                                     model=m["model"], reasoning_effort=m["effort"], backend=backend,
                                     method_id="socialexec", budget_policy=BudgetPolicy(**m["budget"]))
    ws = agent.workspace
    check(ws.manifest() == m["shell_workspaces"]["socialexec"], "workspace drift")
    for i in range(10):
        ws.begin_turn(**p._trial_projection(seat, visible(plays[:i]), SEAT, i+1))
    if r["arm"] == "carry":
        # The prior status suffices for the reminder. No archived code is executed.
        ws.files.update({"auto.py": PROGRAM.read_bytes(), ".notes.json": spec["private"]["notes"].encode()})
        ws.audit.append(dict(round=10, call=1, command="python auto.py", script="auto.py", exit_code=0,
                             warning="", timed_out=False, truncated=False, changed={},
                             armed_sha256=spec["private"]["auto"]))
    for t in read(RUN / r["trace"])["turns"]:
        n = t["turn_idx"]
        view = visible(plays)
        check(p._digest(asdict(view.view)) == t["visible_sha256"], "seat view")
        audit = t["audit"]
        entries = audit["bash_audit"]
        commands = [e["command"] for e in entries if not e.get("scheduled_check")]
        backend.turn, backend.entries = t, iter(entries)
        requests = ledger[r["record_key"], n]
        check(len(requests) == len(t["call_records"]) == len(commands)+1 and not t["repair_attempted"],
              "requires exactly one manual command per continuation")
        counter = []
        native_system, (user,) = seat.render_turn_prompt(view, SEAT)

        def capture(model, system, messages, tools=None, **kwargs):
            i = len(counter)
            wire = _messages(system, messages)
            text = wire[1]["content"]
            check(system.startswith(native_system) and text.startswith(user["content"]), "native prompt")
            receipt = "Private scheduled data: " in text
            reminder = "Your private work from earlier decisions" in text
            check(receipt == t["before"]["armed"] and reminder == bool(t["before"]["notes"]), "private state")
            check(text.count("Private scheduled data: ") == int(receipt), "duplicate scheduled result")
            closing = t["call_records"][i]["stage"] == "public_closing"
            if closing:
                check(not tools and len(wire) == 2, "unexpected closing request")
                records = json.loads(text.split("Private tool history", 1)[1].split("\n", 1)[1].split("\n", 1)[0])
                past = [(args["command"], result) for name, args, result in records]
            else:
                check(tools == [ws.tool], "unexpected tools")
                past = [(json.loads(a["tool_calls"][0]["function"]["arguments"])["command"], b["content"])
                        for a, b in zip(wire[2::2], wire[3::2], strict=True)]
            check([cmd for cmd, _ in past] == commands[:i], "missing or duplicate command")
            usage = requests[i]["usage"]
            check(usage["input_tokens"] == t["call_records"][i]["input_tokens"], "request usage")
            row = dict(case=r["case"], arm=r["arm"], repeat=r["repeat"], turn=n, request=i+1,
                       stage="first" if i == 0 else ("closing" if closing else "followup"),
                       input_tokens=usage["input_tokens"], cached=usage["cached_input_tokens"],
                       uncached=usage["input_tokens"]-usage["cached_input_tokens"],
                       bash_schema=int(bool(tools)), reminder=int(reminder), scheduled_preview=int(receipt),
                       prior_manual_records=len(past), command_chars=sum(len(k) for k, v in past),
                       receipt_chars=sum(len(v) for k, v in past))
            counter.append(row)
            if r["arm"] == "fresh" and r["item_id"] == "rhs_s05" and r["repeat"] == 0 and n == 12:
                check(i == 0 and len(wire) == 2, "sample is a single request")
                p.save_snapshot(HERE / "context_example.json",
                                {"messages": wire, "tools": [dict(type="function", function=dict(
                                    name=x["name"], description=x["description"], parameters=x["input_schema"]))
                                    for x in tools]})
            # Only the observed call structure is replayed. No synthetic analysis or model prose.
            mock = dict(text="", usage=usage, finish_reason="tool_calls" if i < len(commands) else "stop")
            if i < len(commands):
                mock["tool_calls"] = [dict(id=f"log{i}", name="bash", input={"command": commands[i]})]
            else:
                mock["text"] = json.dumps(t["audit"]["submitted_action"]["payload"])
            return mock

        agent.call_model = capture
        result = agent.decide_turn(adapter=seat, state=view, seat_name=SEAT, turn_idx=n, tag_prefix="replay")
        check(result.audit["workspace_hint"] == audit["workspace_hint"], "reminder changed")
        check(result.audit["bash_summary"] == audit["bash_summary"], "shell audit changed")
        check(len(counter) == len(requests) and next(backend.entries, None) is None, "unmatched request")
        for e, replayed in zip(entries, result.audit["bash_audit"], strict=True):
            check(all(e.get(k) == replayed.get(k) for k in
                      ("result_delivered", "preview_clipped", "armed_sha256", "script")), "receipt drift")
        plays.append((t["outcome"]["choice"], t["outcome"]["opponent_choice"]))
        yield from counter


def main():
    m = read(RUN / "frozen_manifest.json")
    check(sha256_file(RUN / "frozen_manifest.json") == read(HERE / "summary.json")["manifest_sha256"], "manifest")
    check(all(sha256_file(ROOT / k) == h for k, h in m["hashes"].items()), "frozen code changed")
    ledger = defaultdict(list)
    for q in p.read_jsonl(RUN / "requests.jsonl"):
        check(q["ok"], "unsuccessful request")
        ledger[q["record_key"], q["turn_idx"]].append(q)
    rows = [row for r in p.read_jsonl(RUN / "episodes.jsonl") for row in replay_window(r, m, ledger)]
    check(len(ledger) == 24 and len(rows) == 68, "P26 coverage")
    csv_report(HERE / "context_requests.csv", rows)
    for stage in ("first", "followup", "closing", "all"):
        counts = Counter()
        for row in rows:
            if stage in (row["stage"], "all"):
                counts.update(requests=1, **{k: v for k, v in row.items() if type(v) is int and k not in
                                              ("turn", "repeat", "request")})
        print(stage, dict(counts))


if __name__ == "__main__":
    main()
