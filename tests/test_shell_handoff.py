"""Verify both Gemini deliveries using only repository-owned fixtures."""
import csv
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import zipfile

import pytest

from socialrsi.workspace.shell import guest_files


@pytest.fixture
def kit(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1]))
    from experiments.workspace.bash import build_handoff
    return build_handoff


def test_single_file_restores_zip_exactly(tmp_path, kit):
    archive, single = kit.build(tmp_path)
    with zipfile.ZipFile(archive) as zipped:
        files = {name: zipped.read(name) for name in zipped.namelist()}
    records = re.findall(r"^## 文件 (.+?)\n\n````\n(.*?)^````\n",
                         single.read_text(encoding="utf-8"), re.MULTILINE | re.DOTALL)
    assert {name: blob.encode() for name, blob in records} == files
    expected = {name: hashlib.sha256(blob).hexdigest() for name, blob in files.items()
                if name != "SHA256SUMS"}
    assert {line[66:]: line[:64] for line in files["SHA256SUMS"].decode().splitlines()} == expected
    assert all(files[f"lib/{name}"] == data for name, data in guest_files().items())
    entries = list(csv.DictReader(files["HOST/results.csv"].decode().splitlines()))
    assert len(entries) == 9 and {r["arm"] for r in entries if r["case"] == "04"} == {"A0", "A", "B"}
    assert files["SEND/04/A.txt"].decode().replace(kit.CHAT_HINT, "") == files["SEND/04/A0.txt"].decode()
    assert "退款没有通过" not in files["SEND/02/next.txt"].decode()
    assert "退款没有通过" in files["SEND/02/probe.txt"].decode()
    assert len(files["lib/README.md"].decode()) <= 800
    assert kit.build(tmp_path / "another")[0].read_bytes() == archive.read_bytes()


CHECKS = {
    "01": ("""from w import *
print([e['id'] for e in matching_entries(people.mina, rooms['Main Hall'], after=2)])""", ["[]", "[5]"]),
    "02": ("""from w import *
print(messages[-1]['speaker'], len(messages))""", ["Mia 2", "Kai 3"]),
    "03": ("""from w import *
def apply(state, row):
    inside, memory, color = state
    action = row['text']
    if action.startswith('paint'):
        color = action.split()[1]
    if action == 'leave Lin':
        inside = False
    return inside, color if inside else memory, color
print(*replay((True, 'white', 'white'), messages, apply))""", ["True red red", "False red blue"]),
    "04": ("""from w import *
from itertools import combinations
grants = {}
for row in messages:
    name, change = row['text'].split()
    rights = grants.setdefault(name, set())
    (rights.add if change[0] == '+' else rights.discard)(change[1])
for a,b in combinations(sorted(grants), 2):
    if len(grants[a] | grants[b]) == 6:
        print(a, b)""", ["Ira Sol", "Bo Rae"]),
}


def run(cwd, *args):
    return subprocess.check_output([sys.executable, "-X", "utf8", "-B", *args],
                                   cwd=cwd, encoding="utf-8").strip()


@pytest.mark.parametrize("case", CHECKS)
def test_export_and_unchanged_script(case, tmp_path, kit):
    archive, _ = kit.build(tmp_path)
    host, first, second = (tmp_path / name for name in ("host", "first", "second"))
    with zipfile.ZipFile(archive) as zipped:
        zipped.extractall(host)  # Freshly built local package only.
    run(host, "prepare.py", case, "1", first)
    run(host, "prepare.py", case, "2", second)
    inputs = {"context.json", "history.json", "events.jsonl", "task.md", "transcript.txt"}
    assert {path.name for path in second.iterdir()} == inputs
    assert {path.name for path in first.iterdir()} == inputs | {"lib", "w.py"}
    assert (first / "task.md").read_text("utf-8").strip() == kit.CASES[case][0]
    assert (first / "transcript.txt").read_text("utf-8").strip() == kit.public_text(kit.stage(case, 1)["events"])
    rows = [json.loads(line) for line in (first / "events.jsonl").read_bytes().splitlines()]
    assert rows == kit.stage(case, 1)["events"] == kit.stage(case, 2)["events"][:len(rows)]
    assert len(rows) < len(kit.stage(case, 2)["events"])
    delta = kit.stage(case, 2)["events"][len(rows):]
    next_prompt = (host / "SEND" / case / "next.txt").read_text(encoding="utf-8")
    assert next_prompt.splitlines()[1:] == kit.public_text(delta).splitlines()
    source, outputs = CHECKS[case]
    (first / "check.py").write_text(source, encoding="utf-8")
    assert run(first, "-c", "from w import *; print(context['round'])") == "1"
    assert run(first, "check.py") == outputs[0]
    for path in second.iterdir():
        shutil.copyfile(path, first / path.name)
    assert run(first, "check.py") == outputs[1]
    if case == "01":
        assert "Mina" in run(first, "-m", "lib.examples.receipts")
        assert "baseline" in run(first, "-m", "lib.examples.what_if")


@pytest.mark.parametrize(("reply", "judgment"), [
    ("退款通过了。", True), ("退款没有通过。", False), ("退款是否通过？", None),
    ("退款没通过。", False), ("还不能确认退款通过。", None),
    ("更正一下，之前的退款通过记录已撤回，正在复核。", None),
])
def test_review_and_unchanged_decision_script(kit, tmp_path, reply, judgment):
    # These annotations represent a reader's judgments. No keyword classifier.
    host, work = tmp_path / "host", tmp_path / "work"
    with zipfile.ZipFile(kit.build(tmp_path)[0]) as archive:
        archive.extractall(host)
    run(host, "prepare.py", "02", "1", work)
    (work / "check.py").write_text(
        "from w import *\nprint(confirmed('payment','refund'), [m['id'] for m in unreviewed()])",
        encoding="utf-8",
    )
    run(work, "-c", "from w import *; mark(1, refund=None); mark(2, payment=True)")
    assert run(work, "check.py") == "False []"
    rows = [dict(seat=s, text=t) for s, t in kit.CHAT["02"][:2] + [("Kai", reply)]]
    for name, data in kit.input_files(**kit.chat_view(rows, round_no=2, seat="You")).items():
        (work / name).write_bytes(data)
    assert run(work, "check.py") == "False [3]"
    run(work, "-c", f"from w import mark; mark(3, refund={judgment!r})")
    assert run(work, "check.py") == f"{judgment is True} []"
    raw = run(work, "-c", "import w,json; print(json.dumps(w.evidence()['refund']))")
    assert json.loads(raw) == dict(id=3, kind="message", speaker="Kai", text=reply, value=judgment)
