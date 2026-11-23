# Runs inside `odoo-bin shell` of the scratch database (check.py puts PAYLOAD and the shell prelude in front of this file).
# Creates what a store owner would have: an owner (manager) and a clerk (worker) who can sign in with a password, an executor
# without a password, a store, and four pending effect requests that stand for four things the owner does on the screen.
# The runs are finished with an explicit fixture, not a model: the check is about the screens, not about the model.
from uuid import uuid4

from odoo import Command
from odoo.addons.agentic_smb import decision_protocol as protocol
from odoo.addons.agentic_smb.models import pack_compiler

PACK = 'sales.settlement'
POLICY, RECONCILIATION, DRAFT = 'read_settlement_policy', 'read_settlement_reconciliation', 'draft_settlement_note'
company = env.company
parameters = env['ir.config_parameter'].sudo()


def put(key, value):
    record = parameters.search([('key', '=', key)])
    record.write({'value': value}) if record else parameters.create({'key': key, 'value': value})


put('agentic_smb.i2_receipt_secret', DATA['receipt_secret'])
put('agentic_smb.live_effects', '1')
put('agentic_smb.tool_packs', '')


def user(login, group, password=None):
    values = {'name': 'Owner screen check ' + login, 'login': login, 'company_id': company.id, 'company_ids': [Command.set([company.id])],
              'group_ids': [Command.set([env.ref('base.group_user').id, env.ref(group).id])]}
    if password:
        values['password'] = password
    return env['res.users'].with_context(no_reset_password=True).create(values)


owner = user(DATA['owner_login'], 'agentic_smb.group_smb_manager', DATA['owner_password'])
clerk = user(DATA['clerk_login'], 'agentic_smb.group_smb_worker', DATA['clerk_password'])
executor = user(DATA['executor_login'], 'agentic_smb.group_smb_executor')
store = env['smb.store'].with_user(owner).with_context(allowed_company_ids=[company.id]).create(
    {'name': 'Owner screen store', 'member_ids': [Command.link(clerk.id), Command.link(executor.id)]})
owner_env = env['smb.agent.definition'].with_user(owner).env
draft = owner_env['smb.agent.definition']._new(store, 'Settlement owner screen', pack_compiler.template(PACK), str(uuid4()))
report = draft._compile()
if not report.valid:
    raise RuntimeError('the settlement definition did not compile: %s' % report.errors)
version = report._candidate()


def note(facts):
    reconciliation, policy = facts[RECONCILIATION], facts[POLICY]
    totals = reconciliation['source_expected']
    return {'verdict': 'matched' if reconciliation['is_match'] else 'needs_review', 'summary': '합성 POS 대조 결과를 요약했습니다.',
            'difference_codes': list(reconciliation['difference_codes']), 'captured_minor': totals['captured_minor'],
            'refunded_minor': totals['refunded_minor'], 'net_minor': totals['net_minor'],
            'evidence_refs': [policy['evidence_ref'], reconciliation['evidence_ref']]}


def finish_fixture(version, scenario, kind):
    connection = env['smb.connector.connection'].with_user(owner).with_context(allowed_company_ids=[company.id]).create(
        {'name': 'Owner screen POS ' + scenario, 'store_id': store.id, 'external_store_id': uuid4().hex})
    env['smb.synthetic.pos.scenario'].with_user(owner).create({'connection_id': connection.id, 'scenario': scenario}).action_run()
    run = owner_env['smb.pack.run']._new(version, {'connection_ref': connection.public_id}, str(uuid4())).with_user(clerk)
    run._begin(kind, {'sdk': 'fixture', protocol.SDK_KEY: protocol.CURRENT}, str(uuid4()))
    facts = {key: run._read_tool(key, str(uuid4())) for key in (POLICY, RECONCILIATION)}
    call = run._reserve(str(uuid4()))
    run._log('model.input', {'call_ref': call.public_id, 'messages': [[{'role': 'human', 'content': 'Explicit fixture, not a model.'}]]}, str(uuid4()))
    call.with_user(clerk)._settle(200, 80, 'fixture-' + uuid4().hex)
    decision = note(facts)
    output = {'call_ref': call.public_id, 'response_id': call.provider_response_id, 'input_tokens': 200, 'output_tokens': 80}
    if run.decision_protocol == protocol.CURRENT:
        decision = {'summary': decision['summary']}
        output['message'] = {'role': 'ai', 'tool_calls': [{'name': 'PackDecision', 'args': decision}]}
    run._log('model.output', output, str(uuid4()))
    saved = run._draft(DRAFT, decision, str(uuid4()))
    result = {'verified': True, 'run_ref': run.public_id, 'draft_ref': saved.public_id, 'facts_hash': run.facts_hash, 'evaluation': run._evaluate()}
    run._finish('verified', result)
    return saved


def pending_effect(scenario):
    saved = finish_fixture(version, scenario, 'stub')
    effect = env['smb.pack.effect'].sudo().search([('draft_id', '=', saved.id)])
    if len(effect) != 1 or effect.status != 'pending':
        raise RuntimeError('no pending effect request for %s' % scenario)
    return effect.public_id


finish_fixture(version, next(iter(DATA['effects'].values())), 'real')
version = report._publish()
refs = {name: pending_effect(scenario) for name, scenario in DATA['effects'].items()}
env.cr.commit()
emit({'store_ref': store.public_id, 'refs': refs})
