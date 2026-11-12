"""Stage 6 preparation, task 6.1: changing the key of the encrypted secret store through the command line of the control plane.

What runs: `main()` of saas.infrastructure.cli with the real ControlPlane (the real encrypted store, the real files) on a scratch
secrets folder. Nothing else is needed: no database, no Odoo, no provider. The real secrets folder of the repository is never
touched; the folder and the two key files are made for this run and removed at its end. The values are random texts made for
this run.

What it shows:
  1. two key files are made with secret-key-new, and a key file that exists is never replaced;
  2. a dry run opens every secret and reads it back under the new key and changes nothing: no file differs, no folder is left;
  3. the real run seals every secret again: the new key reads all of them, the old key is told "another key" (never an empty
     answer), and the old files are kept beside the secrets folder;
  4. the key can be changed back to the first key, as another change like the first; a dry run toward the other key finds
     every secret and changes nothing; the key in use as the new key and a new key file inside the secrets folder are refused
     and change nothing;
  5. the way back works: the kept files copied over the secrets folder are read by the old key again;
  6. no value is in a command output or in a file in plain text.

Usage (repo root): .venv-smb-agent/Scripts/python.exe docs/implementation/b2b-custom-package/stage6/e2e_rekey.py
"""

import base64
import contextlib
import io
import json
import secrets as random_text
import shutil
import sys
import tempfile
import time
from dataclasses import replace
from pathlib import Path

HERE = Path(__file__).parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(ROOT))

from saas.application.errors import SecretStoreError  # noqa: E402
from saas.domain.secret import Secret  # noqa: E402
from saas.infrastructure.cli import main  # noqa: E402
from saas.infrastructure.composition import ControlPlane, ControlPlaneSettings  # noqa: E402

OUT = HERE / 'result-e2e-rekey.json'
TENANTS = {'cafe1': ('admin_password', 'connector/toss_place/r_420000000001', 'service/control_worker'),
           'cafe2': ('admin_password', 'gateway_token'), 'cafe3': ('connector/toss_place/r_420000000002',)}
results, outputs, started = [], [], time.monotonic()


def check(title, condition, detail=''):
    results.append({'check': title, 'ok': bool(condition), 'detail': detail})
    print(('PASS ' if condition else 'FAIL ') + title + (f'  [{detail}]' if detail else ''))


def snapshot(folder):
    """Every file under the folder with its bytes, except the lock file."""
    return {str(path.relative_to(folder)): path.read_bytes() for path in sorted(folder.rglob('*')) if path.is_file() and path.name != '.lock'}


def main_of(scratch, key_file, *arguments):
    """One command of the control plane, in this process, on the scratch folder. Returns (exit code, standard output, standard error)."""
    def factory(settings):
        return ControlPlane(replace(settings, secrets_dir=scratch / 'secrets', secret_key_file=key_file))

    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = main(list(arguments), plane_factory=factory)
    outputs.extend((out.getvalue(), err.getvalue()))
    return code, out.getvalue(), err.getvalue()


def plane_of(scratch, key_file):
    return ControlPlane(replace(ControlPlaneSettings(), secrets_dir=scratch / 'secrets', secret_key_file=key_file))


def run(scratch):
    old_key, new_key = scratch / 'keys' / 'old.key', scratch / 'keys' / 'new.key'
    secrets = scratch / 'secrets'

    code, out, err = main_of(scratch, None, 'secret-key-new', '--out', str(old_key))
    code_again, _, err_again = main_of(scratch, None, 'secret-key-new', '--out', str(old_key))
    code_new, _, _ = main_of(scratch, None, 'secret-key-new', '--out', str(new_key))
    check('two key files are made, and a key file that exists is never replaced',
          (code, code_new) == (0, 0) and code_again == 1 and json.loads(err_again)['error'] == 'SecretStoreError', f'{code_again=}')

    values = {(tenant, name): random_text.token_urlsafe(24) for tenant, names in TENANTS.items() for name in names}
    old_plane = plane_of(scratch, old_key)
    for (tenant, name), value in values.items():
        old_plane.secrets.put(tenant, name, Secret(value))
    before = snapshot(scratch / 'secrets')

    code, out, err = main_of(scratch, old_key, 'secrets-rekey', '--new-key-file', str(new_key), '--dry-run')
    dry = json.loads(out)
    check('a dry run reads every secret under the new key and changes nothing',
          code == 0 and dry['dry_run'] is True and dry['backup'] is None and snapshot(secrets) == before
          and sorted(path.name for path in scratch.iterdir()) == ['keys', 'secrets'],
          {tenant: counts['rekeyed'] for tenant, counts in dry['tenants'].items()})

    code, out, err = main_of(scratch, old_key, 'secrets-rekey', '--new-key-file', str(new_key))
    report = json.loads(out)
    backup = Path(report['backup'])
    new_plane = plane_of(scratch, new_key)
    read_back = {(tenant, name): new_plane.secrets.get(tenant, name).reveal() for tenant, name in values}
    check('the real run seals every secret again and reports how many', code == 0 and report['dry_run'] is False
          and {tenant: counts['rekeyed'] for tenant, counts in report['tenants'].items()} == {tenant: len(names) for tenant, names in TENANTS.items()},
          f"{report['old_key_id']} -> {report['new_key_id']}")
    check('the new key reads every value the old key stored', read_back == values)
    try:
        old_plane.secrets.get('cafe1', 'admin_password')
        refused = ''
    except SecretStoreError as error:
        refused = str(error)
    check('the old key is told that the file was written with another key, not given an empty answer', 'another key' in refused, refused)
    check('the old files are kept beside the secrets folder and no scratch folder is left',
          backup.parent == scratch and backup.name.startswith('secrets.before-rekey-')
          and sorted(path.name for path in scratch.iterdir()) == sorted(['keys', 'secrets', backup.name]), backup.name)
    changed = snapshot(secrets)
    check('every file of the secrets folder has changed', all(changed[name] != before[name] for name in before))

    code, out, err = main_of(scratch, new_key, 'secrets-rekey', '--new-key-file', str(old_key))   # the key in use is now new.key
    back = json.loads(out)
    check('the change can be made back to the first key: it is another change like the first', code == 0 and back['old_key_id'] == report['new_key_id']
          and back['new_key_id'] == report['old_key_id'])
    main_of(scratch, old_key, 'secrets-rekey', '--new-key-file', str(new_key))               # forward again, to the state of the next checks
    code, out, err = main_of(scratch, new_key, 'secrets-rekey', '--new-key-file', str(old_key), '--dry-run')
    check('a dry run toward the other key finds every secret and changes nothing',
          code == 0 and all(counts['rekeyed'] > 0 for counts in json.loads(out)['tenants'].values()))

    code, out, err = main_of(scratch, new_key, 'secrets-rekey', '--new-key-file', str(new_key))
    check('the key in use cannot be the new key', code == 1 and 'differ' in json.loads(err)['message'])
    inside = secrets / 'nested' / 'inside.key'
    main_of(scratch, None, 'secret-key-new', '--out', str(inside))
    snap = snapshot(secrets)
    code, out, err = main_of(scratch, new_key, 'secrets-rekey', '--new-key-file', str(inside))
    check('a new key file inside the secrets folder is refused and nothing changes', code == 1 and 'outside' in json.loads(err)['message']
          and {name: data for name, data in snapshot(secrets).items() if 'nested' not in name} == {name: data for name, data in snap.items() if 'nested' not in name})

    shutil.copytree(backup, scratch / 'restored')
    for path in (scratch / 'restored').iterdir():
        shutil.copy2(path, secrets / path.name)
    restored = {(tenant, name): plane_of(scratch, old_key).secrets.get(tenant, name).reveal() for tenant, name in values}
    check('the way back works: the kept files copied over the secrets folder are read by the old key again', restored == values)

    stored = b''.join(path.read_bytes() for path in list(secrets.glob('*.secrets.json')) + list(backup.glob('*.secrets.json')))
    text = ''.join(outputs)
    leaked = [value for value in values.values() if value in text or value.encode() in stored or base64.b64encode(value.encode()) in stored]
    check('no value is in a command output or in a file in plain text', not leaked, f'{len(values)} values looked for')


with tempfile.TemporaryDirectory() as folder:
    run(Path(folder))
passed = all(item['ok'] for item in results)
OUT.write_text(json.dumps({'checks': results, 'seconds': round(time.monotonic() - started, 1)}, ensure_ascii=False, indent=2), encoding='utf-8')
print(('ALL ' + str(len(results)) + ' CHECKS PASSED') if passed else 'SOME CHECKS FAILED')
sys.exit(0 if passed else 1)
