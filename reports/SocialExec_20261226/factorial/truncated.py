"""One longer completion only for a draft that hit the output ceiling."""
from concurrent.futures import ThreadPoolExecutor

from .draft import DRAFTS, session, messages, source, ledger


def trial(db,name):
    row=db.execute("SELECT finish FROM req WHERE scenario=? AND state='ok' AND trial=0",
                   ("draft/"+name,)).fetchone()
    if not row: raise RuntimeError("missing initial draft")
    return 2 if row[0]=="length" else 0


def resolved(db,name):
    return source(ledger.offline(db)("draft/"+name,1,trial(db,name),messages()))


if __name__=="__main__":
    with session() as m:
        todo=[n for n in DRAFTS if trial(m.db,n)==2]
        def retry(k):
            answer=m.ask("draft/"+k,1,2,messages())
            try:
                print("draft",k,len(source(answer).encode()),"bytes")
            except (ValueError,KeyError,RuntimeError,SyntaxError,TypeError) as exc:
                print("invalid",k,type(exc).__name__,str(exc)[:60])
        with ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(retry,todo))
