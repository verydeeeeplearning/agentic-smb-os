# Runs inside `odoo-bin shell` (the adapter puts `PAYLOAD`, a JSON string, in front of this file).
# `env` is the superuser environment of the tenant database. Scripts must commit explicitly: the shell rolls back.
import json
from datetime import datetime

from odoo import Command, fields  # noqa: F401 - shared by the appended commands

DATA = json.loads(PAYLOAD)


def emit(result):
    print('SAAS_RESULT:' + json.dumps(result))



def service_user(env, role):
    """The account of one Agent role: no password (API key only) and exactly the groups of the role."""
    users = env['res.users'].with_context(active_test=False)
    user = users.search([('login', '=', role['login'])], limit=1)
    groups = [env.ref(xmlid) for xmlid in role['groups']]
    prefix = '자동 실행 계정: '
    # Provisioning can clone an existing template whose groups still have their previous labels.
    titles = {'control_worker': '실행 제어', 'effect_executor': '승인된 전송', 'release_executor': '구성 적용',
              'operations_worker': '운영 조회', 'replenishment_worker': '재고 보충'}
    fallback = prefix + titles.get(role['name'], role['name'])
    name = next((group.name for group in groups if group.name.startswith(prefix)), fallback)
    values = {'name': name, 'group_ids': [Command.set([group.id for group in groups])]}
    if user:
        user.write(dict(values, active=True))
    else:
        user = users.with_context(no_reset_password=True).create(dict(values, login=role['login']))
    if role.get('scope') == 'smb_build':
        env['smb.store'].sudo().search([('company_id', 'in', user.company_ids.ids)]).write({'member_ids': [Command.link(user.id)]})
    return user


def issue_keys(env, roles, expires_at):
    """Replace the key of every role by a new one that is valid until `expires_at` (UTC, 'YYYY-MM-DD HH:MM:SS')."""
    expires = datetime.strptime(expires_at, '%Y-%m-%d %H:%M:%S')
    keys = {}
    for role in roles:
        user = service_user(env, role)
        env.cr.execute('DELETE FROM res_users_apikeys WHERE user_id = %s AND scope = %s', [user.id, role['scope']])
        # With sudo() the key may last longer than the one day Odoo allows an ordinary user.
        key = env['res.users.apikeys'].with_user(user).sudo()._generate(role['scope'], 'saas service key', expires)
        if env['res.users.apikeys']._check_credentials(scope=role['scope'], key=key) != user.id:
            raise RuntimeError('the new key of role %s does not authenticate' % role['name'])
        keys[role['name']] = key
    env.transaction.invalidate_ormcache()
    return keys
