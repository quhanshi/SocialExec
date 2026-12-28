"""Guest-only slot for a small, stateless RHS forecast function. Docker is the security boundary."""
import ast
import math
import sys

ALLOWED = dict(len=len, range=range, enumerate=enumerate, zip=zip, abs=abs, bool=bool,
               round=round, any=any, all=all, min=min, max=max, sum=sum, float=float,
               int=int, list=list, tuple=tuple, sorted=sorted, dict=dict, reversed=reversed)
METHODS = ("count", "get", "append", "index", "items", "keys", "values")
NODES = (ast.Module, ast.FunctionDef, ast.arguments, ast.arg, ast.Return, ast.Name, ast.Load,
         ast.Store, ast.Assign, ast.AugAssign, ast.Expr, ast.Pass, ast.Break, ast.Continue,
         ast.If, ast.IfExp, ast.For, ast.Call, ast.keyword, ast.List, ast.Tuple, ast.Dict,
         ast.ListComp, ast.GeneratorExp, ast.DictComp, ast.comprehension, ast.Constant,
         ast.Subscript, ast.Slice, ast.Compare, ast.UnaryOp, ast.BoolOp, ast.BinOp, ast.Not,
         ast.UAdd, ast.USub, ast.Or, ast.And, ast.In, ast.NotIn, ast.Eq, ast.NotEq, ast.Gt,
         ast.Lt, ast.GtE, ast.LtE, ast.Is, ast.IsNot, ast.Add, ast.Sub, ast.Mult, ast.Div,
         ast.FloorDiv, ast.Mod, ast.BitXor, ast.Attribute, ast.Starred)

def check(source):
    if not source.isascii() or len(source)>2400:
        raise ValueError('size')
    tree=ast.parse(source)
    if len(tree.body)!=1 or not isinstance(tree.body[0],ast.FunctionDef):
        raise ValueError('function')
    f=tree.body[0]
    a=f.args
    if (f.name!='predict' or f.decorator_list or f.returns or getattr(f,'type_params',())
        or a.vararg or a.kwarg or a.defaults or a.posonlyargs or a.kwonlyargs
        or [x.arg for x in a.args]!=['h','p'] or any(x.annotation for x in a.args)):
        raise ValueError('signature')
    for x in ast.walk(tree):
        if not isinstance(x,NODES) or (isinstance(x,ast.FunctionDef) and x is not f):
            raise ValueError('syntax')
        if isinstance(x,ast.Name) and (x.id.startswith('_') or x.id=='predict'):
            raise ValueError('name')
        if isinstance(x,ast.Attribute) and x.attr not in METHODS:
            raise ValueError('method')
        if isinstance(x,ast.Call):
            if not (isinstance(x.func,ast.Name) and x.func.id in ALLOWED or isinstance(x.func,ast.Attribute)):
                raise ValueError('call')
        if isinstance(x,ast.Constant) and x.value is not None:
            if type(x.value) in (int,float,bool):
                if not abs(x.value)<=1000000:raise ValueError('constant')
            elif not (isinstance(x.value,str) and len(x.value)<200):
                raise ValueError('literal')
    return compile(tree,'<revision>','exec')

class StepLimit(Exception):pass

def evaluate(source,h,p):
    # Each invocation (including an old version in a shadow window) starts from scratch.
    program=check(source)
    env={'__builtins__':dict(ALLOWED)}
    count=0
    def guard(frame,event,arg):
        nonlocal count
        if frame.f_code.co_filename=='<revision>':
            count+=1
            if count>15000:raise StepLimit()
        return guard
    prior=sys.gettrace()
    try:
        sys.settrace(guard)
        exec(program,env)
        output=env['predict']([list(row) for row in h],p)
    finally:
        sys.settrace(prior)
    if output is None:return None
    if type(output) not in (float,int) or not 0<=output<=1 or not math.isfinite(output):
        raise ArithmeticError('not a probability')
    return float(output)
