# Read-only inspection of the access of a tenant, for integration tests and health checks. Changes nothing.
from odoo.exceptions import AccessDenied

result = {'keys': {}, 'accounts': {}, 'identity': {}}
apikeys = env['res.users.apikeys']
for item in DATA.get('keys', []):
    user_id = apikeys._check_credentials(scope=item['scope'], key=item['key'])
    result['keys'][item['name']] = env['res.users'].browse(user_id).login if user_id else None
users = env['res.users'].with_context(active_test=False)
for login in DATA.get('logins', []):
    user = users.search([('login', '=', login)], limit=1)
    xmlids = sorted(xmlid for xmlid in user.all_group_ids.get_external_id().values() if xmlid)
    result['accounts'][login] = {'exists': bool(user), 'active': user.active, 'groups': xmlids,
                                 'has_password': bool(user.sudo().password)}
if DATA.get('admin_password') is not None:
    admin = env.ref('base.user_admin')
    try:
        # _check_credentials validates the user of the environment, not the record it is called on.
        admin.with_user(admin)._check_credentials(
            {'type': 'password', 'login': 'admin', 'password': DATA['admin_password']}, {'interactive': False})
        result['admin_password_accepted'] = True
    except AccessDenied:
        result['admin_password_accepted'] = False
parameters = env['ir.config_parameter'].sudo()
result['identity'] = {key: parameters.get_str(key, '') for key in ('database.secret', 'database.uuid')}
result['tool_packs'] = parameters.get_str('agentic_smb.tool_packs', '')
result['locked_menus'] = json.loads(parameters.get_str('saas.locked_menus', '') or '{}')
result['inactive_menu_ids'] = sorted(env['ir.ui.menu'].with_context(active_test=False).search([('active', '=', False)]).ids)
emit(result)
