"""Typed IR passes, normalized Thirsty-Lang emission and provenance maps."""
from dataclasses import replace
import json

from .frontend import OPS, Value


def optimize(module, level):
    counts={"folded":0,"propagated":0}
    def expr(e):
        args=tuple(expr(a) for a in e.args)
        if e.op=="load" and level>=2:
            counts["propagated"]+=1
            return Value("literal",e.typ,e.span,data=e.known,known=e.known)
        if e.op in OPS and level>=1 and all(x.op=="literal" for x in args):
            counts["folded"]+=1
            folded=OPS[e.op][1](*(x.data for x in args))
            if type(folded) is not type(e.known) or folded!=e.known:
                raise RuntimeError("optimizer did not preserve typed value")
            return Value("literal",e.typ,e.span,data=folded,known=folded)
        return replace(e,args=args)
    def block(steps):
        return tuple(replace(s,value=expr(s.value),yes=block(s.yes),
                             no=None if s.no is None else block(s.no)) for s in steps)
    return replace(module,steps=block(module.steps)),counts


def effects(module):
    found=[]
    def visit(steps,path):
        for pos,s in enumerate(steps):
            branch=[*path,pos]
            if s.op=="stdout":
                found.append({"action":"write","target":"stdout","path":branch,"span":list(s.span)})
            if s.op=="branch":
                visit(s.yes,[*branch,"then"])
                if s.no is not None: visit(s.no,[*branch,"else"])
    visit(module.steps,[])
    return found


def emission(module):
    lines=[]
    original={}
    def line(text,span):
        lines.append(text)
        original[str(len(lines))]={"original_span":list(span)}
    def expr(e):
        if e.op=="load":return e.data
        if e.op=="literal":
            if e.typ=="Bool":return "true" if e.data else "false"
            if e.typ=="Int":return "("+str(e.data)+")" if e.data<0 else str(e.data)
            return json.dumps(e.data,ensure_ascii=True)
        op=OPS[e.op][0]
        if len(e.args)==1:
            return "("+op+" "+expr(e.args[0])+")"
        return "("+expr(e.args[0])+" "+op+" "+expr(e.args[1])+")"
    def body(steps,depth):
        p="    "*depth
        for step in steps:
            v=expr(step.value)
            if step.op=="bind":line(p+f"drink {step.name}: {step.value.typ} = {v}",step.span)
            elif step.op=="stdout":line(p+"pour "+v,step.span)
            elif step.op=="evaluate":line(p+v,step.span)
            elif step.op=="branch":
                line(p+"thirsty ("+v+") {",step.span)
                body(step.yes,depth+1)
                if step.no is not None:
                    line(p+"} hydrated {",step.span)
                    body(step.no,depth+1)
                line(p+"}",step.span)
            else: raise RuntimeError("unregistered IR instruction")
    line(f"module {module.name}: {module.mode}",module.span)
    body(module.steps,0)
    return "\n".join(lines)+"\n",original
