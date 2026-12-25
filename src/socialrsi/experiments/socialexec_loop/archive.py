"""Sealed pre-face runs. Only exact, known read-only proofs can opt in to index ranks."""
from contextlib import contextmanager
from contextvars import ContextVar
import json

from .plan import dump, require, sha

# Old programs compare rank with height. Never resume these runs under the face-value protocol.
# Bind BOTH the launch manifest and completed payload hashes. Replay still checks every wire body.
SEALED = {
    "socialexec_loop_screen_01": (
        "3a928fb3a663f452f0d4e8669b854288768d939c4556efbc5a75c64b024e710e",
        "replay.json", "600925324deb38db15cc1bd7792f80ee3f5e49f5f1a48f8f05f61b681957aa5b"),
    "skill_paired_01": (
        "fbe0eb3c2945bf9490643f1c5ba0af00d91f77451b38f437c11e1666eaef843a",
        "verified.json", "01508fa17124e34bef7f57def030c5a700805f41949fd7f964a3514fdb177311"),
    "workspace_pytest_screen_01": (
        "dec578c5d9b257db713328fea7826aefb3358feb6f5915a8bf17dd6a778e0edc",
        "verified.json", "50edaef3a4e62bd3cb25086c9af80163cb7741c7bcaedb0ab6afab749d97d9f5"),
}
_legacy = ContextVar("hanabi_index_replay", default=False)


def verify(root, recorded, protocol, rows):
    expected, filename, digest = SEALED[protocol]
    require(recorded.get("protocol") == protocol and sha(dump(recorded)) == expected
            and (root / "CLOSED").is_file(), "unknown or unsealed historical design")
    proof = (root / filename).read_bytes()
    require(sha(proof) == digest and json.loads(proof)["rows"] == {k: sha(v) for k,v in rows.items()},
            "historical proof or result changed")


def uses_faces(game):
    return game == "hanabi" and not _legacy.get()


@contextmanager
def replay_indices(enabled=True):
    """Set inside each replay worker. Parallel live workers keep the new default."""
    token = _legacy.set(enabled)
    try:
        yield
    finally:
        _legacy.reset(token)


def replay_answers(db, read):
    """Apply only the sealed metadata correction from the original loop completion tool."""
    metadata = dict(db.execute("SELECT k,v FROM pin WHERE k LIKE 'format_%'"))
    require(json.loads(metadata.get("format_tool", "null")) ==
            "588c44d9b43633b4ef2748a7637b99f4936e98c7f4cfdcacc37e546f9af94cbb",
            "unknown historical normalization")
    fixes = {}
    for key, value in metadata.items():
        if key == "format_tool":
            continue
        for item in json.loads(value):
            require(key == "format_" + item["scenario"] and item["trial"] == 2
                    and item["ignored_field"] == "type=json_object", "invalid historical correction")
            fixes[item["scenario"], item["turn"], item["trial"]] = item

    def normalized(scenario, turn, trial, messages):
        text = read(scenario, turn, trial, messages)
        item = fixes.get((scenario, turn, trial))
        if item is None:
            return text
        obj = json.loads(text)
        require(sha(text) == item["original_sha256"] and obj.pop("type", None) == "json_object"
                and sha(dump(obj)) == item["normalized_sha256"], "historical correction mismatch")
        return dump(obj)
    return normalized
