"""Run the real 0.9.25 frontend, both emitted targets, and guard checks."""
import argparse
import hashlib
import json
from pathlib import Path
import random
import subprocess
import sys
import tempfile

ROOT=Path(__file__).resolve().parents[1]
FIX=ROOT/"fixtures"
ALLOW=FIX/"allow.tarl"
DENY=FIX/"deny.tarl"
SOURCE=FIX/"release.thirsty"
CASES={}


def case(name):
    def inner(fn):
        CASES["PROD.COMPILER."+name]=fn
        return fn
    return inner


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


class Fixture:
    def __init__(self,base,runtime):
        self.root=base
        self.runtime=runtime

    def run(self,args,code=0):
        p=subprocess.run(list(map(str,args)),cwd=self.root,capture_output=True,timeout=24)
        assert p.returncode==code,(args,p.returncode,p.stdout,p.stderr)
        return p

    def cli(self,*args,status=0):
        p=self.run([sys.executable,"-m","tl_compiler.cli",*args],status)
        return json.loads(p.stdout if status==0 else p.stderr)

    def source(self,text,name="case.thirsty"):
        p=self.root/name
        p.write_text(text,encoding="utf-8")
        return p

    def build(self,target="node",policy=ALLOW,level=1,source=SOURCE,name="art",status=0):
        out=self.root/name
        args=("--policy",policy) if policy is not None else ()
        r=self.cli("build",source,"--runtime",self.runtime,"--target",target,"--out",out,"--opt",level,*args,status=status)
        return out,r

    def guest(self,target,policy=ALLOW,status=0):
        return self.run([self.runtime,"run",target,"--policy",policy],status)

    def node(self,target,policy=ALLOW,status=0):
        return self.run([self.runtime,"run-js",target,"--policy",policy,"--authority","compiler-tests"],status)


@case("FRONTEND")
def frontend(f):
    token=f.cli("inspect",SOURCE,"--view","tokens")
    assert token[:4]==[{"kind":k,"lexeme":v,"span":s} for k,v,s in [
        ("MODULE","module",[1,1,1,7]),("IDENTIFIER","release_demo",[1,8,1,20]),
        ("COLON",":",[1,20,1,21]),("GOVERNED","governed",[1,22,1,30])]]
    tree=f.cli("inspect",SOURCE,"--view","ast")
    assert tree["kind"]=="Program" and tree["header"]["mode"]=="governed"
    assert [s["kind"] for s in tree["stmts"]]==["VariableDecl","VariableDecl","VariableDecl","IfStmt"]
    assert tree["stmts"][0]["init_expr"]["op"]=="STAR"
    assert tree["stmts"][3]["then_block"]["statements"][1]["span"]==[7,5,7,17]
    # Tooling can inspect a genuine construct outside the compiler's codegen subset.
    fn=f.source("module demo: governed\nglass add(a: Int) -> Int { return a + 1 }\n")
    assert f.cli("inspect",fn)["stmts"][0]["kind"]=="FunctionDecl"


@case("DIAGNOSTICS")
def diagnostics(f):
    lex=f.source("module demo: governed\ndrink x = §\n")
    a=f.cli("inspect",lex,"--view","tokens",status=2)["diagnostics"][0]
    assert (a["stage"],a["code"],a["span"][:2])==("lex","E001",[2,11])
    malformed=f.source("module demo: governed\ndrink x = )\n")
    a=f.cli("diagnose",malformed,status=2)["diagnostics"][0]
    assert a["stage"]=="parse" and a["code"]=="E901" and a["span"][0]==2
    typed=f.source('module demo: governed\ndrink x: Int = "bad"\n')
    a=f.cli("diagnose",typed,status=2)["diagnostics"][0]
    assert (a["stage"],a["code"],a["span"][:2])==("lower","CTL103",[2,1])
    unknown=f.source("module demo: governed\npour peridot\n")
    assert f.cli("diagnose",unknown,status=2)["diagnostics"][0]["code"]=="CTL102"


@case("TYPED-IR")
def typed(f):
    out=f.cli("inspect",SOURCE,"--view","ir")
    assert [r["value"]["typ"] for r in out["steps"]]==["Int","Int","Bool","Bool"]
    assert out["steps"][0]["value"]["known"]==20
    assert out["steps"][3]["value"]["op"]=="load"
    assert f.cli("diagnose",SOURCE)["ok"] is True
    exact=f.source("module demo: governed\npour 9007199254740991 + 1\n")
    assert f.cli("diagnose",exact,status=2)["diagnostics"][0]["code"]=="CTL106"
    nested=f.source("module demo: governed\nthirsty (true) { drink inner: Int = 1 }\npour inner\n")
    assert f.cli("diagnose",nested,status=2)["diagnostics"][0]["code"]=="CTL102"


@case("OPTIMIZATION")
def optimization(f):
    # Independently expected arithmetic and branch outputs; one deterministic fixture
    # exercises generated statements, negative folding, quotes and both branch paths.
    rng=random.Random(925)
    expressions=[]
    expected=[]
    for i in range(10):
        a,b,c=(rng.randint(-15,15) for _ in range(3))
        n=(a+b)*c
        expressions += [f"drink item_{i}: Int = ({a} + {b}) * {c}",
            f'thirsty (item_{i} > 0) {{ pour "pos" }} hydrated {{ pour "nonpos" }}',
            f"pour item_{i}"]
        expected += ["pos" if n>0 else "nonpos",str(n)]
    expressions+=['pour "quote: \\" and slash: \\\\"']
    expected+=['quote: " and slash: \\']
    source=f.source("module math: governed\n"+"\n".join(expressions)+"\n")
    want=("\n".join(expected)+"\n").encode()
    assert f.guest(source).stdout==want
    results=[]
    for opt in (0,1,2):
        out,report=f.build("thirsty",level=opt,source=source,name=f"level-{opt}")
        assert f.guest(out/"entry.thirsty",policy=out/"policy.tarl").stdout==want
        results.append(report)
    assert results[0]["passes"]=={"folded":0,"propagated":0}
    assert results[1]["passes"]["folded"]>0 and results[1]["passes"]["propagated"]==0
    assert results[2]["passes"]["propagated"]>0
    assert results[0]["effects"]==results[1]["effects"]==results[2]["effects"]
    assert results[0]["files"]["entry.thirsty"]!=results[2]["files"]["entry.thirsty"]


@case("TARGET-PARITY")
def parity(f):
    baseline=f.guest(SOURCE).stdout
    assert baseline==b"release ready\n20\n"
    for opt in (0,2):
        out,_=f.build(level=opt,name=f"js-{opt}")
        assert f.node(out/"entry.js",out/"policy.tarl").stdout==baseline
    source=f.source("module values: pure\ndrink known: Int = 5 * 4\nknown\n")
    out,_=f.build("thirsty",None,2,source,"pure")
    p=f.run([f.runtime,"run",out/"entry.thirsty"])
    assert p.stdout==b""


@case("SOURCE-MAPS")
def maps(f):
    out,receipt=f.build(level=2)
    m=json.loads((out/"source-map.json").read_bytes())
    assert m["source_sha256"]==sha(SOURCE)
    assert m["generated_js_sha256"]==sha(out/"entry.js")
    generated=(out/"entry.thirsty").read_text().splitlines()
    matches=[str(idx) for idx,line in enumerate(generated,1) if line.strip()=="pour 20"]
    assert len(matches)==1
    intermediate=matches[0]
    expected=[8,5,8,16]
    assert m["generated_thirsty_to_original"][intermediate]["original_span"]==expected
    js=(out/"entry.js").read_text().splitlines()
    locations=[(int(line),r) for line in m["generated_js_to_original"] for r in m["generated_js_to_original"][line]
               if r["generated_thirsty_line"]==int(intermediate)]
    assert locations and all(r["original_span"]==expected for _,r in locations)
    assert any("__broker('write'" in js[line-1] for line,_ in locations)
    assert all(sha(out/name)==h for name,h in receipt["files"].items())
    assert (out/"build-receipt.json").is_file()


@case("GOVERNANCE")
def authority(f):
    denied,_=f.build(policy=DENY,name="denied")
    p=f.node(denied/"entry.js",denied/"policy.tarl",status=2)
    assert p.stdout==b"" and b"Governance denied: write stdout" in p.stderr
    allowed,_=f.build(name="allowed")
    p=f.node(allowed/"entry.js",DENY,status=1)
    assert p.stdout==b"" and b"artifact does not match" in p.stderr
    p=f.run(["node",allowed/"entry.js"],code=2)
    assert p.stdout==b"" and p.stderr
    denied_source,_=f.build("thirsty",DENY,name="denied-source")
    p=f.guest(denied_source/"entry.thirsty",denied_source/"policy.tarl",status=2)
    assert p.stdout==b"" and b"DENY" in p.stderr


@case("FAIL-CLOSED")
def refusal(f):
    out,r=f.build("llvm-exe",name="unsafe",status=2)
    assert not out.exists() and r["diagnostics"][0]["code"]=="CTL201"
    out,r=f.build("node",None,name="missing",status=2)
    assert not out.exists() and r["diagnostics"][0]["code"]=="CTL203"
    dynamic=f.source('module demo: governed\nimport "nonexistent.thirsty" as x\npour 2\n')
    out,r=f.build("node",source=dynamic,name="dynamic",status=2)
    assert not out.exists() and r["diagnostics"][0]["code"]=="CTL104"
    core=f.source("module demo: core\npour 8\n")
    out,r=f.build("thirsty",source=core,name="core",status=2)
    assert not out.exists() and r["diagnostics"][0]["code"]=="CTL109"
    occupied=f.root/"occupied"
    occupied.mkdir()
    marker=occupied/"keep"
    marker.write_bytes(b"unchanged")
    _,r=f.build(name="occupied",status=2)
    assert r["diagnostics"][0]["code"]=="CTL202" and marker.read_bytes()==b"unchanged"
    large=f.source(" "*33000)
    assert f.cli("diagnose",large,status=2)["diagnostics"][0]["code"]=="CTL001"


def main():
    p=argparse.ArgumentParser()
    p.add_argument("--runtime",required=True)
    a=p.parse_args()
    print(subprocess.check_output([a.runtime,"--version"],text=True).strip(),flush=True)
    print("Node "+subprocess.check_output(["node","--version"],text=True).strip(),flush=True)
    for name,fn in CASES.items():
        with tempfile.TemporaryDirectory(prefix="tl-compiler-test-") as d:
            fn(Fixture(Path(d),a.runtime))
        print("PASS",name,flush=True)
    print(f"{len(CASES)}/{len(CASES)} passed")


if __name__=="__main__":
    main()
