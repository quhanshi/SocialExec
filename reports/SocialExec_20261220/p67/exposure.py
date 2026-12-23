"""Check for duplicate environments in prior local episode logs without exporting their contents."""
from __future__ import annotations

from collections import Counter
import json

from .design import HERE, ROOT, RUN, GAMES, canonical, design, frozen, pool

FIELDS = ("benchmark", "item_id", "env_seed", "opening_sha256", "pair_key")


def reservation(earlier, fixtures, study, reserved):
    """Produce an exclusion list. Never initialize a game or publish unplayed identifiers."""
    result = {}
    for g in GAMES:
        current = [r["task"] for r in study if r["task"]["benchmark"] == g]
        consumed = {r["item_id"] for r in current}
        future = [t for t in pool(g) if t.item_id not in consumed]
        items = {t.item_id for t in future}
        assert len(items) == reserved[g]
        raw = {x for x in earlier if x[0] == g}
        synthetic = raw & fixtures
        other = (raw - synthetic) | {tuple(r[k] for k in FIELDS) for r in current}

        def matching(rows):
            return {key: len({getattr(t, key) for t in future} & {r[i] for r in rows})
                    for i, key in enumerate(FIELDS[1:], 1)}

        overlaps = matching(other)
        assert not any(overlaps.values()), (g, overlaps)
        result[g] = dict(exclude_from_formal_evaluation=sorted(consumed), remaining_count=len(items),
                         remaining_items_sha256=canonical(sorted(items)), overlaps_with_known=overlaps,
                         prior_nonfixtures=len(raw - synthetic), fixture_count=len(synthetic),
                         overlaps_with_fixtures=matching(synthetic))
    return result


def audit():
    previous, sources, failures = set(), Counter(), Counter()
    fixtures = set()
    for path in sorted((ROOT / "runs").rglob("episodes.jsonl")):
        if path.is_relative_to(RUN):
            continue
        seen = set()
        with path.open(encoding="utf-8-sig") as handle:
            for line in handle:
                if '"benchmark"' not in line or not any(f'"{g}"' in line for g in GAMES):
                    continue
                try:
                    row = json.loads(line)
                except ValueError:
                    failures["unreadable"] += 1
                    continue
                if not isinstance(row, dict) or row.get("benchmark") not in GAMES:
                    continue
                if not all(k in row for k in FIELDS):
                    failures["incomplete"] += 1
                    continue
                identity = tuple(row[k] for k in FIELDS)
                previous.add(identity)
                if row["opening_sha256"] == "test" and row.get("protocol_version") in ("fixture", "test"):
                    fixtures.add(identity)
                seen.add(row["benchmark"])
        sources.update(seen)
    results = {}
    study = design()["local_rows"]
    for g in GAMES:
        prior = [x for x in previous if x[0] == g]
        cases = [r["task"] for r in study if r["task"]["benchmark"] == g]
        overlaps = {key: len({r[key] for r in cases} & {x[i] for x in prior})
                    for i, key in enumerate(FIELDS[1:], 1)}
        results[g] = dict(previous_conditions=len(prior), log_files=sources[g],
                          new_conditions=len(cases), overlaps=overlaps,
                          prior_digest=canonical(sorted(prior, key=str)))
    obj = dict(scope="prior runs/**/episodes.jsonl", total_conditions=len(previous),
               skipped_lines=dict(failures), results=results)
    frozen(HERE / "exposure.json", obj)
    frozen(HERE / "holdout.json", reservation(previous, fixtures, study, design()["reserved"]))
    print(obj)


if __name__ == "__main__":
    audit()
