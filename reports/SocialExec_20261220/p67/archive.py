"""Recheck the fixed historical text pool using native engines. Emit submitted moves only."""
from concurrent.futures import ThreadPoolExecutor
import json

from .design import HERE, ROOT, ARCHIVES, P66, GAMES, MODEL, frozen, pool, read, sha256_file, table
from .world import replay


def collect():
    old = {r["pair"] for r in table(P66 / "pairs.csv")}
    screen = {x.pair_key: x.manifest_entry() for g in GAMES for x in pool(g, "screen")}
    rows, sources, episodes = [], {}, []
    for name, expected in ARCHIVES.items():
        path = ROOT / "runs" / name
        meta = read(path / "frozen_manifest.json")
        log = path / "episodes.jsonl"
        traces = {}
        for f in (path / "transcripts").glob("*.json"):
            trial = read(f)
            if trial["arm"] == "text_base":
                assert trial["pair_key"] not in traces
                traces[trial["pair_key"]] = trial
        sources[name] = dict(records_sha256=sha256_file(log), manifest_sha256=sha256_file(path / "frozen_manifest.json"),
                             limits=meta["budget"])
        assert meta["budget"]["max_tokens_per_call"] == 32768
        count = 0
        for line in log.read_text(encoding="utf-8").splitlines():
            r = json.loads(line)
            key = r["pair_key"]
            if r["arm"] != "text_base" or key in old:
                continue
            spec = screen[key]
            assert r["model"] == MODEL and r["reasoning_effort"] == "low"
            assert not r["parse_failed"] and r["primary_score"] is not None
            assert r["tool_calls"] == 0 and r["model_calls"] > 0
            for k in ("item_id", "env_seed", "repeat", "opening_sha256", "split", "protocol_version",
                      "other_roles", "evaluated_seat", "run_mode", "benchmark", "arm"):
                assert r[k] == spec[k], (k, key)
            steps = traces[key]["turns"]
            assert not any(turn["used_fallback"] or turn["budget"]["tool_calls"] for turn in steps)
            moves = [turn["audit"]["submitted_action"]["payload"] for turn in steps]
            rows.append(dict(panel="archive", wave=None, index=None, task=spec, source=name))
            episodes.append((spec, "archive", moves, r["primary_score"], r["termination_reason"]))
            count += 1
        assert count == expected, (name, count)
    assert len(rows) == len({r["task"]["pair_key"] for r in rows}) == 45
    with ThreadPoolExecutor(max_workers=3) as pooler:
        proofs = list(pooler.map(lambda x: replay(*x), episodes))
    frozen(HERE / "archive.json", dict(conditions=rows, sources=sources, episodes=proofs))
    print(len(rows), "archived text games confirmed,", sum(len(x["moves"]) for x in proofs), "decisions")


if __name__ == "__main__":
    collect()
