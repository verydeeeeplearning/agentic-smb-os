"""Run the actual addon suite inside the isolated Linux stack and reject empty success."""

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

sys.path.insert(0, '/workspace/dev/smb_os')
from verify_test_log import summarize

label = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + uuid4().hex[:8]
addon = Path('/workspace/custom_addons/agentic_smb')
modules = os.environ.get('SMB_TEST_MODULES', 'agentic_smb').split(',')
if modules not in (['agentic_smb'], ['agentic_smb', 'agentic_smb_replenishment'],
                   ['agentic_smb', 'agentic_smb_replenishment', 'agentic_smb_pos_sales']):
    raise SystemExit('Unsupported test module selection')
source_suffixes = ('.py', '.xml', '.csv') if len(modules) == 1 else ('.py', '.xml', '.csv', '.js', '.scss')


def fingerprint():
    roots = [addon.parent / module for module in modules]
    files = sorted(p for root in roots for p in root.rglob('*') if p.is_file() and p.suffix in source_suffixes and '__pycache__' not in p.parts)
    base = addon if len(modules) == 1 else addon.parent
    records = [[p.relative_to(base).as_posix(), hashlib.sha256(p.read_bytes()).hexdigest()] for p in files]
    return hashlib.sha256(json.dumps(records, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


source_fingerprint = fingerprint()
log = Path('/out') / (label + '.log')
command = [sys.executable, 'odoo-bin', '--addons-path=odoo/addons,addons,custom_addons',
    '--data-dir=/var/lib/odoo', '--db_host=db', '--db_user=smb_os', '--database=smb_os_test',
    '--init=' + ','.join(modules), '--update=' + ','.join(modules), '--without-demo=True', '--test-enable',
    '--test-tags=' + ','.join('/' + module for module in modules), '--stop-after-init', '--http-port=8071', '--workers=0', '--max-cron-threads=0']
with log.open('w', encoding='utf-8') as output:
    completed = subprocess.run(command, stdout=output, stderr=subprocess.STDOUT, check=False)
text = log.read_text(encoding='utf-8')
summaries = {module: summarize(text, completed.returncode, module) for module in modules}
result = dict(summaries[modules[0]])
result['passed'] = all(r['passed'] for r in summaries.values())
if len(modules) > 1:
    result.update(selected_modules=modules, module_test_counts={module: r['module_tests'] for module, r in summaries.items()})
source_fingerprint_after = fingerprint()
result['passed'] = result['passed'] and source_fingerprint == source_fingerprint_after
result.update(platform='Linux Docker', source_fingerprint=source_fingerprint, log=log.name,
    source_fingerprint_after=source_fingerprint_after, source_unchanged=source_fingerprint == source_fingerprint_after,
    source_suffixes=list(source_suffixes),
    log_sha256=hashlib.sha256(log.read_bytes()).hexdigest(), python=sys.version, executed_at=datetime.now(timezone.utc).isoformat())
summary = log.with_suffix('.summary.json')
summary.write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
print(json.dumps(result), flush=True)
raise SystemExit(0 if result['passed'] else 1)
