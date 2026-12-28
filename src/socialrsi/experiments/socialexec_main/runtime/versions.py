"""Checked edits, explicit version comparisons and optional prospective shadow predictions."""
from contextlib import ExitStack
from copy import deepcopy
from statistics import fmean

from socialrsi.workspace.policy_file import PolicyFile, FileError
from ..policy import Policy, PolicyFailure


def paired(rows):
    common = [(x, y, z) for x, y, z in rows if None not in (x, y, z)]
    result = dict(eligible=len(common), total=len(rows))
    if common:
        result.update(current_brier=round(fmean((x-z)**2 for x, _, z in common), 6),
                      other_brier=round(fmean((y-z)**2 for _, y, z in common), 6))
    return result


class Workspace:
    def __init__(self, game, files, docs, *, after_move=True, comparison=None, harness=None):
        self.game = game
        self.harness = harness
        self.after_move = after_move
        self.comparison = comparison
        self.docs = dict(docs)
        self.files = dict(files)
        self.file = PolicyFile(files["rules.py"], limit=24000)
        self.modified = self.other = self.preview = self.pending = None
        self.shadow = False
        self.tracking_preview = False
        self.observations = []

    def close(self):
        for p in (self.modified, self.other, self.preview):
            if p is not None:
                p.close()

    def _install(self, file, candidate):
        if self.other is not None:
            self.other.close()
        self.other = self.modified
        self.modified = candidate
        self.file = file
        self.shadow = False

    def active(self, base):
        return self.modified or base

    def previous(self, base):
        return (self.other or base) if self.file.previous is not None else None

    def observer(self, base):
        return self.preview if self.tracking_preview else self.previous(base)

    def choose_shadow(self, base, choice):
        """Only explicit consent can keep a staged candidate across decisions."""
        if choice is True and self.preview is not None:
            self.tracking_preview = self.shadow = True
        elif choice is False:
            self.shadow = self.tracking_preview = False
        elif choice is True:
            self.shadow = self.previous(base) is not None
        if not self.tracking_preview:
            self.discard_preview()

    def _policy(self, files):
        return Policy(self.game, files, harness=self.harness, after_move=self.after_move)

    def _test(self, file, initial, obs):
        files = {**self.files, "rules.py": file.source}
        with self._policy(files) as other:
            other.selftest()
            for past in self.observations[-3:]:
                other.propose(initial, past)
            proposal = other.propose(initial, obs)
            if self.comparison:
                from ..action_comparison import compare
                compare(other, initial, obs, [proposal["move"]], mode=self.comparison)
        return self._policy(files), proposal

    def _compare(self, initial, current, other, turns, limit):
        if type(limit) is not int or not 1 <= limit <= 50:
            raise FileError("Choose 1..50 previous observations.")
        predictions, differences, failures = [], [], 0
        for obs, step in list(zip(self.observations, turns, strict=True))[-limit:]:
            try:
                a, b = (p.propose(initial, obs) for p in (current, other))
                if a["move"] != b["move"]:
                    differences.append(dict(turn=step["turn"], current=a["move"], other=b["move"]))
                # Predict the same actually taken action, never a hypothetical outcome.
                x, y = (p.forecast(initial, obs, step["move"]) for p in (current, other))
                predictions.append([x, y, step["actual"]])
            except PolicyFailure:
                failures += 1
        return dict(current=current.version, other=other.version, replay=paired(predictions),
                    action_disagreements=len(differences), examples=differences[-5:], failures=failures)

    def tool(self, cmd, base, initial, obs, turns):
        op = cmd.get("tool")
        name = cmd.get("file", "rules.py")
        if op != "Read" and name != "rules.py":
            raise FileError("Only rules.py is editable.")
        if op == "Read":
            if name == "rules.py":
                result = self.file.apply(cmd)
            elif name in self.docs or name == "tests.py":
                result = PolicyFile(self.files.get(name, self.docs.get(name)), name=name).apply(cmd)
            else:
                raise FileError("Unknown file")
            if len(result["content"].encode()) > 12500:
                raise FileError("Read a smaller range of lines.")
            return result
        if op == "CompareActions":
            if not self.comparison:
                raise FileError("Action comparison is not enabled in this mode.")
            from ..action_comparison import compare
            return compare(self.active(base),initial,obs,cmd.get("actions"),mode=self.comparison,
                           scenarios=cmd.get("scenarios"))
        if op == "Compare":
            source = self.pending.source if self.preview else self.file.previous
            if not source:
                raise FileError("No second version. Preview an Edit before Compare.")
            # Replay must not mutate either of the live versions.
            with ExitStack() as stack:
                left, right = [stack.enter_context(self._policy({**self.files, "rules.py": text})) for text in (self.file.source, source)]
                return dict(tool=op, **self._compare(initial,left,right,turns,cmd.get("limit",12)))
        if op == "Install":
            if self.preview is None:
                raise FileError("No pending revision")
            file, candidate = self.pending, self.preview
            if self.tracking_preview:
                # This candidate passed in an earlier state. Recheck before granting control.
                candidate,_ = self._test(file, initial, obs)
                self.preview.close()
            self.preview = self.pending = None
            self.tracking_preview = False
            self._install(file, candidate)
            return dict(tool=op, version=self.file.version, changed=True)
        if op not in ("Edit","Write","Revert","Run"):
            raise FileError("Unknown tool.")
        file = deepcopy(self.file)
        if op == "Run":
            result = file.apply(cmd, run=lambda _: None)
        else:
            result = file.apply({k: v for k,v in cmd.items() if k != "preview"})
        candidate, proposal = self._test(file, initial, obs)
        response = dict(tool=op, version=file.version, selftest="passed", proposal=proposal)
        if not result.get("changed"):
            candidate.close()
            return dict(response, changed=False)
        self.discard_preview()
        if cmd.get("preview") is True:
            self.pending, self.preview = file, candidate
            return dict(response, preview=True, changed=False)
        self._install(file, candidate)
        return dict(response, changed=True)

    def discard_preview(self):
        if self.preview:
            self.preview.close()
        self.preview = self.pending = None
        if self.tracking_preview:
            self.shadow = self.tracking_preview = False
