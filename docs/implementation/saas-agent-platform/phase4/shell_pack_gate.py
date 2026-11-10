# Runs inside `odoo-bin shell` of one tenant database. For each requested state of the setting agentic_smb.tool_packs it tries
# what a store owner or a worker would try, and reports which attempts the database accepted and which it refused. Every
# attempt runs in a savepoint that is rolled back, so nothing is created. The setting is put back at the end.
from uuid import uuid4

from odoo.addons.agentic_smb.models import pack_compiler
from odoo.addons.agentic_smb.models.control_record import ControlError
from odoo.addons.agentic_smb.models.tool_pack import PACKS_SETTING, enabled_packs, require_pack

PACK = 'sales.settlement'
PACKS = ('core.synthetic', 'inventory.replenishment', 'sales.settlement')
parameters = env['ir.config_parameter'].sudo()
original = parameters.get_str(PACKS_SETTING, '')
manager = env['res.users'].search([('login', '=', 'pack_evidence_manager')], limit=1)
store = env['smb.store'].with_user(manager).search([('name', '=', 'Pack evidence store')], limit=1)
manager_env = env['smb.agent.definition'].with_user(manager).env
version = manager_env['smb.agent.version'].search([('public_id', '=', DATA['version_ref'])], limit=1)
finished = manager_env['smb.pack.run'].search([('public_id', '=', DATA['finished_run_ref'])], limit=1)


class Undo(Exception):
    pass


def attempt(action):
    """'accepted' when the database allowed it, else the code of the refusal. Nothing is kept."""
    try:
        with env.cr.savepoint():
            action()
            raise Undo()
    except Undo:
        return 'accepted'
    except ControlError as error:
        return error.code


def compile_sales():
    draft = manager_env['smb.agent.definition']._new(store, 'Gate ' + uuid4().hex[:6], pack_compiler.template(PACK), str(uuid4()))
    report = draft._compile()
    if not report.valid:  # a refused compile is a report, not an exception
        raise ControlError(report.errors[0]['code'] if report.errors else 'compile_invalid', 422)


def new_run():
    manager_env['smb.pack.run']._new(version, {'connection_ref': DATA['connection_ref']}, str(uuid4()))


def observe():
    try:
        enabled = enabled_packs(env)
    except ControlError as error:
        return {'setting_error': error.code, 'compile': attempt(compile_sales), 'new_run': attempt(new_run)}
    return {'enabled': [pack for pack in PACKS if enabled.has(pack)], 'compile': attempt(compile_sales), 'new_run': attempt(new_run),
            'require_inventory': attempt(lambda: require_pack(env, 'inventory.replenishment')),
            'require_core': attempt(lambda: require_pack(env, 'core.synthetic')),
            'finished_run_status': finished._as_payload()['status'], 'version_still_there': bool(version.exists())}


report = {}
for state in DATA['states']:
    if state['text'] is not None:
        parameters.set_str(PACKS_SETTING, state['text'])
    report[state['label']] = observe()
if original:
    parameters.set_str(PACKS_SETTING, original)
else:
    parameters.search([('key', '=', PACKS_SETTING)]).unlink()
env.cr.commit()
emit({'original': original, 'states': report, 'setting_now': parameters.get_str(PACKS_SETTING, '')})
