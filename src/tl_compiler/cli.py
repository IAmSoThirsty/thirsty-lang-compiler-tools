"""Inspect and compile an explicitly supported subset of Thirsty-Lang 0.9.25."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

from .frontend import Failed, fail, lower, read_frontend, read_source, serialize, token_view
from .lowering import effects, emission, optimize

RUN_LIMIT=12
POLICY_LIMIT=32768
NODE_MAP=re.compile(r"^\s+const ranges = (\{[^\n]+\});$",re.MULTILINE)
TARGETS={"node","thirsty"}


def wire(value):
    return json.dumps(value,indent=2,ensure_ascii=True,allow_nan=False)+"\n"


def write_json(path,obj):
    path.write_text(wire(obj),encoding="utf-8")


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def staged_policy(source,out):
    with source.open("rb") as f: data=f.read(POLICY_LIMIT+1)
    if not data or len(data)>POLICY_LIMIT:
        fail("CTL204","policy is empty or exceeds the compiler byte bound",stage="admission")
    p=out/"policy.tarl"
    p.write_bytes(data)
    return p


def invoke(exe,stage,*args):
    env={k:v for k,v in os.environ.items() if k.upper() in {"PATH","PATHEXT","SYSTEMROOT","WINDIR","LD_LIBRARY_PATH"}}
    env.update({"HOME":str(stage),"USERPROFILE":str(stage),"TMPDIR":str(stage),"TMP":str(stage),
                "TEMP":str(stage),"PYTHONDONTWRITEBYTECODE":"1","PYTHONUTF8":"1","LANG":"C.UTF-8"})
    try:
        p=subprocess.run([exe,*args],cwd=stage,env=env,timeout=RUN_LIMIT,capture_output=True)
    except subprocess.TimeoutExpired:
        fail("CTL205","reference backend timed out",stage="backend")
    if p.returncode:
        detail=(p.stderr or p.stdout).decode("utf-8","replace")[:1100].strip()
        fail("CTL206",detail or "reference backend refused the program",stage="backend")
    return p.stdout


def compiler(path,runtime,target,out,policy,level):
    if target not in TARGETS:
        fail("CTL201","target is unsupported; no ungoverned or governance-loss fallback",stage="admission")
    if out.exists() or out.is_symlink():
        fail("CTL202","output location already exists",stage="admission")
    code=read_source(path)
    _,tree=read_frontend(code)
    typed=lower(tree)
    optimized,counts=optimize(typed,level)
    footprint=effects(typed)
    if effects(optimized)!=footprint:
        fail("CTL207","optimizer changed the effect footprint",stage="admission")
    if (footprint or target=="node") and policy is None:
        fail("CTL203","this build requires an explicit TARL policy",stage="admission")
    rt=shutil.which(runtime)
    if not rt:
        fail("CTL208","0.9.25 backend executable not found",stage="backend")
    rt=str(Path(rt).resolve())
    normalized,line_map=emission(optimized)
    with tempfile.TemporaryDirectory(prefix="tl-compile-") as d:
        stage=Path(d)
        if invoke(rt,stage,"--version").strip()!=b"Thirsty-Lang 0.9.25":
            fail("CTL208","the reference backend must be Thirsty-Lang 0.9.25",stage="backend")
        original=stage/"original.thirsty"
        original.write_text(code,encoding="utf-8")
        target_source=stage/"entry.thirsty"
        target_source.write_text(normalized,encoding="utf-8")
        invoke(rt,stage,"check",original.name)
        invoke(rt,stage,"check",target_source.name)
        original_hash=digest(original)
        original.unlink()
        policy_copy=staged_policy(policy,stage) if policy is not None else None
        mapping={"schema":"TL-COMPILER-MAP-1","source":path.name,
                 "source_sha256":original_hash,
                 "generated_thirsty_sha256":digest(target_source),
                 "generated_thirsty_to_original":line_map}
        build_names=["entry.thirsty","source-map.json","typed-ir.json"]
        if policy_copy is not None:
            build_names.append("policy.tarl")
        if target=="node":
            invoke(rt,stage,"build",target_source.name,"--target","js","--policy","policy.tarl","--emit-manifest")
            js=stage/"entry.js"
            manifest=stage/"entry.manifest.json"
            if not js.is_file() or not manifest.is_file():
                fail("CTL209","reference backend did not emit its policy-bound target",stage="backend")
            found=NODE_MAP.search(js.read_text(encoding="utf-8"))
            if not found:
                fail("CTL210","reference Node range map missing",stage="backend")
            ranges=json.loads(found[1])
            composed={}
            for js_line, values in ranges.items():
                result=[]
                for start,end,index,local_line,local_col in values:
                    orig=line_map.get(str(local_line))
                    if index!=0 or orig is None:
                        fail("CTL210","unmapped reference Node range",stage="backend")
                    result.append({"column_start":start,"column_end":end,"generated_thirsty_line":local_line,
                                   "generated_thirsty_column":local_col,**orig})
                composed[js_line]=result
            if not composed and optimized.steps:
                fail("CTL210","reference produced no source ranges for a nonempty program",stage="backend")
            mapping.update({"generated_js_sha256":digest(js),"generated_js_to_original":composed})
            build_names+=["entry.js","entry.manifest.json"]
        write_json(stage/"source-map.json",mapping)
        write_json(stage/"typed-ir.json",serialize(optimized))
        receipt={"schema":"TL-COMPILER-BUILD-1","runtime":"Thirsty-Lang 0.9.25","target":target,
                 "optimization_level":level,"passes":counts,"effects":footprint,
                 "source_sha256":original_hash,"policy_sha256":digest(policy_copy) if policy_copy is not None else None,
                 "files":{name:digest(stage/name) for name in build_names}}
        write_json(stage/"build-receipt.json",receipt)
        # Exclusive directory creation refuses any existing path; the receipt
        # is placed last so a failed write cannot masquerade as a completed build.
        out.mkdir()
        for name in (*build_names,"build-receipt.json"):
            with (stage/name).open("rb") as src, (out/name).open("xb") as dst:
                shutil.copyfileobj(src,dst)
        return receipt


def app():
    p=argparse.ArgumentParser(description=__doc__)
    sub=p.add_subparsers(dest="cmd",required=True)
    inspect=sub.add_parser("inspect")
    inspect.add_argument("source",type=Path)
    inspect.add_argument("--view",choices=("tokens","ast","ir"),default="ast")
    check=sub.add_parser("diagnose")
    check.add_argument("source",type=Path)
    build=sub.add_parser("build")
    build.add_argument("source",type=Path)
    build.add_argument("--runtime",default="thirsty")
    build.add_argument("--target",required=True)
    build.add_argument("--out",required=True,type=Path)
    build.add_argument("--policy",type=Path)
    build.add_argument("--opt",choices=(0,1,2),type=int,default=1)
    return p


def main():
    n=app().parse_args()
    try:
        if n.cmd=="build":
            validated=compiler(n.source,n.runtime,n.target,n.out,n.policy,n.opt)
        elif n.cmd=="inspect":
            tokens,tree=read_frontend(read_source(n.source),syntax=n.view!="tokens")
            if n.view=="tokens":
                validated=token_view(tokens)
            else:
                validated=serialize(lower(tree) if n.view=="ir" else tree)
        else:
            strict=lower(read_frontend(read_source(n.source))[1])
            validated={"ok":True,"diagnostics":[],"effects":effects(strict)}
        sys.stdout.write(wire(validated))
        return 0
    except Failed as e:
        sys.stderr.write(wire({"ok":False,"diagnostics":e.diagnostics}))
        return 2
    except (OSError,RecursionError,ValueError,RuntimeError):
        sys.stderr.write(wire({"ok":False,"diagnostics":[{
            "severity":"error","code":"CTL900","stage":"host","span":[1,1,1,1],
            "message":"local I/O, size or backend format check failed"}]}))
        return 2


if __name__=="__main__":
    raise SystemExit(main())
