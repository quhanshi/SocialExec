"""Make a fully offline HTML walk-through from audited tables."""
from support import HERE, lines, sha, dump, write
import csv, json, sys
from itertools import accumulate
from pathlib import Path


def read(folder,name):
    with (folder/(name+'.csv')).open(encoding='utf-8-sig',newline='') as f:
        return list(csv.DictReader(f))


def build(folder):
    raw=lines(folder/'native_baseline.jsonl')
    scores=lambda g:[0,*accumulate(t['event']['my_payoff'] for t in g['turns'])]
    base={g['case']:dict(score=g['score'],path=scores(g),
          opponent=g['other_roles'],seat=g['evaluated_seat'],item=g['item_id'][-3:])for g in raw}
    effects={(r['mode'],r['case'],int(r['turn'])):r for r in read(folder,'contributions')}
    games=[]
    for g in lines(folder/'native_live.jsonl'):
        case=g['case']; m=g['mode']; path=scores(g)
        reviews=[]
        for i,t in enumerate(g['turns'],1):
            r=t['packet']; a=t['event']; receipt=r['receipt']
            if receipt is None:continue
            effect=effects.get((m,case,i))
            before=r['candidate']['action']
            assert (before!=a['my_choice'])==(effect is not None)
            reviews.append(dict(i=i,prior=receipt['forecast'],observed=receipt['revealed'],
                         misses=receipt['consecutive_misses'],proposed=before,choice=a['my_choice'],
                         other=a['opponent_choice'],payoff=a['my_payoff'],
                         instant=int(effect['instant'])if effect else 0,
                         later=int(effect['later'])if effect else 0))
        assert sum(r['instant']+r['later'] for r in reviews)==path[-1]-base[case]['score']
        games.append(dict(id=case,m=m,path=path,reviews=reviews))
    data=dict(base=base,games=games,summary=read(folder,'native_summary'),coin=read(folder,'coin_summary'),
              stress=read(folder,'stress_summary'),cost=json.loads((folder/'cost.json').read_bytes()),
              rates=read(folder.parent/'rate_control','summary'))
    page=(HERE/'viewer.html').read_text(encoding='utf8')
    assert page.count('__DATA__')==1
    return page.replace('__DATA__',dump(data).replace('<',r'\u003c')).encode('utf8')


if __name__=='__main__':
    root=HERE/sys.argv[1]
    write(root.parent/'index.html',build(root))
    print('Rendered locally')
