# Runs inside `odoo-bin shell` of the customer database (e2e_delivery_rehearsal.py puts PAYLOAD and the shell prelude in front).
# It does what the store manager does on the store screen, in the manager's name:
#   members   put the service accounts of the customer environment among the members of a store, or take them out
OWNER = 'e2e_store_manager'
SERVICES = ('svc_control_worker', 'svc_operations_worker')

ACTION = DATA['action']
if ACTION == 'members':
    owner = env['res.users'].search([('login', '=', OWNER)])
    store = env['smb.store'].with_user(owner).with_context(allowed_company_ids=owner.company_ids.ids).search([('public_id', '=', DATA['store_ref'])])
    services = env['res.users'].search([('login', 'in', SERVICES)])
    if len(store) != 1 or len(services) != len(SERVICES):
        raise RuntimeError('the store or the service accounts are missing')
    change = Command.link if DATA['joined'] else Command.unlink
    store.write({'member_ids': [change(user.id) for user in services]})
    result = {'store_ref': store.public_id, 'name': store.name, 'members': sorted(store.sudo().member_ids.mapped('login'))}
else:
    raise RuntimeError('unknown action')
env.cr.commit()
emit({'action': ACTION, 'result': result})
