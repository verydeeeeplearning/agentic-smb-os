"""Provision one explicitly virtual I7 store and scoped local diagnostic account."""

from datetime import datetime, timedelta
import json
from pathlib import Path
import secrets
import sys
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def main():
    from odoo import Command, SUPERUSER_ID, api
    from odoo.modules.registry import Registry
    from odoo.tools import config
    config.parse_config(['-c', str(ROOT / '.local/smb-os/odoo.conf'), '-d', 'smb_os_dev', '--no-http'], setup_logging=True)
    directory = ROOT / '.local/smb-os/i7'
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / 'worker-config.json'
    if path.exists():
        saved = json.loads(path.read_text(encoding='utf-8'))
        print(json.dumps({'store_id': saved['fixture_store_id'], 'operator_uid': saved['operator_uid'], 'already_provisioned': True}))
        return
    with Registry('smb_os_dev').cursor() as cr:
        cr.execute('SHOW data_directory')
        if Path(cr.fetchone()[0]).resolve() != (ROOT / '.local/smb-os/pgdata').resolve():
            raise SystemExit('Not the isolated local cluster')
        env = api.Environment(cr, SUPERUSER_ID, {})
        admin = env.ref('base.user_admin')
        worker = env['res.users'].with_context(no_reset_password=True).create({
            'name': 'I7 public-contract diagnostic worker', 'login': 'i7_ops_' + uuid4().hex,
            'password': secrets.token_urlsafe(32), 'company_id': admin.company_id.id,
            'company_ids': [Command.set(admin.company_ids.ids)],
            'group_ids': [Command.set([env.ref('agentic_smb.group_smb_operations_worker').id])],
        })
        store = env['smb.store'].with_user(admin).create({'name': 'I7 공개 규격 가상 매장', 'member_ids': [Command.link(worker.id)]})
        key = env['res.users.apikeys'].with_user(worker)._generate('smb_operations', 'I7 local virtual store diagnostic', datetime.now() + timedelta(days=1))
        settings = {'url': 'http://127.0.0.1:8069', 'operations_worker_key': key, 'operations_worker_uid': worker.id,
            'fixture_store_id': store.id, 'fixture_store_ref': store.public_id, 'operator_uid': admin.id}
    path.write_text(json.dumps(settings, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({'store_id': settings['fixture_store_id'], 'store_ref': settings['fixture_store_ref'],
                      'operator_uid': settings['operator_uid'], 'worker_uid': settings['operations_worker_uid'],
                      'config': path.relative_to(ROOT).as_posix()}))


if __name__ == '__main__':
    main()
