"""Re-run every seat step in an offline guest. No provider route or inference client."""
from offline import *
from workspace import Guest
from concurrent.futures import ThreadPoolExecutor

def replay_group(rows):
    n=Counter()
    with Guest('B') as box:
        for g in rows:
            a=g.get('arm','B')
            assert box.run(f'print(json.dumps(seat.start({a!r})))')==a
            box.source=''
            bits=[]
            for t in g['turns']:
                c=public(g['evaluated_seat'],bits)
                assert sha(dump(c))==t['c_hash']
                x=box.step(c)
                if 'arm' in g:
                    assert x==t['packet'],(g['case'],x['turn'],'packet')
                    if x['receipt']:
                        assert box.apply(t['patch'])==t['change']
                        n['reviews']+=1
                    n['turns']+=1
                    n['shadow_predictions']+=2*len(x['shadow'])
                else:
                    assert x['candidate']==t['event']['my_choice']
                    assert x['p1']==t['probability'] and x['forecast']==t['forecast']
                    if x['receipt']:box.apply('')
                    n['baseline_turns']+=1
                e=t['event']
                bits.append((e['my_choice'],e['opponent_choice']))
            n['paths']+=1
    return n
def main():
    rows=lines(DATA/'games.jsonl')+lines(DATA/'baseline.jsonl')
    with ThreadPoolExecutor(max_workers=4)as pool:
        n=sum(pool.map(replay_group,[rows[i::4]for i in range(4)]),Counter())
    save(DATA/'guest_replay.json',n)
    print(dump(n))
if __name__=='__main__':main()
