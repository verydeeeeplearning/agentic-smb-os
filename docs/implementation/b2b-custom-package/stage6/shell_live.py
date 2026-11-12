# Runs inside `odoo-bin shell` of the customer database (e2e_live_connection.py puts PAYLOAD and the shell prelude in front).
# It does what the store manager does on the screens, in the manager's name:
#   setup     the first manager signs up and creates the store with the two service accounts as members
#   connect   the manager registers a connection of the store. With `verified` the provider is first marked as verified against
#             a real account in THIS process only (the entry file of the product is not touched), so that Odoo accepts a connection
#             that reads a real store; every other process still reads the entry as it ships.
from uuid import uuid4

ACTION = DATA['action']
OWNER = 'e2e_store_manager'
SERVICES = ('svc_control_worker', 'svc_operations_worker')


def as_owner(model):
    owner = env['res.users'].search([('login', '=', OWNER)])
    return env[model].with_user(owner).with_context(allowed_company_ids=owner.company_ids.ids)


if ACTION == 'setup':
    company = env.ref('base.main_company')
    services = env['res.users'].search([('login', 'in', SERVICES)])
    if len(services) != len(SERVICES):
        raise RuntimeError('the service accounts of the package are missing: %s' % services.mapped('login'))
    env['res.users'].with_context(no_reset_password=True).create({
        'name': 'Store manager', 'login': OWNER, 'password': DATA['owner_password'], 'company_id': company.id,
        'company_ids': [Command.set([company.id])],
        'group_ids': [Command.set([env.ref('base.group_user').id, env.ref('agentic_smb.group_smb_manager').id])]})
    store = as_owner('smb.store').create({'name': DATA['store_name'], 'member_ids': [Command.link(user.id) for user in services]})
    result = {'store_ref': store.public_id, 'store_name': store.name, 'members': sorted(store.sudo().member_ids.mapped('login'))}
elif ACTION == 'connect':
    if DATA['verified']:
        from odoo.addons.agentic_smb.provider_registry import REGISTRY, Provider
        entry = REGISTRY.require(DATA['provider']).to_dict()
        for capability in ('orders', 'catalog'):
            entry['capabilities'][capability]['state'] = 'available'
        REGISTRY.unregister(DATA['provider'])
        REGISTRY.register(Provider.from_dict(entry))
    store = as_owner('smb.store').search([('public_id', '=', DATA['store_ref'])])
    connection = as_owner('smb.provider.connection')._new(store, DATA['name'], DATA['merchant'], DATA['mode'], DATA['credential_ref'],
                                                          str(uuid4()), DATA['provider'])
    result = {'connection_ref': connection.public_id, 'mode': connection.sudo().mode, 'credential_ref': connection.sudo().credential_ref}
else:
    raise RuntimeError('unknown action')
env.cr.commit()
emit({'action': ACTION, 'result': result})
