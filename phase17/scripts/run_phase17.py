#!/usr/bin/env python3
"""Preview/build/offline smoke/run the native CI dual-sandbox pilot."""
import argparse
import json
from pathlib import Path
import sys
import subprocess
import tempfile

ROOT=Path(__file__).resolve().parents[2]
sys.path.insert(0,str(ROOT/"src"))

from socialrsi.phase17 import runner
from socialrsi.runtime.ci_dual_workspace import ARM_MODES,DualWorkspace
from socialrsi.runtime.ci_docker import NativeDockerRunner


def smoke():
    runner.load_ci(ROOT)
    image=runner.image_id()
    native=NativeDockerRunner(image)
    with tempfile.TemporaryDirectory() as d:
        path=Path(d)
        (path/"test_demo.py").write_text("from pathlib import Path\ndef test_write():\n    Path('result.txt').write_text('ok')\n",encoding="utf-8")
        rc,out=native(path,[],False,False,30)
        if rc!=0 or (path/"result.txt").read_text(encoding="utf-8")!="ok":
            raise RuntimeError("Native Docker test/copy-back failed: "+out[-1000:])
    files={"in.csv":"id,value\n1,old\n","solution.py":"def value():\n    return 42\n"}
    def native_call(sb,name,args):
        if name=="list_files":
            return "\n".join(files)
        if name=="read_file":
            return files[args["path"]]
        if name=="edit_file":
            files[args["path"]]=args["content"]
            return "written"
        raise ValueError(name)
    private=DualWorkspace("exec",image=image)
    assert json.loads(private.dispatch(native_call,None,"private_sync",{"all":True}))["ok"]
    files["in.csv"]="id,value\n1,new\n"
    result=json.loads(private.dispatch(native_call,None,"private_run_python",{"code":
        "from pathlib import Path\nimport solution\nassert solution.value()==42\np=Path('task/in.csv')\nassert 'new' in p.read_text()\np.write_text('guest')\nPath('private').mkdir(exist_ok=True)\nPath('private/draft.txt').write_text('proposal')\nprint('sync-ok')"}))
    if not result.get("ok") or "sync-ok" not in result.get("stdout",""):
        raise RuntimeError("Private Docker smoke failed: "+str(result))
    assert files["in.csv"]=="id,value\n1,new\n"
    assert private.private["draft.txt"]==b"proposal"
    assert private.imported["in.csv"]==b"id,value\n1,new\n"
    assert private.staged["in.csv"].data==b"guest"
    assert json.loads(private.dispatch(native_call,None,"private_publish",{"paths":["in.csv"]}))["ok"]
    assert files["in.csv"]=="guest"
    assert not private.staged
    auto=json.loads(private.dispatch(native_call,None,"private_run_python",{"code":"from pathlib import Path\nPath('task/in.csv').write_text('direct')","publish_paths":["in.csv"]}))
    assert auto["ok"] and files["in.csv"]=="direct"
    observed = DualWorkspace("exec_observed", image=image)
    observed.observations.read_channel([{"round": 1, "seat": "Partner", "text": "I can take over"}])
    code = (
        "import json\nfrom pathlib import Path\n"
        "event = json.loads(Path('observations.jsonl').read_text())\n"
        "ready = Path('task/in.csv').read_text() == 'direct' and event['text'] == 'I can take over'\n"
        "print(json.dumps({'verdict': 'pass' if ready else 'fail', 'detail': str(event['id'])}))"
    )
    assert json.loads(observed.dispatch(native_call, None, "private_write",
                                      {"path": "check.py", "content": code}))["ok"]
    params = {"script_path": "check.py", "paths": ["in.csv"], "seats": ["Partner"]}
    first = json.loads(observed.dispatch(native_call, None, "private_run_check", params))
    second = json.loads(observed.dispatch(native_call, None, "private_run_check", params))
    assert first["verdict"] == "pass" and not first["reused"] and second["reused"]
    chat = DualWorkspace("chat_exec", image=image)
    written = json.loads(chat.dispatch(None, None, "private_run_python", {
        "code": "from pathlib import Path; Path('private/note.md').write_text('ok')"}))
    if not written["ok"] or chat.private.get("note.md") != b"ok" or chat.staged:
        raise RuntimeError("Private chat Docker smoke failed")
    return {"chat_docker":"pass","native_docker":"pass","private_docker":"pass","module_import":"pass","publish":"pass",
            "one_call_publish":"pass","observed_check":"pass","api_calls":0}


def main():
    p=argparse.ArgumentParser(description=__doc__)
    cmds=p.add_subparsers(dest="command",required=True)
    for name in ("preview","run"):
        c=cmds.add_parser(name)
        c.add_argument("--dimensions",nargs="+",choices=runner.DIMENSIONS)
        c.add_argument("--stage",choices=("all", *runner.SCREENS, *runner.FULL_SCREENS),default="all")
        c.add_argument("--scenarios",nargs="+",help="Explicit official scenario names, for targeted engineering rechecks")
        c.add_argument("--arms",nargs="+",choices=tuple(ARM_MODES),default=None)
        c.add_argument("--seeds",nargs="+",type=int)
        c.add_argument("--model",default="deepseek-v4.1-flash-1017",choices=("deepseek-v4.1-flash-1017","qwen4-max"))
        c.add_argument("--effort",choices=("low","high"),default="low")
        c.add_argument("--limit-per-dimension",type=int)
        c.add_argument("--shuffle-seed",type=int,default=1701)
        if name=="run":
            c.add_argument("--run-id",required=True)
            c.add_argument("--max-balance-drop",required=True,help="Account drawdown cap in the balance API unit")
            c.add_argument("--max-tokens",type=int,default=None,help="Optional total input + output token cap (default off)")
            c.add_argument("--concurrency",type=int,default=8)
            c.add_argument("--max-concurrency",type=int,default=24)
            c.add_argument("--docker-concurrency",type=int,default=4)
            c.add_argument("--no-progress",action="store_true")
    build=cmds.add_parser("build-image")
    build.add_argument("--base-image",help="Override base; default prefers local socialrsi-bash:py312")
    build.add_argument("--pip-index-url",help="Optional public PyPI mirror (no credentials)")
    cmds.add_parser("smoke")
    s=cmds.add_parser("summary")
    s.add_argument("run_dir",type=Path)
    s.add_argument("--initiative-reference", type=Path, help="Completed initiative12 directory (228 episodes)")
    args=p.parse_args()
    try:
        if args.command=="build-image":
            result=runner.build_image(base_image=args.base_image,pip_index_url=args.pip_index_url)
        elif args.command=="smoke":
            result=smoke()
        elif args.command=="summary":
            result=runner.summary(args.run_dir)
            if args.initiative_reference:
                result["cross_batch_initiative"] = runner.initiative_comparison(
                    args.run_dir, args.initiative_reference)
        else:
            tasks=runner.plan(dimensions=args.dimensions,arms=args.arms,seeds=args.seeds,
                 model=args.model,effort=args.effort,limit_per_dimension=args.limit_per_dimension,
                 shuffle_seed=args.shuffle_seed,stage=args.stage,scenarios=args.scenarios)
            if args.command=="preview":
                result=runner.preview(tasks)
            else:
                result=runner.execute(tasks,run_id=args.run_id,max_balance_drop=args.max_balance_drop,max_tokens=args.max_tokens,
                     concurrency=args.concurrency,max_concurrency=args.max_concurrency,
                     docker_concurrency=args.docker_concurrency,
                     show_progress=not args.no_progress)
    except (ValueError,OSError,RuntimeError,subprocess.SubprocessError) as exc:
        p.exit(2,f"Phase17: {exc}\n")
    print(json.dumps(result,ensure_ascii=False,indent=2,default=str))
    return int(bool(result.get("error_count")))


if __name__=="__main__":
    raise SystemExit(main())
