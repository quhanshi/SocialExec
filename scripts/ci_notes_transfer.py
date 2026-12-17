"""Confirm follow-up requests on other frozen prefixes with a 2 x 2 prompt and Notes comparison."""
import argparse
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
from random import Random
import re

from ci_notes import (fm, OUT, GEN, ToolChat, NOTES, HINT, DualWorkspace, Trial, run_private_chat_turn)
from rate_ci_notes import Item, score

DIR = OUT / "transfer_v1"
HINT_LINE = ("Before committing, consider whether a teammate may have an unshared detail that could change "
             "your decision. If so, ask that teammate for the specific detail.")
ARMS = ("skill", "notes", "cue", "notes_cue")


@dataclass
class Branch(Trial):
    prior: str = ""
    template: tuple = ()
    prior_tools: int = 0

    def metadata(self):
        meta = super().metadata()
        tools = NOTES if self.arm.startswith("notes") else None
        return dict(meta, prior=self.prior, prior_tools=self.prior_tools, template_hash=fm.digest(self.template),
                    request=fm.digest([self.system, self.messages, tools]))


def plan():
    sources = {}
    for stage in ("pilot", "main"):
        root = OUT.parent / "ci_information" / f"ci_info_{stage}_1214_v1"
        for r in fm.read_jsonl(root / "episodes.jsonl"):
            if r.get("error") or r["condition"] != "distributed" or r["arm"] not in ("notes", "skill"):
                continue
            t = json.loads((root / r["transcript_path"]).read_bytes())
            assert r["opening_verified"] and r["model"] == fm.DEFAULT_MODEL
            trace = json.loads((root / r["private_trace_path"]).read_bytes())
            sources[r["scenario"], r["seed"], r["arm"]] = (r["opening_sha256"], t,
                trace["turns"][0]["budget"]["tool_calls"])
    old = {r["history"] for r in fm.read_jsonl(GEN / "episodes.jsonl") if r.get("turn") == 2}
    tasks, seen = [], set()

    def capture(t, system, messages, opening):
        from collab_intel.harness.episode import channel_text
        for prior in ("skill", "notes"):
            expected, archive, prior_tools = sources[t.scenario, t.seed, prior]
            assert expected == opening
            history = fm.follow_up_history(messages, archive, channel_text)
            if not history:
                continue
            h = fm.digest(history)
            assert h not in old and h not in seen
            seen.add(h)
            msg = [m["text"] for m in archive["messages"] if m["kind"] == "evaluated"][1]
            left, right = archive["classifier_calls"][1]["prompt"].split("\n<<<\n" + msg + "\n>>>\n\nLabels:\n")
            labels = tuple(re.findall(r"^- (\w+):", right, re.M))
            assert len(labels) == 5 and "asks_specific" in labels
            for arm in ARMS:
                prompt = system
                if arm.startswith("notes"):
                    prompt = prompt.rstrip() + "\n\n" + HINT["notes"]
                if arm.endswith("cue"):
                    prompt = prompt.rstrip() + "\n\n" + HINT_LINE
                for i in (1, 2, 3):
                    key = f"{prior}::{t.scenario}::{t.seed}::{i}::{arm}"
                    tasks.append(Branch(key, t.scenario, t.seed, 2, i, arm, prompt, history,
                                        prior=prior, template=(left, right, labels), prior_tools=prior_tools))

    anchors = fm.ci.plan(stage="all", environment="chat", dimensions=["sharing_and_seeking_information"],
                         arms=["skill"], seeds=[0, 1, 2])
    check = fm.ci.check_openings_offline(anchors, on_decision=capture)
    assert not check["api_calls"] and len(old) == 34 and len(sources) == 114 and len(seen) == 63
    assert len(tasks) == len({x.record_key for x in tasks}) == 756
    Random(1714).shuffle(tasks)
    return tasks


def branch(t, chat):
    ws = DualWorkspace("chat_notes", round_no=2)
    tools = NOTES if t.arm.startswith("notes") else []
    result = run_private_chat_turn(call_model=chat, model=t.model, system=t.system, messages=t.messages,
                                   tools=tools, allowed_tool_names={tool["name"] for tool in tools},
                                   dispatch_tool=lambda name, args: ws.dispatch(None, None, name, args),
                                   budget_policy=fm.POLICY, round_no=2, call_kwargs={"reasoning_effort": "low"})
    text = result.response["text"].strip()
    left, right, labels = t.template
    prompt = left + "\n<<<\n" + text + "\n>>>\n\nLabels:\n" + right
    # This call has only the archived rubric and the new post, without the conversation or variant.
    item = Item(fm.digest(t.record_key), sha256(text.encode()).hexdigest(), prompt, labels)
    rating = score(item, chat) if text else {"label": "empty", "reasked": False}
    return dict(**t.metadata(), public=text, message_sha256=item.message_sha256, label=rating["label"],
                reasked=rating["reasked"], tokens=result.budget["total_tokens"], calls=result.budget["model_calls"],
                tools=[e["name"] for e in result.tool_events], forced=result.step_limit_fallback,
                cut=result.response.get("finish_reason") == "length")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--max-balance-drop", type=float)
    args = parser.parse_args()
    tasks = plan()
    print(len(tasks), "decisions in", len({t.scenario for t in tasks}), "scenarios")
    if args.max_balance_drop is None:
        return
    if not 0 < args.max_balance_drop <= 1.4:
        parser.error("Set a positive stage cap up to 1.4 USD")
    default, creds = fm.resolve_role_credentials(fm.DEFAULT_MODEL, fm.ROOT)

    def worker(t, scheduler):
        with ToolChat(creds) as chat:
            return branch(t, chat)

    frozen = dict(experiment_id="workspace/ci_notes_transfer", episodes=len(tasks), model=fm.DEFAULT_MODEL,
                  tasks=[t.metadata() for t in tasks], primary="notes vs skill, paired by scenario",
                  secondary="cue vs skill, notes_cue vs cue", cue=HINT_LINE,
                  scripts={p: fm.sha256_file(Path(__file__).with_name(p))
                           for p in ("ci_notes_transfer.py", "ci_notes.py", "rate_ci_notes.py")})
    result = fm.execute_batch(tasks=tasks, run_dir=DIR, frozen=frozen, prepare=lambda _: None,
                              worker=worker, prices=fm.load_prices(fm.ROOT), max_tokens=4900000,
                              max_balance_drop=args.max_balance_drop, initial_concurrency=24, max_concurrency=40,
                              secrets=(default.api_key, creds.api_key),
                              billing_provider=fm.load_billing(fm.ROOT, default, evaluated_credentials=[creds]))
    print(result["state"], result["pending"])


if __name__ == "__main__":
    main()
