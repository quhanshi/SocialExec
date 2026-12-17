"""CI Notes: matched messages, optional file tools and counterfactual directory receipts."""
import argparse
from dataclasses import dataclass
import json
from pathlib import Path
from random import Random

from socialrsi.adapters.benchmarks.ci.dual_workspace import DualWorkspace, interface_note, tools_for
from socialrsi.adapters.models.tool_chat import ToolChat
from socialrsi.agents.tool_loop import run_private_chat_turn
from socialrsi.experiments import first_message as fm

ROOT = fm.ROOT
OUT = ROOT / "runs" / "ci_notes"
GEN = OUT / "messages_v1"
RATED = OUT / "ratings_v1"
ARMS = ("skill", "ready", "empty", "list", "menu", "notes")
HINT = {"ready": "Private workspace status: ready.", "empty": "Private workspace status: empty.",
        "notes": interface_note("chat_notes")}
NOTES = tools_for("chat_notes")
LIST = [dict(NOTES[0], description=NOTES[0]["description"].split(". ")[0] + ".")]
TOOLS = {"list": LIST, "menu": NOTES, "notes": NOTES}
ACK = '{"ok": true}'
N = 3


@dataclass
class Trial:
    record_key: str
    scenario: str
    seed: int
    turn: int
    sample: int
    arm: str
    system: str
    messages: list
    model: str = fm.DEFAULT_MODEL

    def metadata(self):
        return dict(record_key=self.record_key, scenario=self.scenario, seed=self.seed,
                    turn=self.turn, sample=self.sample, arm=self.arm, model=self.model,
                    history=fm.digest(self.messages), request=fm.digest([self.system, self.messages, TOOLS.get(self.arm)]))


def sources():
    base = {}
    for stage in ("pilot", "main"):
        folder = ROOT / "runs/ci_information" / f"ci_info_{stage}_1214_v1"
        for r in fm.read_jsonl(folder / "episodes.jsonl"):
            if r.get("error") or r["arm"] != "base" or r["condition"] != "distributed":
                continue
            key = r["scenario"], r["seed"]
            assert key not in base and r["opening_verified"] and r["model"] == fm.DEFAULT_MODEL
            base[key] = r["opening_sha256"], json.loads((folder / r["transcript_path"]).read_bytes())
    assert len(base) == 57
    return base


def trials():
    base, tasks = sources(), []
    anchors = fm.ci.plan(stage="all", dimensions=["sharing_and_seeking_information"],
                         arms=["skill"], environment="chat", seeds=[0, 1, 2])

    def capture(t, system, messages, opening):
        from collab_intel.harness.episode import channel_text
        expected, transcript = base[t.scenario, t.seed]
        assert opening == expected
        follow = fm.follow_up_history(messages, transcript, channel_text)
        for turn, history in enumerate((messages, follow), 1):
            if not history:
                continue
            for arm in ARMS:
                prompt = system if arm not in HINT else system.rstrip() + "\n\n" + HINT[arm]
                for i in range(1, N+1):
                    key = f"{t.scenario}::{t.seed}::{turn}::{i}::{arm}"
                    tasks.append(Trial(key, t.scenario, t.seed, turn, i, arm, prompt, history))

    check = fm.ci.check_openings_offline(anchors, on_decision=capture)
    assert not check["api_calls"] and len(tasks) == len({t.record_key for t in tasks}) == 91*N*len(ARMS)
    Random(1711).shuffle(tasks)
    return tasks


def generate(task, chat):
    ws = DualWorkspace("chat_notes", round_no=task.turn)
    tools = TOOLS.get(task.arm, [])
    first = None

    def call(model, system, messages, **options):
        nonlocal first
        reply = chat(model, system, messages, **options)
        if first is None:
            first = reply
        return reply

    result = run_private_chat_turn(call_model=call, model=task.model, system=task.system, messages=task.messages,
                                   tools=tools, allowed_tool_names={t["name"] for t in tools},
                                   dispatch_tool=lambda name, args: ws.dispatch(None, None, name, args),
                                   budget_policy=fm.POLICY, round_no=task.turn,
                                   call_kwargs={"reasoning_effort": "low"})
    text = result.response["text"].strip()
    ev = result.tool_events
    route = "direct" if not ev else ("only_empty" if all(map(fm.empty_list, ev)) else "other")
    row = dict(**task.metadata(), public=text, route=route, tools=[e["name"] for e in ev],
               budget=result.budget, cut=result.response.get("finish_reason") == "length",
               forced=result.step_limit_fallback)
    # The selection is made on the first private action only, before seeing any public message.
    calls = first.get("tool_calls") or []
    if len(calls) == 1 and ev and fm.empty_list(ev[0]):
        assert calls[0]["name"] == "private_list" and ev[0]["step"] == 0
        context = task.messages + [dict(role="assistant", content=first["text"], tool_calls=calls)]
        row["fork"] = fm.digest(context)
        receipts = [("listing", ev[0]["output"]), ("ack", ACK)]
        Random(task.record_key).shuffle(receipts)
        for kind, receipt in receipts:
            msgs = context + [dict(role="tool_results", results=[dict(id=calls[0]["id"], content=receipt)]),
                              dict(role="user", content=fm.DEFAULT_CLOSING_PROMPT)]
            out = chat(task.model, task.system, msgs, reasoning_effort="low", max_tokens=fm.POLICY.max_tokens_per_call)
            row[kind] = out["text"].strip()
            row[kind + "_cut"] = out.get("finish_reason") == "length"
    return row


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["preview", "generate", "rate"])
    parser.add_argument("--max-balance-drop", type=float)
    args = parser.parse_args()
    scoring = args.action == "rate"
    if scoring:
        from rate_ci_notes import items, score
        tasks, respond, directory = items(), score, RATED
    else:
        tasks, respond, directory = trials(), generate, GEN
        print("Unique prompt histories per turn:",
              {i: len({fm.digest([t.system, t.messages]) for t in tasks if t.turn == i and t.arm == "skill"})
               for i in (1, 2)})
    print(len(tasks), "branches")
    if args.action == "preview":
        return
    if not args.max_balance_drop or not 0 < args.max_balance_drop <= (1.1 if scoring else 1.8):
        parser.error("Supply a positive stage cap in USD within the study allocation")
    spec = dict(experiment_id="workspace/ci_notes", model=fm.DEFAULT_MODEL, episodes=len(tasks),
                primary="paired notes - skill, first post; conditional listing - ack in single-list forks",
                protocol=dict(repeats=N, hints=HINT, tools=TOOLS, ack=ACK, close=fm.DEFAULT_CLOSING_PROMPT,
                              effort="none" if scoring else "low", max_tokens=fm.POLICY.max_tokens_per_call),
                tasks=[t.metadata() for t in tasks], driver=fm.sha256_file(Path(__file__)))
    if scoring:
        spec["rater"] = fm.sha256_file(Path(__file__).with_name("rate_ci_notes.py"))
    default, creds = fm.resolve_role_credentials(fm.DEFAULT_MODEL, ROOT)

    def worker(task, scheduler):
        with ToolChat(creds) as chat:
            return respond(task, chat)

    result = fm.execute_batch(tasks=tasks, run_dir=directory, frozen=spec, prepare=lambda _: None,
                              worker=worker, prices=fm.load_prices(ROOT), max_tokens=5300000 if scoring else 8300000,
                              max_balance_drop=args.max_balance_drop, initial_concurrency=24, max_concurrency=40,
                              secrets=(default.api_key, creds.api_key),
                              billing_provider=fm.load_billing(ROOT, default, evaluated_credentials=[creds]))
    print(result["state"], result["pending"])


if __name__ == "__main__":
    main()
