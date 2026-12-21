"""Rerun two hash-verified P43 scripts only in the isolated workspace. No model requests."""
from dataclasses import asdict
import json
from pathlib import Path

from reports.SocialExec_20261220.p43.diagnose import trace
from reports.SocialExec_20261220.p43.run import ROOT, check, folder, p, read, window
from socialrsi.agents.social_tom.workspace_c import workspace_options
from socialrsi.workspace import branches as b, unified
from socialrsi.workspace.paths import digest
from socialrsi.workspace.shell import ShellWorkspace
from socialrsi.workspace.shell_backend import ShellBackend

HERE = Path(__file__).resolve().parent


def command(saved, name):
    # Do not interpolate untrusted commands or interpolate program text into the shell.
    source = saved["text"]
    delim = "END_" + saved["sha256"]
    check(not saved["clipped"] and digest(source.encode()) == saved["sha256"]
          and source.endswith("\n") and delim not in source, "script bytes")
    arg = " compare" if name == b.SCRIPT else ""
    return f"python -m w{arg} <<'{delim}'\n{source}{delim}"


def start(name, *, stress=False):
    m = read(folder(name) / "frozen_manifest.json")
    label = window.CASES[name]
    pref = p.load_prefix(label, ROOT / "runs", m["upstream"], prior_views=True)
    check(pref.metadata() == m["extra"]["cases"][label], "source")
    seat = pref.visible.view.seat_name
    opts = dict(workspace_options("socialexec_v45"), reply_stress=stress)
    workspace = ShellWorkspace(episode="offline", seat=seat, backend=ShellBackend(image=m["docker_image_id"]), **opts)
    check(workspace.manifest()["revision"] == (8 if stress else 7), "unexpected revision")
    workspace.forecast_benchmark = pref.source["benchmark"]
    for view in pref.prior_views:
        workspace.begin_turn(**view)
    return workspace, pref, trace(name)["turns"]


def current(ws, pref, adapter, state, t):
    step = t["turn_idx"]
    v = window.safe_view(adapter, state, ws.seat, step)
    check(p._digest(asdict(v.view)) == t["visible_sha256"], "seat view")
    proj = p._trial_projection(adapter, state, ws.seat, step)
    ws.begin_turn(**proj)
    return proj["public_moves"]


def ct_receipt():
    ws, pref, (turn,) = start("b32")
    with p.replay(pref.source, pref.history) as (adapter, state):
        current(ws, pref, adapter, state, turn)
    e = turn["audit"]["bash_audit"][-1]
    check(e["call"] == 4 and e["result_delivered"] and e["preview_clipped"], "not the last tool")
    short = unified.receipt(dict(e), "auto.py paused. Test with python auto.py.", compact=True)
    result = ws.dispatch("bash", {"command": command(turn["files"]["auto.py"], "auto.py")}, final_tool=True)
    fresh = ws.audit[-1]
    check(fresh["stdout"] == e["stdout"] and not fresh["preview_clipped"] and
          e["stdout"].strip() in result and fresh["final_tool_preview"], "changed or incomplete data")
    stats = dict(before_chars=len(short), after_chars=len(result), before_rows=short.count(" u= "),
                 after_rows=result.count(" u= "), identical_stdout=True, source_sha256=turn["files"]["auto.py"]["sha256"])
    print("CT", stats)
    return stats


def hand(*, stress=False):
    ws, pref, turns = start("d06", stress=stress)
    first, second = turns
    with p.replay(pref.source, pref.history) as (adapter, state):
        current(ws, pref, adapter, state, first)
        out = ws.dispatch("bash", {"command": command(first["files"][b.SCRIPT], b.SCRIPT)})
        entry = ws.audit[-1]
        check(entry.get("comparison") and not entry["preview_clipped"], out[:200])
        table = entry["comparison"]
        old = first["audit"]["bash_audit"][-1]["comparison"]
        check({k: v for k, v in table.items() if k not in ("history", "stress")} == old,
              "changed primary assumptions")
        raw = b.render(old)
        check(out.startswith(raw + "\n") and out == b.render(table), "more than history changed")
        entry["result_delivered"] = True
        selection = b.commit([entry], ws.files, first["audit"]["submitted_action"])
        # The original two exploratory reads did not write any files. Replaying the
        # comparison alone changes the call index, not the selected action or script.
        prior = first["audit"]["action_comparison"]
        check(prior["call"] == 3 and all(not e["changed"] and not e["deleted"]
              for e in first["audit"]["bash_audit"][:2]) and selection == dict(prior, call=1),
              "different comparison")
        act, err, _ = adapter.parse_action(state, ws.seat, first["submitted"])
        check(act is not None, err)
        check(p.branch(adapter, state, act) == first["outcome"], "different actual response")
        moves = current(ws, pref, adapter, state, second)
        feedback = b.previous(ws, moves)
        check(feedback == second["audit"]["comparison_feedback"], "feedback mismatch")
        check(b.ready(ws.files, ws.audit), "prior version not enabled")
        again = ws.dispatch("bash", {"command": b.RUN}, scheduled=True)
        rerun = ws.audit[-1]
        check("comparison" in rerun and b.ready(ws.files, ws.audit), again[:200])
        fresh = rerun["comparison"]
        check(fresh["version"] == old["version"] and fresh["expired"] == [feedback["action"]]
              and len(fresh["rows"]) == fresh["unchanged"] == 5, "unexpected survivors")
        for row in fresh["rows"]:
            act, err, _ = adapter.parse_action(state, ws.seat, json.dumps(row["action"]))
            check(act is not None and act.payload == row["action"], "stale candidate")
    print("Hanabi", len(old["rows"]), "->", len(fresh["rows"]), "valid rows. Prior history", table["history"])
    return dict(source_sha256=old["version"], original=raw, with_history=out, prior_counts=table["history"],
                next_receipt=again, next_counts=fresh["history"], next_legal=len(fresh["rows"]),
                expired=fresh["expired"], feedback=feedback)


if __name__ == "__main__":
    p.save_snapshot(HERE / "replay.json", dict(ct=ct_receipt(), hanabi=hand()))
