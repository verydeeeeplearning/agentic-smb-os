"""Inventory a clean checkout. Usage: python scan.py PATH_TO_ODOO
The JSON includes all modules plus top-level and framework file inventories.
"""
import ast
import csv
import graphlib
import io
import json
import re
import subprocess
import sys
import warnings
from collections import Counter, defaultdict
from pathlib import Path, PurePosixPath
from xml.etree import ElementTree as ET

repo = Path(sys.argv[1]).resolve()
out = Path(__file__).resolve().parent
def git(*args):
    return subprocess.check_output(["git", "-C", str(repo), *args])
if git("status", "--porcelain", "--untracked-files=no").strip():
    raise SystemExit("Tracked source differs from HEAD.")
revision = git("rev-parse", "HEAD").decode().strip()
files = {}
for entry in git("ls-tree", "-r", "-l", "-z", "HEAD").split(b"\0"):
    if entry:
        meta, pathname = entry.split(b"\t", 1)
        files[pathname.decode()] = int(meta.split()[-1])
module_path = re.compile(r"^(addons/([^/]+)|odoo/addons/([^/]+))/__manifest__\.py$")
modules = {}
locations = {}
for p in files:
    match = module_path.match(p)
    if not match:
        continue
    path, name1, name2 = match.groups()
    key = name1 or name2
    assert key not in modules
    manifest = ast.literal_eval((repo / p).read_text(encoding="utf-8-sig"))
    locations[path] = key
    modules[key] = dict(path=path, title=manifest["name"], summary=" ".join((manifest.get("summary") or "").split()),
          description=" ".join((manifest.get("description") or "").split())[:450], category=manifest.get("category") or "(미지정)",
          license=manifest.get("license"), application=bool(manifest.get("application")), installable=manifest.get("installable", True),
          auto_install=manifest.get("auto_install",False), depends=manifest.get("depends",[]),
          external=manifest.get("external_dependencies",{}), assets=list(manifest.get("assets",{})),
          data=manifest.get("data",[]), demo=manifest.get("demo",[]),
          hooks={k:v for k,v in manifest.items() if k.endswith("_hook")},
          counts=Counter(), models=set(), extends=set(), xml_models=Counter(), security=Counter(), test_samples=[])
categories=Counter()
unresolved=defaultdict(list)
reverse=defaultdict(set)
for key,m in modules.items():
    categories[m["category"]]+=1
    for dependency in set(m["depends"]):
        if dependency in modules:
            reverse[dependency].add(key)
        else:
            unresolved[dependency].append(key)
graph = {k:set(v["depends"])&modules.keys() for k,v in modules.items()}
try:
    order=list(graphlib.TopologicalSorter(graph).static_order())
    acyclic=True
except graphlib.CycleError:
    acyclic=False
for k,m in modules.items():
    pending=list(graph[k])
    seen=set()
    while pending:
        d=pending.pop()
        if d not in seen:
            seen.add(d)
            pending.extend(graph[d]-seen)
    m["transitive_internal_count"]=len(seen)
    m["used_by"]=sorted(reverse[k])

def literal(expr):
    try:
        return ast.literal_eval(expr)
    except (TypeError,ValueError,SyntaxError):
        return None

def strings(value):
    if isinstance(value,str):
        return [value]
    if isinstance(value,(tuple,list)):
        return [e for e in value if isinstance(e,str)]
    return []

def leaf(expr):
    return getattr(expr,"attr",getattr(expr,"id",""))

def metrics(tree, m, testarea, filename):
    test_methods=0
    for c in ast.walk(tree):
        if isinstance(c,(ast.FunctionDef,ast.AsyncFunctionDef)) and c.name.startswith("test_"):
            test_methods+=1
        if testarea or not isinstance(c, ast.ClassDef):
            continue
        attr={}
        for node in c.body:
            if isinstance(node,ast.Assign) and len(node.targets)==1 and isinstance(node.targets[0],ast.Name):
                attr[node.targets[0].id]=node.value
        if not any(k in attr for k in ("_name","_inherit","_inherits")):
            continue
        if not any(leaf(b) in {"Model","AbstractModel","TransientModel","BaseModel"} for b in c.bases):
            continue
        if "_name" in attr:
            m["models"].update(strings(literal(attr["_name"])))
        if "_inherit" in attr:
            m["extends"].update(strings(literal(attr["_inherit"])))
        if "_inherits" in attr:
            parents=literal(attr["_inherits"])
            if isinstance(parents,dict):
                m["extends"].update(k for k in parents if isinstance(k,str))
    if testarea:
        m["counts"]["test_methods"]+=test_methods
        if test_methods: m["test_samples"].append([filename,test_methods])
    if not testarea:
        for c in ast.walk(tree):
            if isinstance(c,(ast.FunctionDef,ast.AsyncFunctionDef)):
                if any(leaf(d.func if isinstance(d,ast.Call) else d)=="route" for d in c.decorator_list):
                    m["counts"]["route_decorated_methods"]+=1

roots=Counter()
core_dirs=Counter()
extensions=Counter()
totals=Counter()
parse_errors=[]
no_module=Counter()
for p,b in files.items():
    path=PurePosixPath(p)
    parts=path.parts
    roots[parts[0] if len(parts)>1 else "(root files)"]+=1
    if parts[0]=="odoo" and len(parts)>1:
        core_dirs[parts[1] if len(parts)>2 else "(root files)"]+=1
    ext=path.suffix.lower() or "(none)"
    extensions[ext]+=1
    root="/".join(parts[:3 if parts[:2]==("odoo","addons") else 2])
    key=locations.get(root)
    m=modules.get(key)
    if m:
        cnt=m["counts"]
        cnt["files"]+=1
        cnt["blob_bytes"]+=b
        cnt["translation_files"]+=ext in {".po",".pot"}
        cnt["javascript_files"]+=ext in {".js",".mjs"}
        cnt["static_test_files"]+=("/static/tests/" in p)
    else:
        cnt=no_module
    testarea="tests" in parts
    if ext==".py":
        cnt["python_files"]+=1
        totals["python_files"]+=1
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                tree=ast.parse((repo/p).read_bytes(),filename=p)
            totals["python_parsed"]+=1
            if m: metrics(tree,m,testarea,p)
        except (SyntaxError,ValueError,UnicodeError) as exc:
            parse_errors.append([p,type(exc).__name__,str(exc)[:170]])
    if ext==".xml":
        cnt["xml_files"]+=1
        totals["xml_files"]+=1
        try:
            x=ET.parse(repo/p)
            totals["xml_parsed"]+=1
            if m and p[len(root)+1:] in m["data"]:
                for record in x.iter("record"):
                    model=record.get("model")
                    if model: m["xml_models"][model]+=1
        except (ET.ParseError,ValueError,UnicodeError,LookupError) as exc:
            parse_errors.append([p,type(exc).__name__,str(exc)[:170]])
    if m and p.endswith("/security/ir.access.csv"):
        reader=csv.DictReader(io.StringIO((repo/p).read_text(encoding="utf-8-sig")))
        for row in reader:
            if any(row.values()): m["security"]["csv_rows"]+=1
    if ext in {".js",".mjs"}:
        totals["javascript_files"]+=1
    if ext in {".po",".pot"}:
        totals["translation_files"]+=1
extensions_by_model=defaultdict(set)
for k,m in modules.items():
    for n in m["extends"]: extensions_by_model[n].add(k)
    for n in ("models","extends"):
        m[n]=sorted(m[n])
    m["test_samples"]=sorted(m["test_samples"],key=lambda x:(-x[1],x[0]))[:5]
nodes=sorted(modules)
summary=dict(commit=revision,files=len(files),blob_bytes=sum(files.values()),roots=roots,
            core_dirs=core_dirs,extensions=extensions,modules=len(modules),
            declared_edges=sum(len(set(m["depends"])) for m in modules.values()),
            acyclic_internal=acyclic,unresolved=unresolved,categories=categories,
            application=sum(m["application"] for m in modules.values()),
            auto_install=sum(m["auto_install"] is True or isinstance(m["auto_install"],list) for m in modules.values()),
            noninstallable=[k for k in nodes if not modules[k]["installable"]],
            l10n_prefix=sum(k.startswith("l10n_") for k in nodes),
            test_prefix=sum(k.startswith("test_") for k in nodes),
            totals=totals,nonmodule_source=no_module,parse_errors=parse_errors,
            most_extended=sorted(((k,len(v)) for k,v in extensions_by_model.items()),key=lambda x:(-x[1],x[0]))[:30])
(out/"inventory.json").write_text(json.dumps({"summary":summary,"modules":{k:modules[k] for k in nodes}},
                    ensure_ascii=False,separators=(",",":")),encoding="utf-8")
print(json.dumps({k:summary[k] for k in ("files","modules","declared_edges","acyclic_internal","unresolved","auto_install","application","l10n_prefix","test_prefix","noninstallable","totals","parse_errors")},ensure_ascii=True))
