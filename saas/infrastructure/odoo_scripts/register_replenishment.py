# Register the replenishment of one product of one store: a customer environment that binds the warehouse, the product and the
# supplier, and a monitor that watches it, in the name of a replenishment manager of that store. A supplier of the exact name
# is found, and made only when there is none. Nothing is sent to a supplier here: the first purchase needs the approval flow.
# Every check runs before anything is saved, and a refusal saves nothing: it is reported as {"refused": "<code>"} and the
# transaction is rolled back, including what an earlier step of this script made.
from odoo.addons.agentic_smb.models.control_record import ControlError


class Refused(Exception):
    pass


def refuse(code):
    raise Refused(code)


def register():
    store = env['smb.store'].sudo().search([('public_id', '=', DATA['store_ref'])], limit=1)
    if not store or not store.active:
        refuse('store_not_found')
    # The binding belongs to a person: the replenishment manager who owns it and approves its purchases. The control plane acts
    # in that name, so the rules of the models (membership, company, the shape of the setup) decide exactly as they do on the screen.
    managers = store.member_ids.filtered(lambda user: user.active and store.company_id in user.company_ids
                                         and user.has_group('agentic_smb_replenishment.group_replenishment_manager')).sorted('id')
    if not managers:
        refuse('store_has_no_replenishment_manager')
    if DATA['owner_login']:
        managers = managers.filtered(lambda user: user.login == DATA['owner_login'])
        if not managers:
            refuse('owner_not_manager')
    manager = managers[0]
    worker = env['res.users'].sudo().search([('login', '=', DATA['worker_login']), ('active', '=', True)], limit=1)
    if not worker:
        refuse('monitor_worker_not_found')  # the module refuses a worker that does not belong to the store

    company = store.company_id
    supplier_known = env['res.partner'].sudo().search_count([
        ('name', '=', DATA['supplier_name']), ('supplier_rank', '>', 0), '|', ('company_id', '=', False), ('company_id', '=', company.id)])
    scope = {'allowed_company_ids': [company.id]}
    try:
        environment, created = env['smb.replenishment.environment'].with_user(manager).with_context(**scope)._register_customer(
            store, warehouse_code=DATA['warehouse_code'], product_code=DATA['product_code'], supplier_name=DATA['supplier_name'],
            supplier_email=DATA['supplier_email'], unit_price_minor=DATA['unit_price_minor'], name=DATA['name'],
            deadline_hours=DATA['deadline_hours'])
        monitor, monitor_created = env['smb.replenishment.monitor'].with_user(manager).with_context(**scope)._register_customer_monitor(
            environment, name=DATA['monitor_name'], reorder_point=DATA['reorder_point'], target_qty=DATA['target_qty'],
            budget_minor=DATA['budget_minor'], interval_seconds=DATA['interval_seconds'], max_tasks=DATA['max_tasks'], worker=worker)
    except ControlError as error:
        refuse(error.code)
    counts = env['smb.replenishment.environment'].sudo()._registration_counts(store)
    return {'environment_ref': environment.sudo().public_id, 'monitor_ref': monitor.sudo().public_id, 'environment_created': created,
            'monitor_created': monitor_created, 'supplier_created': created and not supplier_known, 'owner_login': manager.login,
            'environments': counts['environments'], 'monitors': counts['monitors']}


try:
    result = register()
except Refused as refusal:
    env.cr.rollback()
    result = {'refused': str(refusal)}
else:
    env.cr.commit()
emit(result)
