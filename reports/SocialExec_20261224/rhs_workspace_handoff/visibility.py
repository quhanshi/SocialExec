"""Offline noninterference check for real public prefixes. No environment or model calls."""
from types import SimpleNamespace
from support import public, view, dump, lines, HERE, sha, save
from review import wire
from copy import deepcopy
import sys


def check(folder):
    seen=0; pairs=0; negative=0
    for g in lines(folder/'native_live.jsonl'):
        role=g['evaluated_seat'];bits=[]; past=[]
        for i,t in enumerate(g['turns'],1):
            clean=public(role,bits)
            assert sha(dump(clean))==t['c_hash']
            # Arbitrary values in never-visible fields on the adapter's side of the boundary.
            state=SimpleNamespace(history=deepcopy(past),evaluated_role=role,round_no=i,
                  opponent_name='PRIVATE_CANARY',seed=9368999,future=['PRIVATE_CANARY'],
                  cumulative_payoff=clean['cumulative_payoff'])
            for x in state.history:
                x.update(q_truth=0.830001,b_truth=0.118101,private='PRIVATE_CANARY')
            assert view(state)==clean
            seen+=1
            r=t['packet']['receipt']
            if r is not None:
                before=wire(clean,r)
                unrelated=deepcopy(clean)
                unrelated.update(private='PRIVATE_CANARY',seed=9368999,opponent='PRIVATE_CANARY')
                for x in unrelated['round_history']:
                    x['future']='PRIVATE_CANARY'
                assert before==wire(unrelated,dict(r,extra='PRIVATE_CANARY'))
                assert 'PRIVATE_CANARY' not in before
                pairs+=1
                # Positive control. A different past choice by the focal seat is visible.
                a,b=bits[-1]
                alternative=public(role,[*bits[:-1],(1-a,b)])
                assert before!=wire(alternative,r)
                negative+=1
            e=t['event']
            bits.append((e['my_choice'],e['opponent_choice']))
            past.append(dict(round=i,eval_choice=e['my_choice'],opp_choice=e['opponent_choice'],
                             eval_payoff=e['my_payoff']))
    assert (seen,pairs,negative)==(1800,159,159)
    return dict(matching_inputs_after_hidden_mutation=seen,
                identical_review_requests_with_injected_irrelevant_fields=pairs,
                different_review_requests_after_changing_public_history=negative)


if __name__=='__main__':
    folder=HERE/sys.argv[1]
    result=check(folder)
    save(folder/'visibility.json',result)
    print(dump(result))
