# Runs inside `odoo-bin shell` (the adapter puts `PAYLOAD`, a JSON string, in front of this file).
# `env` is the superuser environment of the tenant database. Scripts must commit explicitly: the shell rolls back.
import json
from datetime import datetime

from odoo import Command, fields

DATA = json.loads(PAYLOAD)


def emit(result):
    print('SAAS_RESULT:' + json.dumps(result))


def service_user(env, role):
    """The account of one Agent role: no password (API key only) and exactly the groups of the role."""
    users = env['res.users'].with_context(active_test=False)
    user = users.search([('login', '=', role['login'])], limit=1)
    groups = [env.ref(xmlid).id for xmlid in role['groups']]
    if user:
        user.write({'active': True, 'group_ids': [Command.set(groups)]})
        return user
    return users.with_context(no_reset_password=True).create({
        'name': 'Service account ' + role['name'], 'login': role['login'], 'group_ids': [Command.set(groups)]})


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
