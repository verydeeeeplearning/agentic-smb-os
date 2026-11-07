"""Provision only the isolated local synthetic I2 test accounts and goals."""

import argparse
from datetime import datetime, timedelta
import json
from pathlib import Path
import secrets
import sys
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--case', default='normal')
    parser.add_argument('--sdk', action='store_true')
    parser.add_argument('--model-max-calls', type=int, default=4)
    parser.add_argument('--model-budget-usd', default='0.006')
    args = parser.parse_args()
    from odoo import Command, SUPERUSER_ID, api
    from odoo.modules.registry import Registry
    from odoo.tools import config

    config.parse_config(['-c', str(ROOT / '.local/smb-os/odoo.conf'), '-d', 'smb_os_dev', '--no-http'])
    import psycopg2
    with psycopg2.connect(host='127.0.0.1', port=config['db_port'], user=config['db_user'], dbname='smb_os_dev') as connection:
        with connection.cursor() as cursor:
            cursor.execute('SHOW data_directory')
            if Path(cursor.fetchone()[0]).resolve() != (ROOT / '.local/smb-os/pgdata').resolve():
                raise SystemExit('Not the isolated development cluster')
    state = ROOT / '.local/smb-os/i2'
    state.mkdir(parents=True, exist_ok=True)
    path = state / 'worker-config.json'
    with Registry('smb_os_dev').cursor() as cr:
        env = api.Environment(cr, SUPERUSER_ID, {})
        admin = env.ref('base.user_admin')
        if path.exists():
            settings = json.loads(path.read_text(encoding='utf-8'))
            store = env['smb.store'].browse(settings['fixture_store_id'])
            if store.company_id != admin.company_id:
                raise SystemExit('Unexpected I2 fixture company')
        else:
            users = []
            keys = []
            for role_name in ('worker', 'executor'):
                user = env['res.users'].with_context(no_reset_password=True).create({
                    'name': 'I2 local ' + role_name, 'login': 'i2_' + role_name + '_' + uuid4().hex,
                    'password': secrets.token_urlsafe(32), 'company_id': admin.company_id.id,
                    'company_ids': [Command.set(admin.company_ids.ids)],
                    'group_ids': [Command.set([env.ref('agentic_smb.group_smb_' + role_name).id])],
                })
                users.append(user)
                keys.append(env['res.users.apikeys'].with_user(user)._generate('smb_control', 'I2 local ' + role_name, datetime.now() + timedelta(days=1)))
            store = env['smb.store'].with_user(admin).create({
                'name': 'I2 합성 실행 검증', 'member_ids': [Command.link(u.id) for u in users],
            })
            parameters = env['ir.config_parameter'].sudo()
            provider_secret = parameters.get_str('agentic_smb.i2_receipt_secret') or secrets.token_hex(32)
            parameters.set_str('agentic_smb.i2_receipt_secret', provider_secret)
            settings = {'url': 'http://127.0.0.1:8069', 'worker_key': keys[0], 'executor_key': keys[1],
                        'provider_secret': provider_secret, 'provider_db': str(state / 'provider.sqlite'),
                        'fixture_store_id': store.id, 'worker_uid': users[0].id, 'executor_uid': users[1].id}
        owned = env['smb.goal'].with_user(admin).env
        setup = owned['smb.agent.deployment']._setup(store, 'I2 ' + args.case, '100000', str(uuid4()))
        deployment = owned['smb.agent.deployment'].search([('public_id', '=', setup['deployment_ref'])])
        delegation = owned['smb.delegation'].search([('public_id', '=', setup['delegation_ref'])])
        if args.sdk:
            deployment._activate({'profile': 'i3-luna-1'}, deployment.revision)
        goal = owned['smb.goal']._start(deployment, delegation, 'i2-' + uuid4().hex, '10000', datetime.utcnow() + timedelta(hours=2), str(uuid4()))
        if args.sdk:
            goal._configure_agent('현재 목표와 위임·예산을 조회하고 허용된 금액의 합성 업무를 한 번 실행한 뒤 저장 결과를 확인해 주세요.',
                                  max_calls=args.model_max_calls, cost_usd=args.model_budget_usd)
        result = {'case': args.case, 'goal_ref': goal.public_id, 'store_ref': store.public_id,
                  'deployment_ref': deployment.public_id, 'delegation_ref': delegation.public_id,
                  'budget_ref': goal.budget_id.public_id, 'snapshot_ref': goal.deployment_snapshot_id.public_id,
                  'runtime_thread_id': goal.runtime_thread_id, 'worker_config': str(path)}
    # Credentials are written only after the provisioning transaction commits.
    path.write_text(json.dumps(settings, indent=2), encoding='utf-8')
    (state / ('fixture-' + args.case + '.json')).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
