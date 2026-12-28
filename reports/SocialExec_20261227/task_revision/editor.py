"""One virtual rules.py per draft. Only the isolated guest may run model code."""
import re
import zlib

from socialrsi.workspace.policy_file import FileError, PolicyFile, decode
from ..task_table import generate, play
from . import evidence
from .revise import TRIAL, dump, gateway, sha

STEPS = 3
GUIDE = """你只能操作本席的 rules.py。每次只返回一个 JSON 对象，不附解释或 Markdown。
局部修改优先用 {"tool":"Edit","file":"rules.py","edits":[{"old_string":"原文","new_string":"替换文本"}]}。
原文必须含准确的空格和换行，且在当时的文件中只出现一次。允许按顺序改多处，整批失败则文件保持原样。无需修改时提交 {"edits":[]}。
新建文件或大改可用 {"tool":"Write","content":"完整的 class Rules(Program) 源码"}。仅使用已有可见信息，不导入、不访问外部数据、不使用随机数。含自测总计最多 20000 UTF-8 字节。
{"tool":"Read","start_line":1,"end_line":20} 按行读取，行号从 1 开始，两端包含。{"tool":"Run"} 只运行现有自测。{"tool":"Revert"} 撤销最近一次成功修改。
可选 version 为当前版本号。改动自动运行自测，通过后即提交候选稿。如需继续查看或修改，附加 "more":true。读文件、单独运行自测、出错都会消耗一次回复机会，最后一次请直接提交。"""
REVISE = """对照任务目标检查当前程序，重点修订尚未实现、过度简化或与目标不一致的计算，保留合理实现。
Program 基类、choose_fallback、math、Counter、deepcopy 已提供。原 selftest 已单独锁定，由框架接回。不要编写、替换或输出测试。"""


def selftest(source):
    from .offline import guest
    # No trajectories, environment or tools from the host are supplied.
    try:
        status = guest(zlib.compress(b"[]"), source)["selftest"]
    except RuntimeError as exc:
        # A bad default argument or invalid break can fail while loading the class.
        # Never pass Docker diagnostics or a host traceback to the model.
        if 'File "generated.py"' in str(exc):
            raise FileError("cannot load Rules, check method bodies and default arguments") from None
        raise
    if status != "ok":
        raise FileError("selftest failed: " + str(status)[:160])
    return "ok"


class RulesEditor:
    """For revision the test is outside the editable text, including on Write."""

    def __init__(self, before, goal, *, check=selftest):
        self.before, self.goal, self.check = before, goal, check
        body = ""
        if before:
            test = evidence.test(before)
            lines = before.splitlines(keepends=True)
            del lines[test.lineno - 1:test.end_lineno]
            body = "".join(lines).rstrip() + "\n"
        self.original = body
        self.file = PolicyFile(body, validate=self._validate)
        self.feedback = None

    @classmethod
    def create(cls, table=None, *, check=selftest):
        """Reuse the initial interface/rules and optional task table without the old output format."""
        return cls("", generate.code_messages(table)[1]["content"], check=check)

    def full(self, body):
        if body == self.original:
            return self.before
        if re.search(r"(?i)(api[_-]?key|authorization:|bearer |[sr][kc]-[a-z0-9_-]{18})", body):
            raise FileError("blocked text")
        try:
            if not self.before:
                return play.source(dump({"code": body}))
            source, supplied = evidence.attach(self.before, dump({"code": body}))
        except (RuntimeError, SyntaxError, IndexError, RecursionError, TypeError, ValueError) as exc:
            reason = str(exc) if isinstance(exc, RuntimeError) else "invalid Rules class"
            raise FileError(reason[:150]) from exc
        if supplied:
            raise FileError("selftest is read-only. Omit it from rules.py")
        return source

    def _validate(self, body):
        if self.check(self.full(body)) != "ok":
            raise FileError("selftest did not pass")
        return "ok"

    def messages(self, left):
        system = REVISE if self.before else "请用 Write 创建 rules.py，包含要求的 selftest。"
        note = self.feedback or {}
        # A Read response replaces the full view for that step, so source is never sent twice.
        view = note.get("content", self.file.source)
        receipt = {k: v for k, v in note.items() if k != "content"}
        header = dict(file=self.file.name, version=self.file.version, replies_left=left, last=receipt)
        def render(text):
            return generate.messages(system + "\n" + GUIDE, self.goal + "\n\n" + dump(header) + "\n" + text)

        messages = render(view)
        try:
            gateway.wire(messages, TRIAL)
        except RuntimeError:
            # Keep the task and file version intact even for heavily escaped long sources.
            header["view"] = "File too long for this reply. Use Read with a smaller line range."
            messages = render("")
            gateway.wire(messages, TRIAL)
        return messages

    def step(self, raw, finish="stop"):
        if finish != "stop":
            raise FileError("incomplete response, retry with a shorter Edit")
        command = decode(raw)
        more = command.pop("more", False)
        if type(more) is not bool:
            raise FileError("more must be boolean")
        self.feedback = self.file.apply(command, run=self._validate)
        if self.feedback.get("changed") and self.file.source:
            self.feedback["selftest"] = "ok"
        return not more and self.feedback["tool"] not in ("Read", "Run") and bool(self.file.source)

    def revise(self, ask, *, steps=STEPS):
        """ask(step, messages) returns (raw_text, finish_reason). Never promote partial work."""
        log = []
        for i in range(1, steps + 1):
            raw, finish = ask(i, self.messages(steps - i + 1))
            try:
                done = self.step(raw, finish)
            except FileError as exc:
                done = False
                self.feedback = dict(error=str(exc), version=self.file.version)
            log.append({k: v for k, v in self.feedback.items() if k != "content"})
            if done:
                source = self.full(self.file.source)
                status = "unchanged" if source == self.before else "candidate"
                return dict(status=status, source=source, sha=sha(source), log=log)
        self.file = PolicyFile(self.original, validate=self._validate)
        self.feedback = None
        return dict(status="incomplete", source=self.before, sha=sha(self.before), log=log)
