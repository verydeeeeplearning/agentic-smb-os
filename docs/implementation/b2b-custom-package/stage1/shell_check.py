# Runs inside `odoo-bin shell` of the customer database (e2e_package.py puts PAYLOAD and the shell prelude in front of this file).
# Read-only: it says which of the named tool packs the database may run, and whether the definition template of each pack
# named under `compile` compiles with exactly the packs that are on. Nothing is committed.
# Only packs that run on the generic pack runtime have such a template (pos.sales has, inventory.replenishment has its own
# runtime), so a pack is asked to compile only when the caller names it.
from odoo.addons.agentic_smb.models import pack_compiler
from odoo.addons.agentic_smb.models.control_record import ControlError
from odoo.addons.agentic_smb.models.tool_pack import enabled_packs, entitled_packs, require_pack

state = {}
for pack_id in DATA['packs']:
    try:
        require_pack(env, pack_id)
        state[pack_id] = 'on'
    except ControlError as error:
        state[pack_id] = error.code
packs = enabled_packs(env)
compiled = {}
for pack_id in DATA['compile']:
    try:
        definition = pack_compiler.template(pack_id, packs)
        asset = pack_compiler.bundle(definition, packs)
        compiled[pack_id] = {'ok': True, 'nodes': len(definition['nodes']), 'asset_keys': sorted(asset)[:6]}
    except ControlError as error:
        compiled[pack_id] = {'ok': False, 'code': error.code}
emit({'entitled': entitled_packs(env), 'state': state, 'compiled': compiled})
