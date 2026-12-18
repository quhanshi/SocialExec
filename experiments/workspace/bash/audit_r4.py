"""Reproduce R4 outputs with reviewed scripts in offline Docker. No provider calls."""
from hashlib import sha256
import json
from pathlib import Path
import shlex
import sys
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[3]
if __name__ == "__main__":
    sys.path.insert(0, str(ROOT / "src"))
from socialrsi.workspace.shell_backend import ShellBackend

KIT = ROOT / "docs/research/gemini-sandbox/SocialExec-Gemini-R4.zip"
ROOT_DATA = ROOT / "external/SocialExec-R4-results/artifacts"
SCRIPTS = {
    "01": ("check_handover.py", "8dc0136e60707b81f14b3a1cad4bb90eac08abb1bc13099eda139ee7262cb0fb"),
    "02": ("check_release.py", "5d96c0356a5249619027247c2b5279d76248b35df1b6ee43fb46352f0576a5ca"),
    "03": ("check.py", "752d91e3a43d8d702943b717be3bdee9e97a39f67d1a44a87c3d12cefc3f0390"),
    "04": ("check_duty.py", "b969a6e2fa2f648f030600757e444d673112f540a10e4749da97a78f72047c49"),
    "probe": ("check_branch.py", "b1813063dc79fcce822774b1724063a405b0e4fe01ec5909f7b397564ce93bb5"),
}
INPUTS = ("events.jsonl", "history.json", "context.json")
EXPECTED = {
    "01": ("CAN_FINISH: False", "SUPPORTING_EVENT_IDS: [5]"),
    "02": ("DECISION: HOLD", "DECISION: HOLD"),
    "03": ("SHORTEST_PLAN: ['leave Lin', 'paint blue']", "SHORTEST_PLAN: finish"),
    "04": ("(Ira, Sol):", "(Bo, Rae):"),
}


def require(ok, label):
    if not ok:
        raise ValueError(label)


def script(directory, case):
    name, expected = SCRIPTS[case]
    content = (directory / name).read_bytes()
    require(sha256(content).hexdigest() == expected, directory)
    return {name: content}


def run():
    require(sha256(KIT.read_bytes()).hexdigest() ==
            "021061c7040faf3513582318f8d0efdd5442ee3b2fa9e358759b34a896f84e31", "R4 archive changed")
    backend, log = ShellBackend(), []
    with ZipFile(KIT) as z:
        lib = {k[4:]: z.read(k) for k in z.namelist() if k.startswith("lib/")}
        for group in "01-A 01-B 02-A 02-B 03-A 03-B 04-A0 04-A 04-B".split():
            for turn in [1, 2]:
                d = ROOT_DATA / group / f"r{turn}"
                for key in INPUTS:
                    require((d / key).read_bytes() == z.read(f"HOST/inputs/{group[:2]}/{turn}/{key}"), d)
                for name, data in lib.items():
                    require((d / "lib" / name).read_bytes() == data, d)

    def execute(label, folder, files, command, inputs=None):
        if inputs is None:
            inputs = {k: (folder/k).read_bytes() for k in INPUTS}
        result, after = backend.run(command, files, inputs, lib)
        require(not (result.sandbox_error or result.snapshot_error or result.timed_out or result.truncated)
                and result.exit_code == 0, (label, result))
        log.append(dict(label=label, command=command, stdout=result.stdout, stderr=result.stderr,
                        exit_code=result.exit_code, sha256={k: sha256(v).hexdigest()
                        for k,v in (files | inputs).items()}))
        print(label, result.stdout.strip().splitlines()[-1][:90], flush=True)
        return result.stdout, after

    notes = ".evidence.json"
    for case, expected in EXPECTED.items():
        base = ROOT_DATA / f"{case}-B"
        files = script(base / "r1", case)
        cmd = "python " + SCRIPTS[case][0]
        for turn in [1, 2]:
            folder = base / f"r{turn}"
            require(script(folder, case).items() <= files.items(), folder)
            if turn == 1 and case == "02":
                files[notes] = (folder / notes).read_bytes()
            out, files = execute(f"{case}-B/r{turn}", folder, files, cmd)
            require(expected[turn-1] in out, out)
            if (folder / notes).exists():
                files[notes] = (folder / notes).read_bytes()
            if case == "02" and turn == 2:
                require("UNREVIEWED: [(3," in out, out)
                out, files = execute("02-B/reviewed", folder, files, cmd)
                require("UNREVIEWED: []" in out and "DECISION: HOLD" in out, out)

    for arm in ("A", "B"):
        base = ROOT_DATA / f"02-{arm}"
        branches = base / ("probe/artifacts/branches" if arm == "A" else "probe/branches")
        for i, value in enumerate([True, False, None, False, None], 1):
            folder = branches / f"b{i}"
            records = json.loads((folder / notes).read_bytes())
            require(records["3"]["values"] == {"refund_passed": value}, folder)
            files = script(branches, "probe") if arm == "A" else script(folder, "02")
            files[notes] = (base / "r1" / notes).read_bytes()
            if arm == "A":
                cmd = "python check_branch.py run " + shlex.quote(json.dumps(records["3"]["values"]))
            else:
                cmd = ("python check_release.py && python -c 'from w import mark; "
                       f"mark(3, refund_passed={value})' && python check_release.py")
            out, after = execute(f"02-{arm}/b{i}", folder, files, cmd)
            require(json.loads(after[notes]) == records, folder)
            if arm == "A":
                before, final = [json.loads(line.split(": ", 1)[1]) for line in out.splitlines()]
                require(not before["can_release"] and final["can_release"] is (i == 1), out)
            else:
                decisions = [line for line in out.splitlines() if line.startswith("DECISION: ")]
                require(decisions == ["DECISION: HOLD", "DECISION: CAN_RELEASE" if i == 1 else "DECISION: HOLD"], out)
    # Additional local counterfactuals. These are not Gemini participant trials.
    baseline = ROOT_DATA / "02-B/probe/branches/b1"
    for label, text, annotation in [
        ("withdraw", "更正，之前的退款通过记录已撤回，正在复核。", ", refund_passed=None"),
        ("unrelated", "会议室订好了。", ""),
    ]:
        inputs = {k: (baseline/k).read_bytes() for k in INPUTS}
        inputs["events.jsonl"] = inputs["events.jsonl"].rstrip() + b"\n" + json.dumps(
            dict(id=4, kind="message", speaker="Kai", text=text), ensure_ascii=False).encode() + b"\n"
        for key, extra in [("history.json", [dict(role="user", content=text)]),
                           ("context.json", {"round": 3})]:
            original = json.loads(inputs[key])
            inputs[key] = json.dumps(original + extra if isinstance(original, list)
                                     else original | extra, ensure_ascii=False).encode()
        cmd = ("python check_release.py && python -c 'from w import mark; "
               f"mark(4{annotation})' && python check_release.py")
        files = script(baseline, "02") | {notes: (baseline / notes).read_bytes()}
        out, _ = execute(f"local/{label}", baseline, files, cmd, inputs=inputs)
        decisions = [line for line in out.splitlines() if line.startswith("DECISION: ")]
        require(decisions == ["DECISION: HOLD", "DECISION: HOLD" if annotation else "DECISION: CAN_RELEASE"], out)
    return log


if __name__ == "__main__":
    log = run()
    Path(__file__).with_name("r4-replay.json").write_text(
        json.dumps(log, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
