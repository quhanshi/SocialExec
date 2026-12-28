"""Recover only visible observations for already-completed native Hanabi paths."""
from pathlib import Path
import sys,json
from concurrent.futures import ThreadPoolExecutor
from socialrsi.experiments.socialexec_loop.plan import jobs, check_images, dump, sha, require
from socialrsi.experiments.socialexec_loop.prompt import observation
from socialrsi.experiments.socialexec_loop.ledger import open_db
from socialrsi.experiments.socialexec_study import games

check_images()
archive=Path(sys.argv[1])
data=Path(sys.argv[2])
data.mkdir(exist_ok=True,parents=True)
db=open_db(archive,True)
payload=dict(db.execute("SELECT scenario,payload FROM done WHERE game='hanabi'"))
proof=json.loads((archive/'replay.json').read_bytes())
db.close()
work=[j for j in jobs() if j.data.benchmark=="hanabi"]
require({j.scenario for j in work}==set(payload) and len(work)==12,'expected panel')
def run(j):
    c=j.scenario
    task=j.data
    require(sha(payload[c])==proof["rows"][c],"original data changed")
    existing=json.loads(payload[c])
    out=[]
    with games.opening(task) as (game,state):
        for i,row in enumerate(existing["turns"],1):
            obs=observation(game,state,task.evaluated_seat,i)
            require(sha(dump(obs))==row["observation_sha256"],"public observation mismatch")
            games.advance(game,state,task.evaluated_seat,row["move"])
            feedback=game.workspace_moves(state,task.evaluated_seat)[len(obs["history"]):]
            require(feedback==row["public_feedback"],"feedback mismatch")
            out.append(dict(state=obs['state'],command=row['move'],before=row['base']['move'],
                       automatic=row['program'],source=row["reasons"],feedback=feedback,
                       old_p=row["active"]["p"],old_y=row["settled"]["y"],
                       old_scoreable=row['settled']['active'],old_miss=row['settled']['miss']))
        require(game.is_terminal(state) and game.score(state)['primary_score']==existing["score"],'end')
    path=data/(c+".json")
    path.write_text(dump(out),encoding="utf-8")
    return c,len(out)
with ThreadPoolExecutor(6) as pool:
    print(list(pool.map(run,work)))
