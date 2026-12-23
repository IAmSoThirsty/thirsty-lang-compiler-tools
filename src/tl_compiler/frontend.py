"""Pinned reference lexer/parser, plus a separately implemented typed lowerer."""
from dataclasses import dataclass, fields, is_dataclass
from enum import Enum
from importlib.metadata import version
import operator
from pathlib import Path
import re

from utf.thirsty_lang import ast
from utf.thirsty_lang.lexer import Lexer
from utf.thirsty_lang.parser import Parser
from utf.thirsty_lang.source_limits import SourceLimitError

SOURCE_LIMIT=32768
TOKEN_LIMIT=4096
DEPTH_LIMIT=48
INT_LIMIT=2**53-1
SAFE_IDENT=re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}\Z")
SPAN=(1,1,1,1)
TYPES=("Int","Bool","String")
OPS={
    "PLUS": ("+",operator.add), "MINUS": ("-",operator.sub), "STAR": ("*",operator.mul),
    "LT": ("<",operator.lt), "LE": ("<=",operator.le), "GT": (">",operator.gt), "GE": (">=",operator.ge),
    "EQEQ": ("==",operator.eq), "NE": ("!=",operator.ne),
    "AND": ("and",lambda a,b:a and b), "OR": ("or",lambda a,b:a or b),
    "NEGATE": ("-",operator.neg), "NOT": ("not",operator.not_),
}


class Failed(Exception):
    def __init__(self,*diagnostics):
        self.diagnostics=list(diagnostics)


def signal(code, detail, where=SPAN, stage="lower"):
    return {"stage":stage,"code":code,"message":detail,"span":list(where),"severity":"error"}


def fail(code,detail,where=SPAN,stage="lower"):
    raise Failed(signal(code,detail,where,stage))


def frontend_diagnostics(errors,stage):
    return [dict(stage=stage,code=x.code,message=x.message,span=list(x.span),severity=str(x.severity)) for x in errors]


def read_source(path: Path):
    with path.open("rb") as h:
        data=h.read(SOURCE_LIMIT+1)
    if len(data)>SOURCE_LIMIT:
        fail("CTL001","source exceeds 32768 bytes",stage="input")
    try:
        return data.decode("utf-8")
    except UnicodeError:
        fail("CTL002","source must be UTF-8",stage="input")


def read_frontend(code, *, syntax=True):
    if version("thirsty-lang")!="0.9.25":
        fail("CTL003","Thirsty-Lang 0.9.25 distribution required",stage="input")
    try:
        lexer=Lexer(code)
        tokens=lexer.lex()
        if len(tokens)>TOKEN_LIMIT:
            fail("CTL004","source exceeds the compiler token bound",stage="lex")
        if lexer.get_errors():
            raise Failed(*frontend_diagnostics(lexer.get_errors(),"lex"))
        if not syntax:
            return tokens,None
        p=Parser(tokens)
        tree=p.parse()
        if p.errors:
            raise Failed(*frontend_diagnostics(p.errors,"parse"))
        if tree.parse_failed:
            fail("E901","failed parse cannot be lowered",stage="parse")
        return tokens,tree
    except (SourceLimitError,RecursionError):
        fail("E902","reference frontend resource bound exceeded",stage="parse")


def serialize(obj):
    if isinstance(obj,Enum):return obj.name
    if is_dataclass(obj):
        return {"kind":type(obj).__name__,**{f.name:serialize(getattr(obj,f.name)) for f in fields(obj)}}
    if isinstance(obj,(list,tuple)):return [serialize(i) for i in obj]
    if isinstance(obj,dict):return {k:serialize(v) for k,v in obj.items()}
    if obj is None or isinstance(obj,(str,int,float,bool)):return obj
    fail("CTL005","unsupported frontend view value",stage="inspect")


def token_view(tokens):
    return [{"kind":x.type.name,"lexeme":x.lexeme,"span":[x.line,x.col,*x.end]} for x in tokens]


@dataclass(frozen=True)
class Value:
    op: str
    typ: str
    span: tuple
    args: tuple = ()
    data: object = None
    known: object = None


@dataclass(frozen=True)
class Step:
    op: str
    span: tuple
    value: Value
    name: str = ""
    yes: tuple = ()
    no: tuple | None = None


@dataclass(frozen=True)
class Module:
    name: str
    mode: str
    span: tuple
    steps: tuple


def ident(name,span):
    if not isinstance(name,str) or SAFE_IDENT.fullmatch(name) is None:
        fail("CTL101","identifier outside the portable compiler subset",span)
    return name


def checked_int(n,span):
    if not -INT_LIMIT<=n<=INT_LIMIT:
        fail("CTL106","integer exceeds the portable exact range",span)
    return n


def expression(node, bound, depth=0):
    if depth>DEPTH_LIMIT:
        fail("CTL107","lowering depth bound exceeded",node.span)
    span=node.span
    if type(node) is ast.IntLiteral:
        return Value("literal","Int",span,data=checked_int(node.value,span),known=node.value)
    if type(node) is ast.BoolLiteral:
        return Value("literal","Bool",span,data=node.value,known=node.value)
    if type(node) is ast.StringLiteral:
        if len(node.value)>512 or any(not 32<=ord(ch)<=126 for ch in node.value):
            fail("CTL106","strings in this lowering subset must be at most 512 printable ASCII characters",span)
        return Value("literal","String",span,data=node.value,known=node.value)
    if type(node) is ast.Identifier:
        name=ident(node.name,span)
        if name not in bound:
            fail("CTL102","unbound identifier: "+name,span)
        original=bound[name]
        return Value("load",original.typ,span,data=name,known=original.known)
    if type(node) is ast.UnaryOp:
        e=expression(node.operand,bound,depth+1)
        op="NEGATE" if node.op.name=="MINUS" else node.op.name
        if (op,e.typ) not in (("NEGATE","Int"),("NOT","Bool")):
            fail("CTL103","unary operand has the wrong type or operation is unsupported",span)
        known=OPS[op][1](e.known)
        if e.typ=="Int": checked_int(known,span)
        return Value(op,e.typ,span,(e,),known=known)
    if type(node) is ast.BinaryOp:
        a,b=(expression(n,bound,depth+1) for n in (node.left,node.right))
        op=node.op.name
        if op in ("PLUS","MINUS","STAR","LT","LE","GT","GE"):
            valid=a.typ==b.typ=="Int"
            out="Int" if op in ("PLUS","MINUS","STAR") else "Bool"
        elif op in ("AND","OR"):
            valid=a.typ==b.typ=="Bool"
            out="Bool"
        elif op in ("EQEQ","NE"):
            valid=a.typ==b.typ
            out="Bool"
        else:
            fail("CTL104","operator outside the verified subset: "+op,span)
        if not valid:
            fail("CTL103","operator operands have incompatible types",span)
        answer=OPS[op][1](a.known,b.known)
        if out=="Int": checked_int(answer,span)
        return Value(op,out,span,(a,b),known=answer)
    fail("CTL104","expression outside the verified subset: "+type(node).__name__,span)


def statements(nodes, bound, mode, depth=0):
    result=[]
    scope=dict(bound)
    for node in nodes:
        if depth>DEPTH_LIMIT:
            fail("CTL107","branch nesting exceeds the compiler bound",node.span)
        if type(node) is ast.VariableDecl:
            name=ident(node.name,node.span)
            if node.is_mut or node.init_expr is None:
                fail("CTL105","only initialized immutable bindings may be compiled",node.span)
            if name in scope:
                fail("CTL108","duplicate or shadowing binding: "+name,node.span)
            val=expression(node.init_expr,scope)
            if node.var_type and (node.var_type not in TYPES or node.var_type!=val.typ):
                fail("CTL103","binding annotation does not match the inferred type",node.span)
            scope[name]=val
            result.append(Step("bind",node.span,val,name))
        elif type(node) is ast.PourStmt:
            if mode!="governed":
                fail("CTL109","stdout requires an explicit governed module",node.span)
            result.append(Step("stdout",node.span,expression(node.value,scope)))
        elif type(node) is ast.IfStmt:
            cond=expression(node.condition,scope)
            if cond.typ!="Bool":
                fail("CTL103","branch condition must be Bool",node.condition.span)
            if type(node.then_block) is not ast.BlockStmt:
                fail("CTL104","unsupported branch body",node.span)
            yes=statements(node.then_block.statements,scope,mode,depth+1)
            no=None
            if type(node.else_block) is ast.BlockStmt:
                no=statements(node.else_block.statements,scope,mode,depth+1)
            elif type(node.else_block) is ast.IfStmt:
                no=statements([node.else_block],scope,mode,depth+1)
            elif node.else_block is not None:
                fail("CTL104","unsupported alternate body",node.span)
            result.append(Step("branch",node.span,cond,yes=yes,no=no))
        elif type(node) is ast.ExprStmt:
            result.append(Step("evaluate",node.span,expression(node.expr,scope)))
        else:
            fail("CTL104","statement outside the verified subset: "+type(node).__name__,node.span)
    return tuple(result)


def lower(tree):
    header=tree.header
    if header is None:
        name,mode,span="compiled","core",tree.span
    else:
        name,mode,span=ident(header.name,header.span),header.mode,header.span
    if mode not in ("core","pure","strict","governed"):
        fail("CTL110","module mode is not supported",span)
    return Module(name,mode,span,statements(tree.stmts,{},mode))
