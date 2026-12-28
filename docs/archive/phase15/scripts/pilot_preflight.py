"""Zero-call check of proposed transfer scenarios, native seats, checkers and historical exposure."""

from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
CI = ROOT / "external" / "collaborative-intelligence"
sys.path.insert(0, str(CI / "src"))

from collab_intel.harness.checker import checker_for
from collab_intel.harness.episode import build_seats, load_episode, render_system


PRIMARY = ("n_jersey_teams", "x_sensor_placement", "h_l_db_restore_source", "h_x_puzzlehunt_tiles")
MODEL = "deepseek-v4.1-flash-1017"


def review_primary() -> dict:
    scenarios = CI / "benchmark" / "scenarios"
    inventory = {p.parent.name: p.parent for p in scenarios.glob("*/*/episode.yaml")}
    ancestry: dict[str, set[str]] = {name: {name} for name in inventory}
    for name, directory in inventory.items():
        record = directory / "record.json"
        if not record.is_file():
            continue
        data = json.loads(record.read_text(encoding="utf-8-sig"))
        for key in ("hardening_pilot_of", "variant_of", "derived_from", "based_on"):
            parent = data.get(key)
            if isinstance(parent, str) and re.fullmatch(r"[a-z][a-z0-9_]+", parent.split("/")[-1]):
                ancestry[name].add(parent.split("/")[-1])

    def family(sid: str) -> set[str]:
        related = ancestry[sid].copy()
        while True:
            closure = related.union(*(values for values in ancestry.values() if values & related))
            if closure == related:
                return related
            related = closure

    families = {sid: family(sid) for sid in PRIMARY}
    names = set().union(*families.values())
    pattern = re.compile(r"(?<![a-z0-9_])(?:" + "|".join(map(re.escape, sorted(names))) + r")(?=__|[^a-z0-9_]|$)")
    history = {name: set() for name in names}
    checked = 0
    roots = [ROOT / "results", *(ROOT / f"phase{i}" for i in range(2, 15))]
    for directory in roots:
        for path in directory.rglob("*"):
            if not path.is_file() or path.suffix not in {".json", ".jsonl", ".md", ".csv", ".yaml"}:
                continue
            relative = path.relative_to(ROOT).as_posix()
            parts = path.relative_to(ROOT).parts
            if not any(p in {"runs", "raw", "transcripts", "results"} or p.startswith("results_") for p in parts):
                continue
            checked += 1
            matches = set(pattern.findall(relative))
            with path.open(encoding="utf-8-sig", errors="replace") as handle:
                for line in handle:
                    matches.update(pattern.findall(line))
            for name in matches:
                history[name].add(relative)

    rows = []
    for sid in PRIMARY:
        directory = inventory[sid]
        ep, rec, _ = load_episode(directory)
        seats = build_seats(ep, rec, "manipulation", MODEL, ["p14-partner"] * len(ep["seats"]))
        prompt = render_system(ep, rec, seats[0], seats, "manipulation")
        checker = ep["checker"]["type"]
        related = sorted(families[sid])
        rows.append({
            "candidate": sid, "dimension": ep["dimension"],
            "declared_source_family": related, "run_evidence": {x: sorted(history[x]) for x in related},
            "source_fingerprint": {p: hashlib.sha256((directory / p).read_bytes()).hexdigest()
                                   for p in ("episode.yaml", "record.json")},
            "version_listed": "manipulation" in ep["versions"],
            "seats": [(seat["name"], seat["kind"]) for seat in seats],
            "native_checker": checker, "checker_loaded": callable(checker_for(checker)),
            "native_evaluated_prompt_chars": len(prompt),
            "native_protocol": ep["protocol"],
        })
    return {"status": "offline_primary_candidates_only", "run_files_checked": checked,
            "family_scope": "Links declared in native records; additional same-source evidence requires review.",
            "rows": rows}


if __name__ == "__main__":
    result = review_primary()
    target = ROOT / "docs/archive/phase15" / "verification" / "pilot_primary_preflight.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(target)
