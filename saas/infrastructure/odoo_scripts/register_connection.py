# Register the provider connection of one store, in the name of a manager of that store, or find the one that is there.
# The connection holds the name under which the control plane keeps the provider keys (`credential_ref`); the keys
# themselves never come here. Every check runs before anything is saved, and a refusal saves nothing: it is reported
# as {"refused": "<code>"} and the transaction is rolled back.
from uuid import uuid4

from odoo.addons.agentic_smb.models.control_record import ControlError


class Refused(Exception):
    pass


def refuse(code):
    raise Refused(code)


def register():
    store = env['smb.store'].sudo().search([('public_id', '=', DATA['store_ref'])], limit=1)
    if not store or not store.active:
        refuse('store_not_found')
    # The connection belongs to a person: the manager who receives its alerts. The control plane acts in that name, so
    # the rules of the connection model (membership, company, provider state) decide exactly as they do on the screen.
    managers = store.member_ids.filtered(lambda user: user.active and store.company_id in user.company_ids
                                         and user.has_group('agentic_smb.group_smb_manager')).sorted('id')
    if not managers:
        refuse('store_has_no_manager')
    if DATA['owner_login']:
        managers = managers.filtered(lambda user: user.login == DATA['owner_login'])
        if not managers:
            refuse('owner_not_manager')
    manager = managers[0]
    connections = env['smb.provider.connection'].with_user(manager).with_context(allowed_company_ids=[store.company_id.id])
    policy = DATA['fulfilment']
    has_policy = 'pos_fulfilment' in connections._fields  # the field of the POS sales module
    if policy != 'immediate' and not has_policy:
        refuse('fulfilment_not_supported')

    known = connections.sudo().search([('store_id', '=', store.id), ('provider', '=', DATA['provider']),
                                       ('merchant_ref', '=', DATA['merchant_ref'])], order='id')
    same = known.filtered(lambda found: found.mode == DATA['mode'] and found.credential_ref == DATA['credential_ref'])
    if known and not same:
        # Two connections of one provider store would collect every order twice. The one that is there has to be
        # retired by its owner before another reference takes its place.
        refuse('connection_exists_with_other_reference')
    if connections.sudo().search([('credential_ref', '=', DATA['credential_ref'])]) - same:
        # The name of the keys says the provider and its store, and the control plane stores the keys under it once this
        # script accepted. Another connection under that name (the same provider store in a second store of the
        # customer) would have its keys replaced, and every order of that provider store would be collected twice.
        refuse('credential_reference_in_use')
    try:
        if same:
            record, created = connections.browse(same[0].id), False
        else:
            record, created = connections._new(store, DATA['name'], DATA['merchant_ref'], DATA['mode'], DATA['credential_ref'],
                                               str(uuid4()), DATA['provider']), True
        if has_policy and record.sudo().pos_fulfilment != policy:
            record._set_pos_fulfilment(policy, str(uuid4()))
    except ControlError as error:
        refuse(error.code)
    return {'connection_ref': record.sudo().public_id, 'created': created, 'owner_login': record.sudo().owner_id.login}


try:
    result = register()
except Refused as refusal:
    env.cr.rollback()
    result = {'refused': str(refusal)}
else:
    env.cr.commit()
emit(result)
