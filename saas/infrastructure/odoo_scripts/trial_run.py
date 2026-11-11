# Request one trial run of a delivered workflow of one store, in the name of a manager of that store, or refuse. The run is
# the one that gives a candidate version its evidence: it only exists after this script, and a worker executes it. Every
# check runs before anything is saved, and a refusal saves nothing: it is reported as {"refused": "<code>"} and the
# transaction is rolled back.
from uuid import uuid4

from odoo.addons.agentic_smb.models.control_record import ControlError


class Refused(Exception):
    pass


def refuse(code):
    raise Refused(code)


def request():
    store = env['smb.store'].sudo().search([('public_id', '=', DATA['store_ref'])], limit=1)
    if not store or not store.active:
        refuse('store_not_found')
    # The run belongs to a person, the manager who asks for it. The control plane acts in that name, so the rules of the
    # models (membership, company, the state of the pack) decide exactly as they do on the screen.
    managers = store.member_ids.filtered(lambda user: user.active and store.company_id in user.company_ids
                                         and user.has_group('agentic_smb.group_smb_manager')).sorted('id')
    if not managers:
        refuse('store_has_no_manager')
    if DATA['owner_login']:
        managers = managers.filtered(lambda user: user.login == DATA['owner_login'])
        if not managers:
            refuse('owner_not_manager')
    manager = managers[0]
    scope = {'allowed_company_ids': [store.company_id.id]}
    draft = env['smb.agent.definition'].sudo().search([('store_id', '=', store.id), ('workflow_ref', '=', DATA['workflow'])], limit=1)
    if not draft:
        refuse('workflow_not_installed')
    if not draft.latest_compilation_id:
        refuse('workflow_not_compiled')
    connection = env['smb.provider.connection'].sudo().search([('store_id', '=', store.id), ('public_id', '=', DATA['connection_ref'])], limit=1)
    if not connection:
        refuse('connection_not_found')
    try:
        draft = env['smb.agent.definition'].with_user(manager).with_context(**scope).browse(draft.id)
        version = draft.latest_compilation_id._candidate()
        run = env['smb.pack.run'].with_user(manager).with_context(**scope)._new(
            version, {'connection_ref': connection.public_id, 'business_date': DATA['business_date']}, str(uuid4()))
    except ControlError as error:
        refuse(error.code)
    return {'run_ref': run.sudo().public_id, 'version_ref': version.sudo().public_id, 'owner_login': manager.login}


try:
    result = request()
except Refused as refusal:
    env.cr.rollback()
    result = {'refused': str(refusal)}
else:
    env.cr.commit()
emit(result)
