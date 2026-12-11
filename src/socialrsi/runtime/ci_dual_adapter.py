"""Opt-in, ContextVar-scoped native CI sandbox integration.

The upstream loop owns turn order, replay, action execution, step caps and
scoring. Only the evaluated seat's live native sandbox calls get extra tools.
"""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import wraps
import __future__
import inspect
import textwrap
import re
import threading

from socialrsi.runtime.accounting import ACTIVE_REQUEST, activity
from socialrsi.runtime.ci_gateway import install_ci_transport, metered_ci_call
from socialrsi.runtime.ci_dual_workspace import DualWorkspace, PRIVATE_TOOLS, tools_for
from socialrsi.runtime.ci_docker import SandboxInfrastructureError
from socialrsi.runtime.storage import append_jsonl_atomic

CURRENT = ContextVar("ci_dual_episode",default=None)
LOCK = threading.Lock()


@dataclass
class EpisodeScope:
    model: str
    episode_id: str
    version: str
    addendum: str
    workspace: DualWorkspace
    native_runner: object
    usage_log: object
    native: object = None
    armed: bool = False
    event_sink: object = None
    pending_publications: list[dict] = field(default_factory=list)


# The pinned upstream loop owns the exact chronological tool history, including
# intermediate stop gates. Insert one append hook at its live-tool boundary,
# not a post-hoc score override. Keep the checkout and checker untouched.
_LIVE_APPEND = 't["tool_calls"].append({"round": round_no, "step": step, "name": name, "input": args, "result_head": res[:1500]})'
_HOOK_NAME = "_socialexec_append_live_tool_call"


def append_live_tool_call(history, parent):
    scope = CURRENT.get()
    index = len(history)
    history.append(parent)
    if scope is None or not scope.pending_publications:
        return
    pending = scope.pending_publications[:]
    scope.pending_publications.clear()
    if parent["name"] not in PRIVATE_TOOLS or any(p["via"] != parent["name"] for p in pending):
        raise SandboxInfrastructureError("Publication trace lost its live parent tool")
    for edit in pending:
        history.append({**edit, "round": parent["round"], "step": parent["step"],
                        "parent_tool_index": index, "source": "private_publication"})


def instrument_live_history(original):
    """Compile a narrowly instrumented copy of the pinned upstream function.

    The original function remains available outside our episode scope. Fail
    closed if the upstream live append contract changes, before paid calls.
    No changes to model messages, tool budget, checker, or prefill/replay.
    """
    lines, start = inspect.getsourcelines(original)
    source = textwrap.dedent("".join(lines))
    if source.count(_LIVE_APPEND) != 1:
        raise RuntimeError("Unsupported CI live tool history boundary; verify pinned checkout")
    source = source.replace(_LIVE_APPEND,
        _HOOK_NAME + '(t["tool_calls"], {"round": round_no, "step": step, "name": name, "input": args, "result_head": res[:1500]})')
    namespace = original.__globals__
    if _HOOK_NAME in namespace and namespace[_HOOK_NAME] is not append_live_tool_call:
        raise RuntimeError("Conflicting CI history hook")
    namespace[_HOOK_NAME] = append_live_tool_call
    local = {}
    exec(compile("\n"*(start-1)+source, inspect.getsourcefile(original) or "<ci-episode>",
                 "exec", flags=__future__.annotations.compiler_flag, dont_inherit=True), namespace, local)
    patched = local[original.__name__]

    @wraps(original)
    def run(*args, **kwargs):
        if CURRENT.get() is None:
            return original(*args, **kwargs)
        result = patched(*args, **kwargs)
        if CURRENT.get().pending_publications:
            raise SandboxInfrastructureError("Unconsumed native publication trace")
        return result
    return run


def install(ep, llm, sb):
    with LOCK:
        if getattr(ep,"_socialexec_dual_installed",False):
            return
        if not all(hasattr(sb,k) for k in ("PYTEST_RUNNER","PYTHON_RUNNER","Sandbox")):
            raise RuntimeError("Unsupported CI sandbox interface; use the pinned checkout")
        original_call, original_load = ep.call_model, ep.load_episode
        # Real upstream always exposes run_episode. Test doubles without a
        # complete episode loop can still exercise tool permission routing.
        patched_run = instrument_live_history(ep.run_episode) if hasattr(ep,"run_episode") else None
        original_native, original_init = sb.Sandbox.call, sb.Sandbox.__init__
        original_scripted_edit = getattr(sb.Sandbox,"scripted_edit",None)
        original_run_tests = getattr(sb.Sandbox,"run_tests",None)
        original_once, original_log = llm._call_once, llm._log
        install_ci_transport(llm)

        def call_once(model,provider,*args,**kwargs):
            return metered_ci_call(llm,original_once,model,provider,*args,**kwargs)

        def log(entry):
            scope = CURRENT.get()
            request = ACTIVE_REQUEST.get()
            if scope is None or request is None:
                return original_log(entry)
            append_jsonl_atomic(scope.usage_log,{**entry,"record_key":request.record_key,
                                                 "attempt_id":request.attempt_id})

        def load(path):
            meta,record,directory = original_load(path)
            scope = CURRENT.get()
            if scope is not None and meta.get("id")==scope.episode_id and scope.addendum:
                meta = {**meta,"evaluated_addendum":scope.addendum}
            return meta,record,directory

        def init(instance,*args,**kwargs):
            original_init(instance,*args,**kwargs)
            scope = CURRENT.get()
            if scope is not None and scope.native is None:
                scope.native = instance

        def call_model(model,system,messages,tools=None,**kwargs):
            scope = CURRENT.get()
            if scope is not None:
                # Abort before another paid model call after a genuine Docker error.
                errors = [*getattr(scope.native_runner,"infrastructure_errors",[]), *scope.workspace.infrastructure_errors]
                if errors:
                    raise SandboxInfrastructureError("Docker infrastructure error: "+"; ".join(errors)[:3000])
                scope.armed = False
                names = {t.get("name") for t in (tools or [])}
                tag = kwargs.get("tag","")
                live = (model==scope.model and tag.startswith(f"{scope.episode_id}/{scope.version}/")
                        and {"read_file","list_files","edit_file","send_message","submit"} <= names)
                if live and scope.workspace.allowed():
                    scope.armed = True
                    # First step has the original current-round prompt. Later
                    # steps preserve the same round rather than parsing model text.
                    first = messages[0].get("content","") if messages else ""
                    matches = re.findall(r"Round (\d+) of \d+\.",str(first))
                    if matches:
                        scope.workspace.round_no = int(matches[-1])
                    tools = [*tools,*tools_for(scope.workspace.mode)]
            response = original_call(model,system,messages,tools=tools,**kwargs)
            if scope is not None and scope.event_sink is not None:
                scope.event_sink({"kind":"model_response","model":model,"tag":kwargs.get("tag"),"response":response})
            return response

        def invalidate(instance,path=None):
            scope=CURRENT.get()
            if scope is not None and instance is scope.native:
                scope.workspace.invalidate(path)

        if original_scripted_edit is not None:
            def scripted_edit(instance,path,*args,**kwargs):
                try:
                    return original_scripted_edit(instance,path,*args,**kwargs)
                finally:
                    invalidate(instance,path)
            sb.Sandbox.scripted_edit=scripted_edit
        if original_run_tests is not None:
            def run_tests(instance,*args,**kwargs):
                try:
                    return original_run_tests(instance,*args,**kwargs)
                finally:
                    invalidate(instance)
            sb.Sandbox.run_tests=run_tests

        def native_call(instance,name,args):
            if name not in PRIVATE_TOOLS:
                try:
                    output = original_native(instance,name,args)
                finally:
                    if name=="edit_file":
                        invalidate(instance,args.get("path"))
                scope = CURRENT.get()
                if scope is not None and scope.event_sink is not None and instance is scope.native:
                    scope.event_sink({"kind":"native_tool","name":name,"args":args,"output":output})
                return output
            scope = CURRENT.get()
            if scope is None or not scope.armed or instance is not scope.native:
                raise PermissionError("Private tools are restricted to the live evaluated role")
            if scope.event_sink is not None:
                scope.event_sink({"kind":"private_tool_start","name":name,"args":args})
            if scope.pending_publications:
                raise SandboxInfrastructureError("Unconsumed native publication trace before next private call")

            def nested_native(target, operation, arguments):
                if target is not instance:
                    raise PermissionError("Publication cannot address a different sandbox")
                result = original_native(target, operation, arguments)
                if operation == "edit_file" and not str(result).startswith("ERROR"):
                    # A successful native write is a real action even if a
                    # subsequent verification or another batch member fails.
                    edit = {"name":"edit_file", "input":dict(arguments),
                            "result_head":str(result)[:1500], "via":name}
                    scope.pending_publications.append(edit)
                    if scope.event_sink is not None:
                        scope.event_sink({"kind":"publication_native_edit", **edit})
                return result

            with activity(name):
                output = scope.workspace.dispatch(nested_native,instance,name,args)
            if scope.event_sink is not None:
                scope.event_sink({"kind":"private_tool_result","name":name,"output":output})
            return output

        llm._call_once, llm._log = call_once,log
        ep.load_episode,ep.call_model = load,call_model
        if patched_run is not None:
            ep.run_episode = patched_run
        sb.Sandbox.__init__,sb.Sandbox.call = init,native_call
        ep._socialexec_dual_installed=True


@contextmanager
def episode_scope(scope,sb):
    token=CURRENT.set(scope)
    py=sb.PYTHON_RUNNER.set(scope.native_runner.python_run)
    tests=sb.PYTEST_RUNNER.set(scope.native_runner)
    try:
        yield scope
    finally:
        sb.PYTEST_RUNNER.reset(tests)
        sb.PYTHON_RUNNER.reset(py)
        CURRENT.reset(token)
