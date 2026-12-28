"""A second, compact round after two long drafts truncated and A failed its own test."""
from concurrent.futures import ThreadPoolExecutor

from socialrsi.experiments.socialexec_loop import ledger
from .draft import session, DRAFTS, messages, source

BRIEF="""Keep the solution SIMPLE. Aim for 40-60 lines total and no more than 4000 bytes of source.
Implement only objects, matches, suggest, selftest. No simulation or search. Use simple calculations
for a strong cooperative policy. Use rows with hits; return a legal action even when options are poor.
For selftest include one positive and one negative public matching example. No mock games necessary.
Keep analysis brief, leave ample space for valid JSON code. Do not output any explanation."""


def prompt():
    msgs=messages()
    msgs[0]["content"]+=" "+BRIEF
    msgs[1]["content"]+="\n"+BRIEF
    return msgs


def compact(db,k):
    return source(ledger.offline(db)("compact/"+k,1,2,prompt()))


if __name__=="__main__":
    with session() as m:
        def one(k):
            raw=m.ask("compact/"+k,1,2,prompt())
            try:
                print("valid source",k,len(source(raw).encode()))
            except (ValueError,KeyError,RuntimeError,SyntaxError,TypeError) as e:
                print(k,"invalid",type(e).__name__,str(e)[:60])
        with ThreadPoolExecutor(max_workers=3) as pool:
            list(pool.map(one,DRAFTS))
