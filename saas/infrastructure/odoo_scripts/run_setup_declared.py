from odoo.addons.agentic_smb.api.registries import bundles_for

steps = {name: step for bundle in bundles_for(env) for name, step in bundle.setup.items()}
unknown = [name for name in DATA['steps'] if name not in steps]
if unknown:
    raise RuntimeError('unknown setup steps: %s' % unknown)
result = {name: steps[name].run(env) for name in DATA['steps']}
env.cr.commit()
emit({'steps': result})
