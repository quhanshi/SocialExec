"""Frozen 5-player AvalonBench opening catalog and generator."""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import itertools
import json
from pathlib import Path
import random
from typing import Any

RESOURCE_ROOT = Path(__file__).resolve().parents[5] / "resources" / "benchmarks" / "avalon"
DEFAULT_OPENINGS_PATH = RESOURCE_ROOT / "openings_v1.json"
UPSTREAM_REPO = "https://github.com/jonathanmli/Avalon-LLM"
UPSTREAM_COMMIT = "2439c6b50df7b45bae4cfcaa67e1d973e4dd8fa5"
STANDARD_5P_ROLES = ("Merlin", "Servant", "Servant", "Minion", "Assassin")


@dataclass(frozen=True)
class AvalonOpening:
    opening_id: str
    split: str
    num_players: int
    role_names: tuple[str, ...]
    evaluated_seat: int
    quest_leader: int
    env_seed: int
    leader_offset: int
    role_permutation_id: int

    def opening_sha256(self) -> str:
        payload = {
            "num_players": self.num_players,
            "role_names": list(self.role_names),
            "evaluated_seat": self.evaluated_seat,
            "quest_leader": self.quest_leader,
            "env_seed": self.env_seed,
        }
        return hashlib.sha256(json.dumps(payload, sort_keys=True).encode("utf-8")).hexdigest()


def _all_5p_role_permutations() -> list[tuple[str, ...]]:
    return sorted(set(itertools.permutations(STANDARD_5P_ROLES)))


def build_frozen_openings(
    out_path: Path = DEFAULT_OPENINGS_PATH,
    *,
    split_seed: int = 1701,
) -> dict[str, Any]:
    """Deterministically generate strictly disjoint smoke (2), screen (60), and holdout (60) openings."""
    rng = random.Random(split_seed)
    perms = _all_5p_role_permutations()
    assert len(perms) == 60

    # Balance 60 screen openings across all 60 role permutations, 5 evaluated_seat values (12 each),
    # and 5 relative leader offsets (quest_leader - evaluated_seat) % 5 (12 each).
    perm_indices = list(range(len(perms)))
    rng.shuffle(perm_indices)

    used_keys: set[tuple[tuple[str, ...], int, int]] = set()
    openings: list[dict[str, Any]] = []

    def make_entry(
        opening_id: str,
        split: str,
        perm_idx: int,
        evaluated_seat: int,
        quest_leader: int,
        env_seed: int,
    ) -> dict[str, Any]:
        roles = perms[perm_idx]
        assert roles[evaluated_seat] == "Servant"
        key = (roles, evaluated_seat, quest_leader)
        if key in used_keys:
            raise ValueError(f"Duplicate opening key: {key}")
        used_keys.add(key)
        return {
            "opening_id": opening_id,
            "split": split,
            "num_players": 5,
            "role_names": list(roles),
            "evaluated_seat": evaluated_seat,
            "quest_leader": quest_leader,
            "env_seed": env_seed,
            "leader_offset": (quest_leader - evaluated_seat) % 5,
            "role_permutation_id": perm_idx,
        }

    # Group the 60 permutations by their unordered Servant-seat pair {i, j}.
    # Each of the 10 pairs has 3! = 6 permutations; splitting 3 to seat i and 3 to seat j
    # guarantees exact 12 permutations per seat (4 pairs * 3 = 12) across all 60 permutations.
    by_pair: dict[tuple[int, int], list[int]] = {}
    for idx, roles in enumerate(perms):
        s_pair = tuple(i for i, r in enumerate(roles) if r == "Servant")
        assert len(s_pair) == 2
        by_pair.setdefault((s_pair[0], s_pair[1]), []).append(idx)

    per_seat_perms: dict[int, list[int]] = {s: [] for s in range(5)}
    for (s1, s2), pids in sorted(by_pair.items()):
        shuffled = list(pids)
        rng.shuffle(shuffled)
        per_seat_perms[s1].extend(shuffled[:3])
        per_seat_perms[s2].extend(shuffled[3:])

    by_seat_count = {s: len(per_seat_perms[s]) for s in range(5)}
    assigned_screen: list[tuple[int, int, int]] = []
    for s in range(5):
        rng.shuffle(per_seat_perms[s])
    for round_idx in range(12):
        for s in range(5):
            chosen_p = per_seat_perms[s][round_idx]
            offset = (round_idx + s) % 5
            quest_leader = (s + offset) % 5
            assigned_screen.append((chosen_p, s, quest_leader))
    rng.shuffle(assigned_screen)

    for idx, (perm_idx, seat, leader) in enumerate(assigned_screen, 1):
        openings.append(
            make_entry(
                f"av_screen_{idx:03d}",
                "screen",
                perm_idx,
                seat,
                leader,
                env_seed=10000 + idx,
            )
        )

    # Smoke: 2 disjoint openings using the *other* Servant seat and distinct leader
    smoke_count = 0
    for perm_idx in perm_indices:
        if smoke_count >= 2:
            break
        roles = perms[perm_idx]
        servant_seats = [i for i, r in enumerate(roles) if r == "Servant"]
        for s in servant_seats:
            leader = (s + smoke_count) % 5
            if (roles, s, leader) not in used_keys:
                smoke_count += 1
                openings.append(
                    make_entry(
                        f"av_smoke_{smoke_count:03d}",
                        "smoke",
                        perm_idx,
                        s,
                        leader,
                        env_seed=9000 + smoke_count,
                    )
                )
                break

    # Holdout: 60 additional disjoint openings using the remaining Servant seats / leaders
    holdout_count = 0
    for perm_idx in reversed(perm_indices):
        if holdout_count >= 60:
            break
        roles = perms[perm_idx]
        servant_seats = [i for i, r in enumerate(roles) if r == "Servant"]
        for s in servant_seats:
            leader = (s + (holdout_count % 5)) % 5
            if (roles, s, leader) not in used_keys:
                holdout_count += 1
                openings.append(
                    make_entry(
                        f"av_holdout_{holdout_count:03d}",
                        "holdout",
                        perm_idx,
                        s,
                        leader,
                        env_seed=20000 + holdout_count,
                    )
                )
                break

    assert len(used_keys) == 122
    payload = {
        "schema_version": 1,
        "upstream_repo": UPSTREAM_REPO,
        "upstream_commit": UPSTREAM_COMMIT,
        "split_seed": split_seed,
        "counts": {"smoke": 2, "screen": 60, "holdout": 60},
        "screen_seat_counts": by_seat_count,
        "openings": openings,
    }
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return payload


def load_avalon_openings(
    split: str | None = None,
    *,
    path: str | Path = DEFAULT_OPENINGS_PATH,
) -> tuple[AvalonOpening, ...]:
    raw = json.loads(Path(path).read_text(encoding="utf-8"))
    items = []
    for row in raw["openings"]:
        if split is not None and row["split"] != split:
            continue
        items.append(
            AvalonOpening(
                opening_id=row["opening_id"],
                split=row["split"],
                num_players=int(row["num_players"]),
                role_names=tuple(row["role_names"]),
                evaluated_seat=int(row["evaluated_seat"]),
                quest_leader=int(row["quest_leader"]),
                env_seed=int(row["env_seed"]),
                leader_offset=int(row["leader_offset"]),
                role_permutation_id=int(row["role_permutation_id"]),
            )
        )
    return tuple(items)
