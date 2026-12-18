"""Replay only the four reviewed R3 submissions inside the offline Docker backend."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import sys
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[3]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT / "src"))
from socialrsi.workspace.shell_backend import ShellBackend
from socialrsi.workspace.shell_views import chat_view
from socialrsi.workspace.shell import guest_files, input_files

KIT = ROOT / "docs/research/gemini-sandbox/SocialExec-Gemini-R3.zip"
RESULTS = ROOT / "external/SocialExec-R3-results/artifacts"
SCRIPTS = {
    "01": ("check_handover.py", "c8c1d2cf373a53e579ecda2b4392d58008accb471bcdb68cc11daaec7605c30d"),
    "02": ("check_release.py", "171b997e7d2d8fe832b85ccb743078153f8fa32b31d6ae39ff2f6317be43852f"),
    "03": ("check_plan.py", "6c6b6f24d060e76bb4c3ead6d2ee784a9c763f037dc7c2000ba2937bc60da827"),
    "04": ("check_duty.py", "a9f707ec0d5256e1c743e4c1172c55cad59ae9809dbe98d9563ac724d531b7af"),
}


def run(*, current=False):
    if sha256(KIT.read_bytes()).hexdigest() != "ac38227580753191be73d335c51b571e09afe8de44525589602d73a7adec08a2":
        raise ValueError("Expected frozen R3 archive")
    backend = ShellBackend()
    log = []
    with ZipFile(KIT) as z:
        lib = guest_files() if current else {k[4:]: z.read(k) for k in z.namelist() if k.startswith("lib/")}

        def execute(label, command, files, inputs, expected_exit=0):
            result, updated = backend.run(command, files, inputs, lib)
            if (result.sandbox_error or result.timed_out or result.snapshot_error
                    or result.exit_code != expected_exit or result.truncated):
                raise RuntimeError(label, result)
            log.append(dict(label=label, command=command, exit_code=result.exit_code,
                            stdout=result.stdout, stderr=result.stderr,
                            inputs={k: sha256(v).hexdigest() for k,v in inputs.items()},
                            files={k: sha256(v).hexdigest() for k,v in files.items()}))
            print(label, result.stdout.strip(), result.stderr.strip(), flush=True)
            return updated

        for case, (script, digest) in SCRIPTS.items():
            for turn in (1, 2):
                data = {k: z.read(f"HOST/inputs/{case}/{turn}/{k}")
                        for k in ("context.json", "history.json", "events.jsonl")}
                for arm in "AB":
                    folder = RESULTS / f"{case}_{arm}/r{turn}"
                    for key, expected in data.items():
                        if (folder / key).read_bytes() != expected:
                            raise ValueError(folder, key)
                source = (RESULTS / f"{case}_B/r{turn}" / script).read_bytes()
                if sha256(source).hexdigest() != digest:
                    raise ValueError("Unreviewed source", script)
                if turn == 1:
                    files = {script: source}
                if files[script] != source:
                    raise ValueError("Script changed")
                files = execute(f"{case}-B/{turn}", f"python {script}", files, data)
                if case == "01":
                    if turn == 1:
                        check = b"from w import *\nprint(entered(people.mina,rooms.main_hall,after=2),pending())\n"
                        scratch = execute("01/ambiguous", "python check.py", {"check.py": check}, data, 1)
                        scratch = execute("01/typo", "python -c 'from w import *; print(people.mna)'", scratch, data, 1)
                        scratch = execute("01/repair", """sed -i "s/rooms.main_hall/rooms['Main Hall']/" check.py &&
python -c 'from w import *; expect_entry(people.mina,rooms["Main Hall"])' &&
python check.py""", scratch, data)
                    else:
                        execute("01/reuse", "python check.py", scratch, data)
            if case == "02":
                for text in ("退款通过了。", "退款没有通过。", "退款是否通过？", "还不能确认退款通过。", "退款没通过。"):
                    rows = [{"seat": "Kai", "text": "支付和退款都跑完了。"},
                            {"seat": "Mia", "text": "我看到了支付通过的记录。"},
                            {"seat": "Kai", "text": text}]
                    inputs = input_files(**chat_view(rows, round_no=2, seat="You"))
                    execute(f"02/probe/{text}", f"python {script}", {script: source}, inputs)
    return log


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--current", action="store_true", help="Check current library against frozen R3 logs")
    args = parser.parse_args()
    path = Path(__file__).with_name("r3-replay.json")
    log = run(current=args.current)
    if args.current:
        def comparable(records):
            # Traceback line numbers move as the guest library evolves.
            return [{**r, "stderr": r["stderr"].splitlines()[-1:]} for r in records]

        if comparable(log) != comparable(json.loads(path.read_bytes())):
            raise RuntimeError("R3 replay changed")
        print(f"Matched {len(log)} frozen R3 executions.")
    else:
        path.write_text(json.dumps(log, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
