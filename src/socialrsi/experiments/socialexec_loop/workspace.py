"""A literal-only transport. All programs and proposed edits execute inside a fresh sandbox per game."""
import json
import threading
from pathlib import Path

from socialrsi.workspace import hanabi_faces
from .archive import uses_faces

from socialrsi.agents.social_tom.local_baselines import python_session
from .plan import IMAGE, HERE, sha, dump, require


def checkout(task):
    files = dict(task.initial_workspace.checkout(task.benchmark))
    for path in sorted((HERE / "guest").glob("loop_*.py")):
        files[path.name] = path.read_bytes().replace(b"\r\n", b"\n")
    if uses_faces(task.benchmark):
        # Keep the initial policy byte-identical. Only model edits speak the face-value API.
        require(not {"native_edit.py", "hanabi_faces.py"}.intersection(files), "guest module collision")
        files["native_edit.py"] = files["loop_edit.py"]
        files["loop_edit.py"] = (HERE/"guest"/"face_edit.py").read_bytes().replace(b"\r\n", b"\n")
        files["hanabi_faces.py"] = Path(hanabi_faces.__file__).read_bytes().replace(b"\r\n", b"\n")
    return files


def version(code):
    return None if code is None else sha(code) if code else "base"


class Workspace:
    def __init__(self, task, direct):
        self.active, self.previous = "", None
        self.name, self.direct = task.benchmark, direct
        self.session = python_session(IMAGE, threading.BoundedSemaphore(1), files=checkout(task))

    def __enter__(self):
        try:
            init = f"import json, loop_seat\nseat=loop_seat.Seat({self.name!r},{self.direct!r})\nprint('true')"
            require(self.run(init) is True, "workspace startup")
            return self
        except BaseException:
            self.session.close()
            raise

    def __exit__(self, *args):
        self.session.close()

    def run(self, code):
        out = self.session.run_code(code, timeout_s=9)
        if not out.get("ok") or out.get("truncated"):
            raise RuntimeError("workspace error " + str(out.get("stderr", ""))[-400:])
        return json.loads(out["stdout"])

    def send(self, op, data):
        if op not in ("begin", "answer", "settle"):
            raise ValueError(op)
        faces = uses_faces(self.name)
        if faces and op == "answer" and isinstance(data, dict) and "move" in data:
            try:
                data = {**data, "move": hanabi_faces.native_move(data["move"])}
            except ValueError as exc:
                return {"rejected": str(exc)}
        body = repr(dump(data))
        result = self.run(f"print(json.dumps(seat.{op}(json.loads({body})),allow_nan=False,separators=(',',':')))")
        if faces and "tested" in result:
            # The native checker and its authorization ticket stay in HLE units.
            report = result["tested"] = hanabi_faces.to_faces(result["tested"])
            for item in report.get("examples", {}).values():
                item["issue"] = item["issue"].replace("rank == progress required", "rank == progress + 1 required")
        return result

    def verify(self, result, reply=None):
        if result.get("changed"):
            new = {"reset": "", "back": self.previous, "install": reply.get("code")}[result["edit"]]
            require(new is not None and new != self.active, "inconsistent slot change")
            self.active, self.previous = new, self.active
        require(version(self.active) == result["version"] and version(self.previous) == result["backup"],
                "guest slot receipt diverged")
        require((result["previous"] is None) == (self.previous is None), "missing shadow")
        if not result["request"] and result["program"]:
            require(result["active"]["move"] == result["move"], "automatic move was overridden")
