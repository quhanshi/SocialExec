"""Recreate exact P58 pre-answer requests without executing any archived Bash code."""
from copy import deepcopy
from dataclasses import asdict
import json
from pathlib import Path

from socialrsi.agents.social_tom.review import SeatHistory
from socialrsi.agents.tool_loop import _text_closing_history
from socialrsi.experiments import social_review as pilot
from socialrsi.experiments.social_review import p, judgment, check, read
from socialrsi.workspace import unified
from socialrsi.workspace.paths import digest

P58 = pilot.ROOT / "runs/prefix/socialexec_r15_p58"
ROOT = pilot.ROOT
HERE = Path(__file__).resolve().parent


def feedback_events(audit):
    """P58 first decisions used either domain calls or one or more Bash receipts."""
    events = []
    check(not (audit.get("domain_audit") and audit.get("bash_audit")), "Cannot infer interleaved order")
    for d in audit.get("domain_audit", []):
        check(d["result_delivered"], "Undelivered domain result")
        data = {k: d[k] for k in ("ok", "evidence", "error") if k in d}
        events.append(dict(name="domain", args=d["args"], output=json.dumps(data, separators=(",", ":"))))
    for b in audit.get("bash_audit", []):
        check(b["result_delivered"] and not b.get("scheduled_check"), "Undelivered or scheduled result")
        receipt = unified.receipt(deepcopy(b), b["preview_notice"], compact=b["preview_compact"])
        check(digest(receipt.encode()) == b["receipt_sha256"], "Re-rendered receipt changed")
        args = dict(command=b["command"])
        if b["preview_chars"] is not None:
            args["preview_chars"] = b["preview_chars"]
        receipt += f"\n{3-b['call']} Bash calls left this turn."
        events.append(dict(name="bash", args=args, output=receipt))
    return unified.compact_closing(events)


def before_review(prefix, trace):
    game, seat = trace["benchmark"], trace["evaluated_seat"]
    snap, first = prefix.visible, trace["turns"][0]
    check(trace["case"] == prefix.label and first["visible_sha256"] == p._digest(asdict(snap.view)),
          "Prefix mismatch")
    adapter = p.SEATS[game]()
    system, messages = adapter.render_turn_prompt(snap, seat)
    history = SeatHistory(game, seat)
    for v in prefix.prior_views:
        history.observe(v)
    messages = history.begin(messages, adapter, snap, seat, snap.decision)
    audit = first["audit"]
    for field in ("ct_offer_evidence", "hanabi_evidence"):
        if audit.get(field):
            messages[-1]["content"] += "\n\n" + audit[field]["text"]
    events = feedback_events(audit)
    if events:
        messages = _text_closing_history(messages, events, "Use the results above.")
    review = audit["decision_review"]
    if first["call_records"][-1]["stage"] == "decision_review":
        recorded = [*messages, {"role":"assistant", "content":json.dumps(review["draft"],separators=(",",":"))},
                    {"role":"user", "content":review["instruction"]}]
    else:
        check(first["call_records"][-1]["stage"] == "format_repair" and
              first["call_records"][-2]["text_diagnostics"]["clean_chars"] == 0, "Unknown repair")
        _, err, _ = adapter.parse_action(snap, seat, "")
        recorded = [*messages, {"role":"assistant", "content":""},
                    {"role":"user", "content":adapter.format_repair_prompt(snap, seat, err)}]
    candidate = trace["probe"]["candidate"]
    check(candidate == judgment.default_candidate(game, snap), "Conditional action changed")
    actual = judgment.build_probe(game, snap, candidate, messages=recorded)
    check(p._digest(actual) == trace["probe"]["input_sha256"], "Original pre-action input mismatch")
    return system, messages, recorded


def rows():
    return {row["record_key"]: read(P58 / row["trace"]) for row in p.read_jsonl(P58/"episodes.jsonl")
            if row.get("trace")}


def load_cases():
    saved = read(P58/"frozen_manifest.json")
    cases = {}
    for name, meta in saved["extra"]["cases"].items():
        case = p.load_prefix(name, ROOT/"runs", saved["upstream"], prior_views=True)
        check(case.metadata() == meta, "History changed")
        cases[name] = case
    return cases


if __name__ == "__main__":
    data = rows()
    for case in load_cases().values():
        for trace in [r for r in data.values() if r["case"] == case.label]:
            try:
                before_review(case, trace)
            except ValueError as exc:
                print(case.label, trace["arm_alias"], "NOT REPLAYABLE", str(exc), flush=True)
            else:
                print(case.label, trace["arm_alias"], "OK", flush=True)
