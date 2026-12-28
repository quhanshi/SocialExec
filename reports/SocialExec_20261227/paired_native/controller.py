"""One private policy per game. The model commits every move, including agreement with its policy."""
import json
from copy import deepcopy
from socialrsi.workspace.policy_file import PolicyFile,decode,FileError
from socialrsi.experiments.socialexec_loop import gateway
from .native import Policy,prompt,decision,require,sha,dump,checked,verify
from .prepare import docs,SCHEMA

SYSTEM = """You control one seat in a native game. Maximize the final payoff. Use the public rules and your visible information. Your private policy is fallible. You choose every move. Consult the current advice, observed prediction errors and progress of your own plans. You can agree or choose a different legal move. No elapsed plan or hypothesis is binding. You may revise your program for this game only.
Return one JSON object. Final decision: {"move": <legal action object>, "basis": "brief reason"}. Always copy the actual action, even to follow the program. Include "prediction":{"probability":0.0,"basis":"your evidence"} with your own estimate for the specified binary event given this move when applicable. Use only revealed feedback as evidence. Optional "note" is a short private replacement memory. If you form a future commitment, add "plan":{"goal":"...", "target":"...", "basis":"...", "trigger":"...", "cancel":"...", "acceptable":[<action objects>],"deadline":1}. Deadline is the number of own future turns, 1 means next. Use "cancel_plans":[registration turn numbers] to retire prior plans. Set "use_policy":false or true to stop or resume future automatic computation, never automatic moves.
Before a move you may instead use one file tool per reply. {"tool":"Read","file":"rules.py","start_line":1,"end_line":60} reads a range. Other readable files: tests.py, rules.md, schema.json, example.json. Only rules.py is editable. {"tool":"Edit","edits":[{"old_string":"unique exact match","new_string":"replacement"}]}, {"tool":"Write","content":"complete source"}, {"tool":"Revert"} each test the result in isolation, run it on this view, compare on previously visible views and install only if valid. {"tool":"Run"} checks the current program. Prior outcomes are evidence about actual moves only. Do not revise based on imagined outcomes. Never mix tools and moves. Use a tool only if useful and available. No tools on the last reply."""


def clip(s,n):
    return s if len(s)<=n else s[:n]+'…'


class Controller:
    def __init__(self,name,key,files,ask):
        self.name,self.key,self.ask=name,key,ask
        self.files=files
        self.file=PolicyFile(files['rules.py'])
        self.docs=docs(name)
        self.modified=None
        self.active=True
        self.note=""
        self.retired=set()
        self.views=[]

    def close(self):
        if self.modified:self.modified.close()

    def rule(self):
        return SYSTEM+"\n\n"+self.docs["rules.md"]+"\n"+decision.MOVE[self.name]+ \
               "\nForecast event: "+decision.EVENTS[self.name]+"."

    def run_tool(self,cmd,initial,policy,obs):
        tool=cmd.get("tool")
        filename=cmd.get("file","rules.py")
        if tool=="Read":
            if filename=="rules.py":
                result=self.file.apply(cmd)
            elif filename in self.docs or filename=="tests.py":
                source=self.files.get(filename,self.docs.get(filename))
                result=PolicyFile(source,name=filename).apply(cmd)
            else:
                raise FileError("unknown file")
            if len(result['content'].encode())>7500:
                raise FileError("read a smaller line range")
            return result
        if tool not in {"Write","Edit","Run","Revert"}:
            raise FileError("unknown operation")
        f=deepcopy(self.file)
        if tool=="Run":
            f.apply(cmd,run=lambda s:None)
        else:
            f.apply(cmd)
        files={**self.files,"rules.py":f.source}
        tested=verify.selftest(files,checked(files))
        if tested["status"]!="passed":
            raise FileError("selftest failed; file unchanged. "+str(tested["error"])[:180])
        new=Policy(files)
        try:
            comparison=[]
            for seen,old in self.views[-3:]:
                alt=new.compute(seen,initial)
                require(decision.legal(self.name,seen['state'],alt),"illegal move on prior view")
                comparison.append(dict(turn=seen['state']['round'],prior_suggestion=old,now=alt))
            move=new.compute(obs,initial)
            require(decision.legal(self.name,obs['state'],move),"illegal new suggestion")
        except BaseException:
            new.close()
            raise
        self.close()
        self.file=f
        self.modified=new
        self.active=True
        return dict(tool=tool,version=f.version,selftest="passed",suggestion=move,comparison=comparison)

    def inspect(self,turns,view):
        rows=[]
        for t in turns:
            fields={k:t.get(k) for k in ("turn","move","actual","prediction","plan")}
            if t["turn"] in self.retired:fields["plan"]=None
            rows.append(fields)
        check=decision.checks(rows,view)
        for item in check['plan_progress']:
            p=rows[item['registered']-1]['plan']
            for k in ("target","cancel","basis"):
                if k in p:item[k]=p[k]
        return check

    def messages(self,obs,turns,advice,issue,receipts,left):
        view=obs["state"]
        payload=dict(view=view,note=self.note,advice=advice,policy_enabled=self.active,
            policy_version=self.file.version,checks=self.inspect(turns,view),
            recent=[{k:t.get(k) for k in ("turn","move","prediction","actual","basis")} for t in turns[-3:]],
            operations=receipts,reply_issue=issue,remaining_replies=left,
            available_tools=min(3-len(receipts),left-1))
        if self.name!="rhs":payload['public_history']=obs['history']
        prompt.public_only(payload)
        for level in range(5):
            msg=[dict(role="system",content=self.rule()),dict(role="user",content=dump(payload))]
            try:
                gateway.wire(msg,3)
                return msg
            except RuntimeError:
                if level==0:payload['recent']=[]
                if level==1:payload['operations']=receipts[-1:]
                if level==2:
                    s=payload['checks']
                    s['prediction_errors']['differences']=s['prediction_errors']['differences'][-8:]
                    s['plan_progress']=s['plan_progress'][-3:]
                if level==3:
                    payload['operations']=[{"result":"too large, Read fewer lines"}]
                    payload['checks']['plan_progress']=payload['checks']['plan_progress'][-1:]
        raise RuntimeError('input exceeds bound')

    def decide(self,obs,initial,policy,turns):
        turn=len(turns)+1
        advice=None
        if self.active:
            advice=(self.modified or policy).compute(obs,initial)
            require(decision.legal(self.name,obs["state"],advice),"invalid initial policy recommendation")
        original=advice
        start=self.file.version
        issue=None
        receipts=[]
        attempts=[]
        for i in range(5):
            msg=self.messages(obs,turns,advice,issue,receipts,5-i)
            raw=self.ask(self.key,turn,i,msg)
            summary=dict(prompt=sha(dump(msg)),response=sha(raw))
            attempts.append(summary)
            issue=None
            try:
                obj=decode(raw)
                if 'tool' in obj:
                    if 'move' in obj or len(receipts)>=3 or i==4:
                        raise FileError("return a final move without tools")
                    try:
                        result=self.run_tool(obj,initial,policy,obs)
                        if "suggestion" in result:advice=result["suggestion"]
                    except (FileError,ValueError,SyntaxError,RuntimeError,KeyError,TypeError,RecursionError) as e:
                        result={"unchanged":True,"error":clip(str(e),300)}
                    receipts.append(result)
                    summary.update(tool=clip(str(obj.get("tool")),30),result=sha(dump(result)),changed=bool(result.get("version") and obj.get("tool") not in ("Read","Run") and not result.get("unchanged")))
                    continue
                move=obj.get("move")
                if not decision.legal(self.name,obs["state"],move):
                    raise FileError("invalid move. "+decision.MOVE[self.name])
            except (ValueError,TypeError,RecursionError) as e:
                issue=clip(str(e),200)+". Return one JSON object with field move."
                summary["invalid"]=issue
                continue
            pred=obj.get("prediction")
            if isinstance(pred,dict) and decision.probability(pred.get('probability')):
                pred={"probability":pred["probability"],"basis":clip(str(pred.get("basis","")),240)}
            else:pred=None
            pending=obj.get("plan")
            if not (isinstance(pending,dict) and type(pending.get('deadline')) is int and 1<=pending['deadline']<=100
                    and all(k in pending for k in ("goal","basis","trigger","acceptable"))
                    and isinstance(pending['acceptable'],list) and len(dump(pending).encode())<=1600):
                pending=None
            if isinstance(obj.get("cancel_plans"),list):
                self.retired.update(t for t in obj['cancel_plans'] if type(t) is int and 1<=t<turn)
            if isinstance(obj.get("note"),str):self.note=clip(obj['note'],650)
            if type(obj.get("use_policy")) is bool:self.active=obj["use_policy"]
            self.views.append((obs,advice))
            return move,dict(suggestion=advice,initial_suggestion=original,version=self.file.version,
                  version_before=start,prediction=pred,plan=pending,retired=sorted(self.retired),note=self.note,
                  basis=clip(str(obj.get("basis","")),280),attempts=attempts,enabled_next=self.active)
        raise RuntimeError(f"{self.key} turn {turn} exhausted five replies")
