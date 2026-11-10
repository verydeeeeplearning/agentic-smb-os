# Runs inside `odoo-bin shell` of one tenant database (the e2e script puts PAYLOAD and the shell prelude in front of this file).
# Creates what a store owner would have: a manager, a store whose members include the service account of the worker, two POS
# connections with a synthetic scenario each, one compiled sales and settlement agent, and one pending run per connection.
from uuid import uuid4

from odoo import Command
from odoo.addons.agentic_smb.models import pack_compiler

PACK = 'sales.settlement'
company = env.company
group_ids = [env.ref('base.group_user').id, env.ref('agentic_smb.group_smb_manager').id]
manager = env['res.users'].with_context(no_reset_password=True).create({
    'name': 'Pack evidence manager', 'login': 'pack_evidence_manager', 'company_id': company.id,
    'company_ids': [Command.set([company.id])], 'group_ids': [Command.set(group_ids)]})
worker = env['res.users'].with_context(active_test=False).search([('login', '=', DATA['worker_login'])], limit=1)
if not worker:
    raise RuntimeError('the service account of the worker does not exist')
store = env['smb.store'].with_user(manager).with_context(allowed_company_ids=[company.id]).create(
    {'name': 'Pack evidence store', 'member_ids': [Command.link(worker.id)]})


def connection(scenario):
    created = env['smb.connector.connection'].with_user(manager).with_context(allowed_company_ids=[company.id]).create(
        {'name': 'Pack evidence POS ' + scenario, 'store_id': store.id, 'external_store_id': uuid4().hex})
    env['smb.synthetic.pos.scenario'].with_user(manager).create({'connection_id': created.id, 'scenario': scenario}).action_run()
    return created


connections = [connection(scenario) for scenario in DATA['scenarios']]
manager_env = env['smb.agent.definition'].with_user(manager).env
draft = manager_env['smb.agent.definition']._new(store, 'Settlement evidence', pack_compiler.template(PACK), str(uuid4()))
report = draft._compile()
if not report.valid:
    raise RuntimeError('the settlement definition did not compile: %s' % report.errors)
version = report._candidate()
runs = [manager_env['smb.pack.run']._new(version, {'connection_ref': item.public_id}, str(uuid4())) for item in connections]
env.cr.commit()
emit({'version_ref': version.public_id, 'runs': [{'run_ref': run.public_id, 'status': run.status, 'connection_ref': item.public_id}
                                                  for run, item in zip(runs, connections)],
      'artifact_hash': version.artifact_hash, 'compiler_version': version.definition.get('compiler_version')})
