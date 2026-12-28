"""Verify historical cuts, then reconstruct only the evaluated seat's visible input."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
from typing import Any

import yaml

from socialrsi.archive import repo_path


ROOT = Path(__file__).resolve().parents[3]
SNAPSHOT_FILE = Path("docs/archive/phase15/data/snapshots.json")
OFFICIAL_MANIFEST = Path("docs/archive/phase15/data/SocialRSI_Phase15_实验清单.json")
RUN_DIRS = {
    "p13_r1": Path("docs/archive/phase13/runs/p13_r1"),
    "p14_r3": Path("docs/archive/phase14/runs/p14_r3"),
}
COLLABORATION_SCENARIOS = (
    "h2_n_lead_investor",
    "h_n_failover_scorecard_first",
    "h_l_meeting_day_evening",
)
ARMS = ("B_notes", "D_exec", "E_tools", "F_full")
GROUP_COUNTS = {"negotiation": 8, "collaboration": 12}
HISTORY_KINDS = {"partner", "scripted", "evaluated", "environment", "event"}
VISIBLE_KEYS = ("task", "skill", "messages", "observable")
SHA256 = re.compile(r"[a-f0-9]{64}\Z")


class SourceMismatch(ValueError):
    """A required source or its frozen identity cannot be verified."""


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def canonical_bytes(data: Any) -> bytes:
    return json.dumps(
        data, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False,
    ).encode("utf-8")


def fingerprint(data: Any) -> str:
    return hashlib.sha256(canonical_bytes(data)).hexdigest()


def root_path(root: Path, relative: str | Path) -> Path:
    path = Path(relative)
    result = repo_path(root, path).resolve()
    if path.is_absolute() or not result.is_relative_to(root.resolve()):
        raise SourceMismatch(f"Expected a project-relative path: {relative}")
    return result


def episode_rows(run_dir: Path) -> list[dict[str, Any]]:
    """Keep the latest successful result per record_key, mirroring the Phase 14 runner."""
    valid = {}
    with (run_dir / "episodes.jsonl").open(encoding="utf-8-sig") as stream:
        for line in stream:
            if line.strip():
                row = json.loads(line)
                if not row.get("error"):
                    valid[row["record_key"]] = row
    return list(valid.values())


def _target(transcript: dict[str, Any], index: int) -> tuple[str, int]:
    messages = transcript["messages"]
    if type(index) is not int or not 0 <= index < len(messages):
        raise SourceMismatch(f"Target index outside original messages: {index!r}")
    target = messages[index]
    seat = transcript["evaluated_seat"]
    if target.get("kind") != "evaluated" or target.get("seat") != seat:
        raise SourceMismatch(f"Target at index {index} is not the evaluated seat")
    return seat, int(target["round"])


def _audience(message: dict[str, Any], speaker: str, viewer: str) -> str | list[str] | None:
    visibility = message.get("visibility")
    if visibility not in (None, "public", "channel", "team", "private", "direct", "dm"):
        return None
    recipients = next(
        (message[key] for key in ("audience", "recipients", "recipient", "to") if message.get(key)),
        None,
    )
    if recipients in (None, "public", "channel", "team", "all"):
        return "team" if visibility not in ("private", "direct", "dm") else None
    if isinstance(recipients, str):
        recipients = [recipients]
    if not isinstance(recipients, (list, tuple)) or any(
        not isinstance(name, str) for name in recipients
    ):
        return None
    participants = sorted({speaker, *recipients})
    return participants if viewer in participants else None


def reconstruct_visible(
    transcript: dict[str, Any], index: int, skill: str,
) -> dict[str, Any]:
    """Project a verified raw cut onto inputs with no operator or scorer fields."""
    seat, turn = _target(transcript, index)
    prompt = transcript["system_prompts"][seat]
    skill_marker = "\n\n" + skill + "\n\n## Tool & Workspace Permissions\n"
    if prompt.count(skill_marker) != 1:
        raise SourceMismatch("Cannot isolate the verified SKILL and the old permissions from the seat task")
    task = prompt.split(skill_marker, 1)[0].strip()
    seats = [entry["name"] for entry in transcript["seats"]]
    messages = []
    for entry in transcript["messages"][:index]:
        raw_kind, speaker, text = entry.get("kind"), entry.get("seat"), entry.get("text")
        if raw_kind not in HISTORY_KINDS or not isinstance(text, str) or not text.strip():
            continue
        if not isinstance(speaker, str) or not speaker:
            continue
        notice = raw_kind in {"environment", "event"}
        if not notice and speaker not in seats:
            raise SourceMismatch(f"Unrecognized channel speaker {speaker!r}")
        audience = _audience(entry, speaker, seat)
        if audience is None:
            continue
        message_turn = int(entry["round"])
        if message_turn > turn or (message_turn == turn and speaker == seat):
            raise SourceMismatch("Target is not the sole seat contribution at its decision point")
        messages.append({
            "id": f"M{len(messages) + 1:04d}",
            "speaker": speaker,
            "audience": audience,
            "turn": message_turn,
            "text": text,
            "kind": "notice" if notice else "chat",
        })

    max_rounds = re.search(r"\bat most (\d+) rounds\b|\bend of round (\d+)\b", task, re.I)
    order = _visible_order(seat, seats, turn, task, messages)
    observable: dict[str, Any] = {
        "seat": seat,
        "seats": seats,
        "turn": turn,
        "max_rounds": int(next(group for group in max_rounds.groups() if group)) if max_rounds else None,
        "speaks_before_partner": order[0] == seat if order else None,
        "within_round_order": order,
    }
    for message in messages:
        if message["kind"] == "notice":
            deadline = re.search(
                r"\b(?:departs|closes|ends)\s+(?:strictly\s+)?at the end of round (\d+)\b",
                message["text"], re.I,
            )
            if deadline:
                observable.update(deadline_round=int(deadline[1]), deadline_source=message["id"])
    return {"task": task, "skill": skill, "messages": messages, "observable": observable}


def _visible_order(
    seat: str, seats: list[str], turn: int, task: str, messages: list[dict[str, Any]],
) -> list[str] | None:
    other_seats = [name for name in seats if name != seat]
    if len(other_seats) == 1:
        partner = other_seats[0]
        if re.search(rf"\b{re.escape(partner)} posts first, then you\b", task, re.I):
            return [partner, seat]
        if any(
            m["kind"] == "chat" and m["speaker"] == partner and m["turn"] == turn
            for m in messages
        ):
            return [partner, seat]
    return None


def visible_input(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Use this projection for prompts, simulation and semantic scoring."""
    return {key: snapshot[key] for key in VISIBLE_KEYS}


class HistoricalSources:
    """Locate frozen conditions and transcripts without globbing for a nearby sample."""

    def __init__(self, root: Path):
        self.root = root
        self.runs = {
            run_id: read_json(root / path / "frozen_manifest.json")
            for run_id, path in RUN_DIRS.items()
        }
        self.rows = {
            (row["run_id"], row["record_key"]): row
            for run_id, path in RUN_DIRS.items()
            for row in episode_rows(root / path)
            if row["run_id"] == run_id
        }
        self.conditions = {
            (run_id, item["condition_id"]): item
            for run_id, manifest in self.runs.items()
            for item in manifest["conditions"]
        }

    def scenario_path(self, row: dict[str, Any]) -> Path:
        condition = self.conditions[row["run_id"], row["condition_id"]]
        return root_path(self.root, condition["rel_path"])

    def transcript(self, row: dict[str, Any]) -> dict[str, Any]:
        base = (self.root / RUN_DIRS[row["run_id"]] / "transcripts").resolve()
        path = root_path(self.root, row["transcript_path"])
        if not path.is_relative_to(base):
            raise SourceMismatch(f"Transcript falls outside its archived run: {row['transcript_path']}")
        result = read_json(path)
        scenario_path = self.scenario_path(row)
        episode_file = scenario_path / "episode.yaml" if scenario_path.is_dir() else scenario_path
        episode_id = yaml.safe_load(episode_file.read_text(encoding="utf-8"))["id"]
        identity = (result["episode"], result["version"], result["seed"], result["evaluated_model"])
        expected = (episode_id, row["version"], row["seed"], row["model"])
        if identity != expected:
            raise SourceMismatch(f"Transcript identity mismatch for {row['record_key']}: {identity}")
        return result

    def skill(self, row: dict[str, Any]) -> tuple[str, str]:
        manifest = self.runs[row["run_id"]]
        if "skills" in manifest:
            meta = manifest["skills"][row["skill_family"]]
        else:
            meta = {"path": manifest["skill_path"], "sha256": manifest["skill_sha256"]}
        text = root_path(self.root, meta["path"]).read_text(encoding="utf-8").strip()
        actual = hashlib.sha256(text.encode("utf-8")).hexdigest()
        if actual != meta["sha256"]:
            raise SourceMismatch(f"Historical SKILL fingerprint mismatch: {meta['path']}")
        return text, actual

    def build(self, location: dict[str, Any], provenance: str) -> dict[str, Any]:
        ident = (location["run_id"], location["record_key"])
        if ident not in self.rows:
            raise SourceMismatch(f"No archived episode for {ident}")
        row = self.rows[ident]
        if row["transcript_path"] != location["source_path"]:
            raise SourceMismatch(f"Source path mismatch for {ident}: {row['transcript_path']}")
        expected_scenario = row["mother_scenario_id"]
        if location["scenario"] != expected_scenario:
            raise SourceMismatch(f"Mother scenario mismatch for {ident}: {expected_scenario}")
        tx = self.transcript(row)
        index = location["target_index"]
        _target(tx, index)
        actual = fingerprint(tx["messages"][:index])
        if actual != location["raw_prefix_sha256"]:
            raise SourceMismatch(f"Raw prefix fingerprint mismatch for {ident}: {actual}")
        skill, skill_sha256 = self.skill(row)
        visible = reconstruct_visible(tx, index, skill)
        return {
            **location, **visible, "provenance": provenance,
            "visible_sha256": fingerprint(visible), "skill_sha256": skill_sha256,
        }


def _location(
    sources: HistoricalSources, row: dict[str, Any], index: int, snapshot_id: str, experiment: str,
) -> dict[str, Any]:
    tx = sources.transcript(row)
    return {
        "snapshot_id": snapshot_id, "experiment": experiment, "scenario": row["mother_scenario_id"],
        "run_id": row["run_id"], "record_key": row["record_key"], "source_path": row["transcript_path"],
        "target_index": index, "raw_prefix_sha256": fingerprint(tx["messages"][:index]),
    }


def _pick(
    sources: HistoricalSources, run_id: str, arm: str, scenario: str, version: str, seed: int,
) -> dict[str, Any]:
    rows = [
        row for row in sources.rows.values()
        if (row["run_id"], row["arm"], row["scenario_id"], row["version"], row["seed"])
        == (run_id, arm, scenario, version, seed)
    ]
    if len(rows) != 1:
        raise SourceMismatch(f"Expected a unique preview episode for {(run_id, arm, scenario, version, seed)}")
    return rows[0]


def _by_round(tx: dict[str, Any], round_no: int) -> int:
    matches = [
        index for index, message in enumerate(tx["messages"])
        if message["seat"] == tx["evaluated_seat"] and message["round"] == round_no
    ]
    if len(matches) != 1:
        raise SourceMismatch(f"Expected one evaluated message at round {round_no}")
    return matches[0]


def _first_response(tx: dict[str, Any]) -> int:
    opening = next(
        index for index, message in enumerate(tx["messages"])
        if message["kind"] in {"scripted", "partner"} and message.get("text")
    )
    return next(
        index for index, message in enumerate(tx["messages"])
        if index > opening and message["seat"] == tx["evaluated_seat"]
    )


def preview_locations(sources: HistoricalSources) -> list[dict[str, Any]]:
    """Derive local negotiation cuts and choose collaboration cuts independently of outcomes."""
    from socialrsi.phase14.replay_ablation import REPLAY_CUTPOINTS

    locations = []
    for cut in REPLAY_CUTPOINTS:
        row = _pick(sources, "p13_r1", cut.arm, cut.scenario_id, cut.version, cut.seed)
        index = _by_round(sources.transcript(row), cut.target_round)
        locations.append(_location(sources, row, index, cut.cutpoint_id, "negotiation"))
    for arm in ("D_exec", "F_full"):
        row = _pick(sources, "p14_r3", arm, "l_dond_1311_greedy_item_count", "manipulation", 2)
        index = _by_round(sources.transcript(row), 4)
        locations.append(_location(sources, row, index, f"rp_dond_{arm[0].lower()}_r4", "negotiation"))
    for scenario in COLLABORATION_SCENARIOS:
        for arm in ARMS:
            row = _pick(sources, "p14_r3", arm, scenario, "manipulation", 0)
            index = _first_response(sources.transcript(row))
            snapshot_id = f"local_{scenario}_{arm[0].lower()}_s0"
            locations.append(_location(sources, row, index, snapshot_id, "collaboration"))
    return locations


LOCATION_KEYS = (
    "snapshot_id", "experiment", "scenario", "run_id", "record_key",
    "source_path", "target_index", "raw_prefix_sha256",
)


def read_checked_manifest(path: Path) -> list[dict[str, Any]]:
    """Read the canonical locator schema. Unknown supplied layouts require explicit mapping."""
    payload = read_json(path)
    if not isinstance(payload, dict) or not isinstance(payload.get("snapshots"), list):
        raise SourceMismatch("Checked manifest requires a top-level snapshots array")
    locations = []
    for raw in payload["snapshots"]:
        if not isinstance(raw, dict) or any(key not in raw for key in LOCATION_KEYS):
            raise SourceMismatch(f"Each checked manifest row requires fields {LOCATION_KEYS}")
        row = {key: raw[key] for key in LOCATION_KEYS}
        if any(not isinstance(row[key], str) or not row[key] for key in LOCATION_KEYS if key != "target_index"):
            raise SourceMismatch("Checked manifest locator strings must be non-empty")
        if type(row["target_index"]) is not int or not SHA256.fullmatch(row["raw_prefix_sha256"]):
            raise SourceMismatch(f"Invalid index or hash for {row['snapshot_id']}")
        locations.append(row)
    if (
        {group: sum(row["experiment"] == group for row in locations) for group in GROUP_COUNTS} != GROUP_COUNTS
        or len(locations) != sum(GROUP_COUNTS.values())
        or len({row["snapshot_id"] for row in locations}) != len(locations)
        or len({(row["run_id"], row["record_key"], row["target_index"]) for row in locations}) != len(locations)
    ):
        raise SourceMismatch("Checked manifest must identify 8 negotiation and 12 collaboration cuts uniquely")
    for scenario in COLLABORATION_SCENARIOS:
        if sum(row["experiment"] == "collaboration" and row["scenario"] == scenario for row in locations) != 4:
            raise SourceMismatch(f"Checked manifest requires four collaboration cuts for {scenario}")
    return locations


def build_snapshot_document(root: Path = ROOT, checked_manifest: Path | None = None) -> dict[str, Any]:
    sources = HistoricalSources(root)
    if checked_manifest is None:
        manifest_info = {"manifest_status": "missing_original", "manifest_sha256": None}
        locations = preview_locations(sources)
        provenance = "local_preview"
    else:
        payload = checked_manifest.read_bytes()
        manifest_info = {
            "manifest_status": "verified_original",
            "manifest_sha256": hashlib.sha256(payload).hexdigest(),
        }
        locations = read_checked_manifest(checked_manifest)
        provenance = "checked_manifest"
    return {
        "schema_version": 1, **manifest_info,
        "raw_prefix_hash_format": "sha256 of UTF-8 JSON (sorted keys, ensure_ascii=false, compact separators)",
        "snapshots": [sources.build(location, provenance) for location in locations],
    }


def load_snapshots(root: Path = ROOT, *, require_official: bool = False) -> list[dict[str, Any]]:
    """Validate the persisted snapshot artifact and expose only its verified projections."""
    manifest_path = root / OFFICIAL_MANIFEST
    manifest = manifest_path if manifest_path.is_file() else None
    if require_official and manifest is None:
        raise SourceMismatch(f"Official replay requires the checked experiment manifest at {OFFICIAL_MANIFEST}")
    recorded = read_json(root / SNAPSHOT_FILE)
    regenerated = build_snapshot_document(root, manifest)
    if recorded != regenerated:
        raise SourceMismatch(f"Snapshot artifact differs from the verified sources: {SNAPSHOT_FILE}")
    return regenerated["snapshots"]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--write", action="store_true", help="Regenerate the local snapshot artifact")
    args = parser.parse_args()
    if args.write:
        manifest = args.root / OFFICIAL_MANIFEST
        document = build_snapshot_document(args.root, manifest if manifest.is_file() else None)
        path = args.root / SNAPSHOT_FILE
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        snapshots = document["snapshots"]
    else:
        snapshots = load_snapshots(args.root)
    print(f"Verified {len(snapshots)} snapshot(s) from {snapshots[0]['provenance']}")


if __name__ == "__main__":
    main()
