"""Build the standalone Korean module index from scan.py's inventory."""
import ast
import json
import re
from pathlib import Path

base = Path(__file__).resolve().parent
project = base.parent.parent
repo = project.parent.parent
inventory = json.loads((base / "inventory.json").read_text(encoding="utf-8"))
commit = inventory["summary"]["commit"]
modules = inventory["modules"]
notes = json.loads((base/"app-notes.json").read_text(encoding="utf-8"))
assert set(notes) <= modules.keys()
assert all(k in notes for k,m in modules.items() if m["application"])
for key, m in modules.items():
    m["note"] = notes.get(key)
    translations = repo / m["path"] / "i18n/ko.po"
    if not translations.is_file():
        continue
    blocks = translations.read_text(encoding="utf-8-sig").split("\n\n")
    marker = re.compile(r'model:ir\.module\.module,(shortdesc|summary):base\.module_' + re.escape(key) + r'(?:\s|$)')
    for block in blocks:
        match = marker.search(block)
        if not match or "#, fuzzy" in block:
            continue
        result = re.search(r'^msgstr (".*"(?:\n".*")*)',block,re.M)
        original = re.search(r'^msgid (".*"(?:\n".*")*)',block,re.M)
        if not result or not original:
            continue
        def value(o):
            return " ".join("".join(ast.literal_eval(s) for s in o.group(1).splitlines()).split())
        name = "title" if match.group(1)=="shortdesc" else "summary"
        if value(original) == " ".join(m[name].split()) and value(result):
            m[name+"_ko"]=value(result)
template=(base/"atlas-template.html").read_text(encoding="utf-8")
payload=json.dumps(modules,ensure_ascii=False,separators=(",",":")).replace("<",r"\u003c")
(project/"Odoo-Module-Atlas.html").write_text(template.replace("@@COMMIT@@",commit).replace("@@DATA@@",payload),encoding="utf-8")
print(len(modules), "module entries;", sum(bool(v.get("title_ko")) for v in modules.values()), "matching translated titles")
