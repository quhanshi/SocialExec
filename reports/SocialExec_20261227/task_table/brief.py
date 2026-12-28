"""Supplement: new, matched compact drafts for *both* arms, same three tables. No scores in prompts."""
from contextlib import closing
import json
import sys

from .generate import (ARMS, IDS, ROOT, answer, code_messages, dump, gateway, ledger, meter, parse_table,
                       require, sha, table_messages)

CASES = ["V%03d" % i for i in range(13,25)]
BRIEF = """
附加实现约束（两组相同）
尽量控制在 60 至 90 行，目标源码不超过 6000 字节，优先写简单、可运行的实现，留足输出空间。
c 是对象，c.view、每个 row 和 action 都是字典。choose_fallback 是已提供的全局函数。
自测要用一致的模拟输入，让 rows、c.space、c.view['legal_moves'] 表示同一组动作。
无需输出解释、长注释或重复题目。请直接返回包含代码的 JSON。"""


def prompts(db):
    for n in IDS:
        text = ledger.offline(db)("plan/"+n,1,0,table_messages())
        parse_table(text)
        for arm in (ARMS[::-1] if n != "B" else ARMS):
            msgs = code_messages(text if arm == "table" else None)
            msgs[1]["content"] += BRIEF
            yield f"brief/{arm}/{n}", msgs


def manifest(db):
    return dict(cases=CASES, prompts={k:sha(gateway.wire(m,2)) for k,m in prompts(db)},
                purpose="All six fresh compact programs; same unedited tables. New balanced conditions. "
                        "Keep original results separate. Same interface. No retries on invalid output.")


def load(db):
    from .play import source
    require(json.loads(db.execute("select v from pin where k='brief'").fetchone()[0]) == manifest(db),
            "changed brief design")
    result = {}
    for tag, msgs in prompts(db):
        raw = ledger.offline(db)(tag,1,2,msgs)
        key = tag.split("/")[1]+tag[-1]
        try:
            require(raw == answer(db,tag), "not complete")
            result[key] = source(raw)
        except (RuntimeError,ValueError,SyntaxError,TypeError,KeyError) as exc:
            print(key,type(exc).__name__,str(exc)[:90])
            result[key] = None
    return result


def generate():
    require(not (ROOT/"CLOSED").exists(),"closed")
    with ledger.exclusive(ROOT), closing(ledger.open_db(ROOT)) as db:
        ledger.pin(db, "brief", manifest(db))
        active = meter(db)
        try:
            for tag, messages in prompts(db):
                raw = active.ask(tag,1,2,messages)
                print(tag,len(raw),"chars",flush=True)
        finally:
            active.client.close()
            active.refresh()
            ledger.log(**ledger.status(db))


def play():
    from . import play as engine
    with closing(ledger.open_db(ROOT, True)) as db:
        programs = load(db)
    sample = engine.study.cases()
    jobs = {key:sample[key] for key in CASES}
    bundles = {k:engine.files(jobs[CASES[0]].data,s) if s else None for k,s in programs.items()}
    engine.run(jobs,engine.study.opening,ROOT/"brief",bundles)


if __name__ == "__main__":
    option, = sys.argv[1:]
    require(option in ("generate","pure"),"generate or pure")
    (generate if option=="generate" else play)()
