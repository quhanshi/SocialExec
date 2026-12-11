from types import SimpleNamespace
import json
import pytest

from socialrsi.phase13 import workspace
from socialrsi.runtime.ci_dual_workspace import DualWorkspace
from socialrsi.runtime.ci_docker import SandboxInfrastructureError


def test_ready_accepts_pinned_image_id(monkeypatch):
    image="sha256:"+"a"*64
    calls=[]
    def run(args,**kwargs):
        calls.append(args)
        return SimpleNamespace(returncode=0,stdout=image+"\n" if "inspect" in args else "27.0\n",stderr="")
    monkeypatch.setattr(workspace.subprocess,"run",run)
    result=workspace.check_docker_sandbox_ready(image)
    assert result["ready"]
    assert ["docker","image","inspect",image,"--format","{{.Id}}"] in calls


def test_first_python_auto_imports_and_output_failure_is_not_infrastructure():
    files={"in.csv":"1,2"}
    def native(sb,name,args):
        if name=="list_files":
            return "\n".join(files)
        if name=="read_file":
            return files[args["path"]]
        raise ValueError(name)
    class Fake:
        def execute(self,**kwargs):
            assert kwargs["files"]["task/in.csv"]==b"1,2"
            raise workspace.WorkspaceValidationError("Oversized generated output")
    events=[]
    w=DualWorkspace("exec",executor=Fake(),event_sink=events.append)
    out=json.loads(w.dispatch(native,None,"private_run_python",{"code":"print(1)"}))
    assert not out["ok"]
    assert not w.infrastructure_errors
    assert any(e["kind"]=="python_start" for e in events)
    assert w.imported=={"in.csv":b"1,2"}


def test_docker_error_contains_original_detail():
    class Fake:
        def execute(self,**kwargs):
            raise RuntimeError("docker image inspection failed")
    events=[]
    w=DualWorkspace("exec",executor=Fake(),event_sink=events.append)
    def native(sb,name,args):
        return "" if name=="list_files" else ""
    with pytest.raises(RuntimeError,match="docker image inspection failed"):
        w.dispatch(native,None,"private_run_python",{"code":"pass"})
    assert "docker image inspection failed" in w.infrastructure_errors[0]
    assert any(e["kind"]=="docker_error" for e in events)
    assert SandboxInfrastructureError.nonretryable
