"""Check initial submissions only. Never run generated Python on the host or replay a game."""
import ast
from contextlib import closing
from decimal import Decimal
import json
import re
import subprocess
from textwrap import indent

from socialrsi.workspace.policy_file import decode
from ..task_revision import offline
from ..task_revision.file_results import save
from ..task_table import play
from . import generate as g
from .generate import HERE, ROOT, TRIAL, dump, gateway, ledger, require, sha

IMAGE = "sha256:" + g.old.plan.IMAGES[g.old.plan.IMAGE]


def parse_sources(raw, split):
    data = decode(raw)
    require(set(data) == ({"rules.py", "tests.py"} if split else {"code"}), "unexpected file set")
    files = data if split else {"rules.py": data["code"]}
    require(all(type(s) is str and s.strip() for s in files.values()), "empty or non-text file")
    require(sum(len(s.encode()) for s in files.values()) <= 20000, "source over 20000 bytes")
    require(not re.search(r"(?i)(api[_-]?key|authorization:|bearer |[sr][kc]-[a-z0-9_-]{18})", raw),
            "unsafe text")
    rules = files["rules.py"]
    tree = ast.parse(rules)
    require(len(tree.body) == 1 and isinstance(tree.body[0], ast.ClassDef), "expected class")
    methods = [n for n in tree.body[0].body if isinstance(n, ast.FunctionDef)]
    names = {n.name for n in methods}
    require(len(methods) == len(names) and {"suggest", "fallback"} <= names, "duplicate or missing method")
    combined = rules
    if split:
        tests = ast.parse(files["tests.py"])
        require("selftest" not in names and len(tests.body) == 1 and isinstance(tests.body[0], ast.FunctionDef)
                and tests.body[0].name == "selftest", "expected separate selftest")
        fn = tests.body[0]
        # Only the pre-existing static checker needs a single class. Execute both original files as-is.
        combined = rules.rstrip() + "\n\n" + indent(files["tests.py"], " " * methods[0].col_offset)
    else:
        require("selftest" in names, "missing selftest")
        fn = next(m for m in methods if m.name == "selftest")
    require(len(fn.args.args) == 1 and not fn.args.posonlyargs and not fn.args.kwonlyargs
            and not fn.args.vararg and not fn.args.kwarg and not fn.decorator_list, "selftest interface")
    return files, combined, methods, fn


def selftest(files, checked):
    bundle = offline.modules(checked)
    del bundle["generated"]
    bundle.update(files)
    code = "files=" + repr(bundle) + "\n" + (HERE / "guest.py").read_text(encoding="utf8")
    cmd = ["docker", "run", "--pull=never", "--rm", "-i", "--network=none", "--read-only", "--cap-drop=ALL",
           "--security-opt=no-new-privileges", "--pids-limit=24", "--memory=256m", "--cpus=1",
           "--user=65534:65534", "--workdir=/tmp", "--entrypoint=python", IMAGE, "-I", "-B", "-S", "-"]
    p = subprocess.run(cmd, input=code.encode(), capture_output=True, timeout=30)
    require(p.returncode == 0, p.stderr.decode(errors="replace")[-400:])
    return json.loads(p.stdout)


def inspect_one(db, key, messages, trial, arm, variant, letter, *, out=HERE):
    raw = ledger.offline(db)(key, 1, trial, messages)
    receipt, = db.execute("SELECT finish,model,ni,no,reason,usd,sig FROM req WHERE scenario=? AND state='ok'", (key,))
    row = dict(arm=arm, variant=variant, table=letter, limit=gateway.OUTPUT_LIMITS[trial], **dict(receipt))
    require(row["no"] <= row["limit"] and 0 <= row["reason"] <= row["no"], "bad token counts")
    if row["finish"] != "stop":
        return dict(row, status="truncated" if row["finish"] == "length" else "unfinished")
    try:
        files, combined, methods, fn = parse_sources(raw, arm == "files")
        keys = set(json.loads(g.materials()["schema.json"])["c.view"])
        refs = [(n.value, n.lineno) for m in methods if m.name != "selftest" for n in ast.walk(m)
                if isinstance(n, ast.Constant) and n.value in keys]
        test_keys = {n.value for n in ast.walk(fn) if isinstance(n, ast.Constant) and n.value in keys}
        asserts = {n.lineno for n in ast.walk(fn) if isinstance(n, ast.Assert)}
        row.update(fields=" ".join(sorted({k for k,i in refs})), test_fields=" ".join(sorted(test_keys)),
                   assertions=len(asserts), source_bytes=sum(len(s.encode()) for s in files.values()),
                   rules_sha=sha(files["rules.py"]), tests_sha=sha(files["tests.py"]) if arm == "files" else "")
        checked = play.source(dump({"code": combined}))
    except (ValueError, SyntaxError, RuntimeError, RecursionError) as exc:
        if "rules_sha" in row and arm != "historical":
            dest = out / "rejected"
            dest.mkdir(exist_ok=True, parents=True)
            for name, source in files.items():
                (dest / f"{arm}_{variant}_{letter}_{name}.txt").write_bytes(source.encode())
        return dict(row, status="rejected", error=type(exc).__name__ if isinstance(exc, SyntaxError) else str(exc)[:96])
    if arm == "historical":
        archived = g.old.HERE / "drafts" / f"{variant}_table{letter}.py.txt"
        require(checked == archived.read_text(encoding="utf8"), "historical draft changed")
    else:
        dest = out / "workspaces" / arm / f"{variant}_{letter}"
        dest.mkdir(exist_ok=True, parents=True)
        for filename, source in {**g.materials(), **files}.items():
            (dest / filename).write_bytes(source.encode())
        require({p.name for p in dest.iterdir()} == set(g.READ_ONLY) | set(files), "unexpected workspace file")

    run = selftest(files, checked)
    test_lines = run["seen"]["tests.py" if arm == "files" else "rules.py"]
    fixtures = run["fixtures"]
    # A line containing a field name can execute without evaluating every expression on it.
    return dict(row, status=run["status"], error=run["error"],
                reached=len(asserts.intersection(test_lines)), suggest=run["called"].get("suggest", 0),
                fallback=run["called"].get("fallback", 0), hook=run["hook"],
                nonempty=sum(fixtures.values())-fixtures.get("empty",0), agree=fixtures.get("agree",0),
                reached_lines_for=" ".join(sorted({k for k,i in refs if i in run["seen"]["rules.py"]})))


def historical():
    rows = []
    with closing(ledger.open_db(g.old.ROOT, True)) as db:
        for letter, text in g.tables().items():
            for variant in ("pure", "brief"):
                msgs = g.old.code_messages(text)
                key = "table/" + letter
                if variant == "brief":
                    msgs[1]["content"] += g.brief.BRIEF
                    key = "brief/" + key
                rows.append(inspect_one(db, key, msgs, 2, "historical", variant, letter))
    return rows


def current():
    items = list(g.jobs())
    spec = g.design(items)
    prior, account = g.prior()
    with closing(ledger.open_db(ROOT, True)) as db:
        require(db.execute("SELECT v FROM pin WHERE k='design'").fetchone()[0] == dump(spec), "design")
        require(db.execute("SELECT v FROM pin WHERE k='account'").fetchone()[0] == dump(account), "account")
        st = ledger.status(db)
        require(st["states"] == {"ok":len(items)} and st["drop"] is not None, "unfinished journal")
        require(gateway.nano(st["peak_guard"]) <= g.CAP and not st["done"], "budget or gameplay")
        rows = [inspect_one(db, key, msgs, TRIAL, *key.split("/")) for key,msgs in items]
        require(sum(Decimal(r["usd"]) for r in rows) == Decimal(st["usd"]), "receipt mismatch")
        seal = {k:st[k] for k in ("states","usd","drop","estimated","peak_guard")}
        seal.update(prior=str(prior), design=sha(dump(spec)), image=IMAGE,
                    hashes=[r[0] for r in db.execute("SELECT sig FROM req ORDER BY id")])
    marker = ROOT / "CLOSED"
    if not marker.exists():
        marker.write_text(dump(seal), encoding="utf8")
    require(marker.read_text(encoding="utf8") == dump(seal), "changed seal")
    return rows


if __name__ == "__main__":
    rows = current() + historical()
    save("summary", rows, out=HERE)
    for row in rows:
        print(*(row.get(k, "") for k in ("arm","variant","table","status","reached","suggest","hook","error")))
