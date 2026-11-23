# Runs inside `odoo-bin shell` of the scratch database (the e2e script puts PAYLOAD and the shell prelude in front of this file).
# Creates what a store owner would have: a manager, a worker and an executor with service keys, a store that has the worker and
# the executor as members, one synthetic POS connection per requested scenario, one compiled sales and settlement agent and one
# pending run per connection. It also writes the receipt secret and turns live effects on, the way an operator would.
from datetime import datetime, timedelta
from uuid import uuid4

from odoo import Command
from odoo.addons.agentic_smb.models import pack_compiler

PACK = 'sales.settlement'
company = env.company
parameters = env['ir.config_parameter'].sudo()

if DATA.get('publish'):
    manager = env['res.users'].browse(DATA['manager_id'])
    e = env['smb.agent.compilation'].with_user(manager).env
    version = e['smb.agent.compilation'].search([('public_id', '=', DATA['compilation_ref'])], limit=1)._publish()
    runs = [e['smb.pack.run']._new(version, {'connection_ref': item['connection_ref']}, str(uuid4())) for item in DATA['runs']]
    env.cr.commit()
    emit({'version_ref': version.public_id, 'runs': [run.public_id for run in runs]})
    raise SystemExit(0)


def put(key, value):
    record = parameters.search([('key', '=', key)])
    record.write({'value': value}) if record else parameters.create({'key': key, 'value': value})


put('agentic_smb.i2_receipt_secret', DATA['receipt_secret'])
put('agentic_smb.live_effects', '1')
put('agentic_smb.tool_packs', '')


def user(login, group):
    group_ids = [env.ref('base.group_user').id, env.ref(group).id]
    return env['res.users'].with_context(no_reset_password=True).create({
        'name': 'Live effects ' + login, 'login': login, 'company_id': company.id,
        'company_ids': [Command.set([company.id])], 'group_ids': [Command.set(group_ids)]})


manager = user('p5_manager', 'agentic_smb.group_smb_manager')
worker = user('p5_worker', 'agentic_smb.group_smb_worker')
executor = user('p5_executor', 'agentic_smb.group_smb_executor')
store = env['smb.store'].with_user(manager).with_context(allowed_company_ids=[company.id]).create(
    {'name': 'Live effects store', 'member_ids': [Command.link(worker.id), Command.link(executor.id)]})


def connection(scenario):
    created = env['smb.connector.connection'].with_user(manager).with_context(allowed_company_ids=[company.id]).create(
        {'name': 'Live effects POS ' + scenario, 'store_id': store.id, 'external_store_id': uuid4().hex})
    env['smb.synthetic.pos.scenario'].with_user(manager).create({'connection_id': created.id, 'scenario': scenario}).action_run()
    return created


connections = [connection(scenario) for scenario in DATA['scenarios']]
manager_env = env['smb.agent.definition'].with_user(manager).env
draft = manager_env['smb.agent.definition']._new(store, 'Settlement live effects', pack_compiler.template(PACK), str(uuid4()))
report = draft._compile()
if not report.valid:
    raise RuntimeError('the settlement definition did not compile: %s' % report.errors)
version = report._candidate()
trial = manager_env['smb.pack.run']._new(version, {'connection_ref': connections[0].public_id}, str(uuid4()))
expiry = datetime.now() + timedelta(days=1)
keys = {name: record.env['res.users.apikeys'].with_user(record)._generate('smb_control', 'live effects ' + name, expiry)
        for name, record in (('manager', manager), ('worker', worker), ('executor', executor))}
env.cr.commit()
emit({'store_ref': store.public_id, 'compilation_ref': report.public_id, 'keys': keys, 'manager_id': manager.id,
      'trial_ref': trial.public_id, 'runs': [{'connection_ref': item.public_id, 'scenario': scenario}
                                          for item, scenario in zip(connections, DATA['scenarios'])]})
