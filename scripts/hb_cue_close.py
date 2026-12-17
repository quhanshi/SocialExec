"""Four contemporaneous conditions from the same frozen pre-discussion prefixes."""
import argparse
from dataclasses import replace
import json
from pathlib import Path
from random import Random

from hb_cue import ROOT, MAIN, ToolChat, HINT_LINE, hb, design

DIR = ROOT / "hb_cue_close212_v1"
ARMS = ("base", "skill", "notes_no_skill", "notes")


def run(cap):
    old, openings, prefixes = design("main")
    ref = json.loads((MAIN / "frozen_manifest.json").read_bytes())
    skill, _, digest = hb.load_universal_skill()
    assert digest == ref["skill_hash"] and openings == ref["openings"]
    assert hb.DEFAULT_MODEL == ref["model"] and HINT_LINE == ref["reminders"]["cue"]
    for path, old_hash in ref["hashes"].items():
        assert hb.sha256_file(hb.ROOT / path) == old_hash, path
    rng = Random(1731)
    originals = [t for t in old if t.arm == "skill_cue"]
    rng.shuffle(originals)
    tasks = []
    for t in originals:
        group = [replace(t, arm=a) for a in ARMS]
        rng.shuffle(group)
        tasks.extend(group)
    assert len({t.record_key for t in tasks}) == len(tasks) == 212
    print(len(tasks), "episodes, 53 fixed prefixes", hb.DEFAULT_MODEL, flush=True)
    if cap is None:
        return
    if not 0 < cap <= 1.55:
        raise ValueError("Use a positive threshold up to USD 1.55")
    frozen = dict(experiment_id="workspace/hb_cue_close", model=hb.DEFAULT_MODEL, effort="low",
                  rounds=2, episodes=len(tasks), keys=[t.record_key for t in tasks], openings=openings,
                  primary="notes_no_skill - base focal final accuracy, clustered by question",
                  secondary="(notes_no_skill - base) - (notes - skill), majority and corrections",
                  reminder=HINT_LINE, skill_hash=digest, source=hb.sha256_file(MAIN / "frozen_manifest.json"),
                  driver=hb.sha256_file(Path(__file__)))
    default, creds = hb.resolve_role_credentials(hb.DEFAULT_MODEL, hb.ROOT)

    def worker(task, scheduler):
        interface = "notes" if task.arm == "notes_no_skill" else task.arm
        prompt = skill if task.arm in ("notes", "skill") else ""
        with ToolChat(creds) as chat:
            record, trace = hb.play(replace(task, arm=interface), chat, skill=prompt,
                                    prefix=prefixes[task.question.id], reminder=HINT_LINE)
        record.update(arm=task.arm, record_key=task.record_key, trace=f"transcripts/{task.record_key}.json")
        hb.save_snapshot(DIR / record["trace"], trace)
        return record

    result = hb.execute_batch(tasks=tasks, run_dir=DIR, frozen=frozen, worker=worker, prepare=lambda _: None,
                              prices=hb.load_prices(hb.ROOT), billing_provider=hb.load_billing(
                                  hb.ROOT, default, evaluated_credentials=[creds]),
                              max_balance_drop=cap, initial_concurrency=32, max_concurrency=50,
                              max_tokens=6800000, secrets=(default.api_key, creds.api_key))
    print(result["state"], result["pending"])


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--max-balance-drop", type=float)
    run(p.parse_args().max_balance_drop)
