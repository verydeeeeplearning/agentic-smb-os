"""The second tool pack, sales and settlement, through the generic pack compiler and the generic pack runtime.

The model is a stub: these tests write the trace and the usage a model call would leave, and never call a provider.
The pack reads the reconciliation of the synthetic POS and drafts a note; nothing is posted, paid or sent."""

import copy
from datetime import datetime, timedelta
from unittest.mock import patch
from uuid import uuid4

from odoo import Command, models
from odoo.addons.base.tests.common import BaseCommon
from odoo.exceptions import AccessError
from odoo.tests import new_test_user, tagged

from odoo.addons.agentic_smb import decision_protocol as protocol
from odoo.addons.agentic_smb import tool_pack_contract as contract
from odoo.addons.agentic_smb.models import pack_compiler
from odoo.addons.agentic_smb.models.control_record import ControlError
from odoo.addons.agentic_smb.tests.http_case import SmbHttpCase
from odoo.addons.agentic_smb.tests.pack_settings import set_tool_packs

PACK = 'sales.settlement'
POLICY, RECONCILIATION, DRAFT = 'read_settlement_policy', 'read_settlement_reconciliation', 'draft_settlement_note'
SCENARIOS = ('duplicate', 'partial_refund', 'refund_first', 'full_refund')


def assign_pack_accounting(env, user, store):
    roles = env['smb.role.assignment'].sudo()
    functions = env['smb.job.function'].sudo().search([('key', 'in', ['site_manager', 'accounting'])])
    template = env['smb.role.template'].sudo().create({'name': 'Pack accounting fixture', 'scope': 'sites',
        'company_id': store.company_id.id, 'function_ids': [Command.set(functions.ids)]})
    return roles._assignment(store.company_id, user, template, store)


class PackFixture(BaseCommon):
    _test_user_groups = ('agentic_smb.group_smb_manager',)

    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(type(self.env['smb.pack.run']), '_new_decision_protocol', return_value=protocol.LEGACY))

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        users = {'manager': 'manager', 'other_manager': 'manager', 'worker': 'worker', 'outsider': 'worker'}
        for name, group in users.items():
            setattr(cls, name, new_test_user(cls.env, login='pack_' + name, groups='agentic_smb.group_smb_' + group, company_id=cls.company.id))
        context = {'allowed_company_ids': [cls.company.id]}
        cls.store = cls.env['smb.store'].with_user(cls.manager).with_context(**context).create(
            {'name': 'Pack store', 'member_ids': [Command.link(cls.worker.id)]})
        cls.other_store = cls.env['smb.store'].with_user(cls.other_manager).with_context(**context).create({'name': 'Other pack store'})
        assign_pack_accounting(cls.env, cls.manager, cls.store)
        assign_pack_accounting(cls.env, cls.other_manager, cls.other_store)
        set_tool_packs(cls.env, None)

    def env_for(self, user=None):
        return self.env['smb.agent.definition'].with_user(user or self.manager).env

    def connection(self, scenario=None, store=None):
        store = store or self.store
        owner = self.other_manager if store == self.other_store else self.manager
        connection = self.env['smb.connector.connection'].with_user(owner).with_context(allowed_company_ids=[self.company.id]).create(
            {'name': 'Pack POS ' + uuid4().hex[:6], 'store_id': store.id, 'external_store_id': uuid4().hex})
        if scenario:
            self.env['smb.synthetic.pos.scenario'].with_user(owner).create({'connection_id': connection.id, 'scenario': scenario}).action_run()
        return connection

    def job(self, connection):
        return self.env['smb.reconcile.job'].sudo().search([('connection_id', '=', connection.id)], order='id desc', limit=1)

    def definition(self, **changes):
        value = pack_compiler.template(PACK)
        value.update(changes)
        return value

    def candidate(self, definition=None):
        draft = self.env_for()['smb.agent.definition']._new(self.store, 'Settlement ' + uuid4().hex[:6], definition or self.definition(), str(uuid4()))
        report = draft._compile()
        self.assertTrue(report.valid, report.errors)
        return draft, report, report._candidate()

    def new_run(self, connection, version=None, key=None):
        version = version or self.candidate()[2]
        return self.env_for()['smb.pack.run']._new(version, {'connection_ref': connection.public_id}, key or str(uuid4()))

    def started(self, scenario='partial_refund'):
        connection = self.connection(scenario)
        run = self.new_run(connection).with_user(self.worker)
        run._begin('stub', {'sdk': 'fixture'}, str(uuid4()))
        return connection, run

    def read_both(self, run):
        return {key: run._read_tool(key, str(uuid4())) for key in (POLICY, RECONCILIATION)}

    def model_call(self, run, input_tokens=200, output_tokens=80, *, decision=None):
        call = run._reserve(str(uuid4()))
        run._log('model.input', {'call_ref': call.public_id, 'messages': [[{'role': 'human', 'content': 'Explicit unit fixture, not a model.'}]]}, str(uuid4()))
        call.with_user(self.worker)._settle(input_tokens, output_tokens, 'unit-fixture-' + uuid4().hex)
        payload = {'call_ref': call.public_id, 'response_id': call.provider_response_id,
                   'input_tokens': input_tokens, 'output_tokens': output_tokens}
        if decision is not None:
            payload['message'] = {'tool_calls': [{'name': 'PackDecision', 'args': decision}]}
        run._log('model.output', payload, str(uuid4()))
        return call

    def note(self, facts, **changes):
        reconciliation, policy = facts[RECONCILIATION], facts[POLICY]
        totals = reconciliation['source_expected']
        value = {'verdict': 'matched' if reconciliation['is_match'] else 'needs_review', 'summary': '합성 POS 대조 결과를 요약했습니다.',
                 'difference_codes': list(reconciliation['difference_codes']), 'captured_minor': totals['captured_minor'],
                 'refunded_minor': totals['refunded_minor'], 'net_minor': totals['net_minor'],
                 'evidence_refs': [policy['evidence_ref'], reconciliation['evidence_ref']]}
        value.update(changes)
        return value

    def finished(self, scenario='partial_refund'):
        connection, run = self.started(scenario)
        facts = self.read_both(run)
        self.model_call(run)
        draft = run._draft(DRAFT, self.note(facts), str(uuid4()))
        evaluation = run._evaluate()
        result = {'verified': True, 'run_ref': run.public_id, 'draft_ref': draft.public_id, 'facts_hash': run.facts_hash, 'evaluation': evaluation}
        return connection, run, facts, draft, run._finish('verified', result)


class PackCompilerTest(BaseCommon):
    def refused(self, definition, code, packs=None, status=422):
        with self.assertRaises(ControlError) as caught:
            pack_compiler.compile_definition(definition, packs)
        self.assertEqual((caught.exception.code, caught.exception.status), (code, status))

    def test_the_template_names_the_tools_the_pack_declares(self):
        declared = contract.REGISTRY.get(PACK)
        definition = pack_compiler.template(PACK)
        self.assertEqual((definition['schema_version'], definition['pack_id']), (6, PACK))
        self.assertEqual([node['kind'] for node in definition['nodes']], ['start', 'read', 'read', 'agent', 'action', 'verify', 'end'])
        reads = [node['config']['tool_key'] for node in definition['nodes'] if node['kind'] == 'read']
        self.assertEqual(sorted(reads), sorted(declared.read_tool_keys))
        self.assertEqual(next(n for n in definition['nodes'] if n['kind'] == 'action')['config'], {'tool_key': DRAFT})

    def test_the_template_compiles_and_the_hash_does_not_depend_on_the_order_of_keys(self):
        normalized, digest = pack_compiler.compile_definition(pack_compiler.template(PACK))
        again = pack_compiler.compile_definition(copy.deepcopy(pack_compiler.template(PACK)))[1]
        self.assertEqual(digest, again)
        self.assertEqual(normalized['schema_version'], 6)
        self.assertEqual([edge['port'] for edge in normalized['edges']], ['next', 'success', 'success', 'proposed', 'result', 'checked'])

    def test_a_pack_that_does_not_run_on_the_generic_runtime_is_refused(self):
        definition = pack_compiler.template(PACK)
        for pack_id in ('core.synthetic', 'inventory.replenishment'):
            if contract.REGISTRY.get(pack_id):
                self.refused(dict(definition, pack_id=pack_id), 'pack_runtime_unsupported')

    def test_an_unknown_pack_or_one_that_is_off_is_refused_with_403(self):
        definition = pack_compiler.template(PACK)
        self.refused(dict(definition, pack_id='demo.ghost'), 'tool_pack_not_enabled', status=403)
        self.refused(definition, 'tool_pack_not_enabled', contract.EnabledPacks.of([]), status=403)

    def test_tools_and_evaluators_of_other_packs_or_nowhere_are_refused(self):
        for kind, key, value in (('action', 'tool_key', 'synthetic.spend'), ('action', 'tool_key', 'apply_other'),
                                 ('verify', 'evaluator', 'spend_with_citation@1'), ('verify', 'evaluator', 'other@1'),
                                 ('read', 'tool_key', 'read_goal')):
            with self.subTest(kind=kind, value=value):
                definition = pack_compiler.template(PACK)
                next(node for node in definition['nodes'] if node['kind'] == kind)['config'] = {key: value}
                self.refused(definition, 'pack_node_config' if kind != 'read' else 'pack_node_config')

    def test_every_read_tool_of_the_pack_is_needed_exactly_once(self):
        definition = pack_compiler.template(PACK)
        reads = [n for n in definition['nodes'] if n['kind'] == 'read']
        duplicate = copy.deepcopy(definition)
        next(n for n in duplicate['nodes'] if n['id'] == reads[1]['id'])['config'] = dict(reads[0]['config'])
        self.refused(duplicate, 'pack_reads_required')
        fewer = copy.deepcopy(definition)
        fewer['nodes'] = [n for n in fewer['nodes'] if n['id'] != reads[1]['id']]
        fewer['edges'] = [e for e in fewer['edges'] if reads[1]['id'] not in (e['from'], e['to'])]
        fewer['edges'].append({'from': reads[0]['id'], 'port': 'success', 'to': next(n['id'] for n in fewer['nodes'] if n['kind'] == 'agent')})
        self.refused(fewer, 'pack_nodes_invalid')

    def test_the_flow_must_be_one_line_in_the_fixed_order(self):
        definition = pack_compiler.template(PACK)
        by_kind = {n['kind']: n['id'] for n in definition['nodes'] if n['kind'] != 'read'}
        branch = copy.deepcopy(definition)
        branch['edges'][3] = {'from': by_kind['start'], 'port': 'next', 'to': by_kind['end']}
        self.refused(branch, 'pack_branch_not_supported')
        swapped = copy.deepcopy(definition)
        ids = {n['kind']: n for n in swapped['nodes']}
        ids['action']['kind'], ids['verify']['kind'] = 'verify', 'action'
        ids['action']['config'], ids['verify']['config'] = ids['verify']['config'], ids['action']['config']
        self.refused(swapped, 'pack_edge_invalid')
        loop = copy.deepcopy(definition)
        loop['edges'][-1] = {'from': by_kind['verify'], 'port': 'checked', 'to': by_kind['start']}
        self.refused(loop, 'pack_unreachable_node')

    def test_the_shape_of_the_document_is_strict(self):
        definition = pack_compiler.template(PACK)
        for label, broken in (('extra key', dict(definition, extra=1)), ('schema 2', dict(definition, schema_version=2)),
                              ('bool schema', dict(definition, schema_version=True)), ('not a dict', [definition]),
                              ('nodes not a list', dict(definition, nodes={})), ('pack id not text', dict(definition, pack_id=5))):
            with self.subTest(label), self.assertRaises(ControlError) as caught:
                pack_compiler.compile_definition(broken)
            self.assertEqual(caught.exception.status, 422)

    def test_node_fields_ids_and_the_agent_instruction_are_checked(self):
        for label, change in (('reserved id', lambda d: d['nodes'][0].update(id='messages')),
                              ('bad id', lambda d: d['nodes'][0].update(id='1 bad')),
                              ('duplicate id', lambda d: d['nodes'][1].update(id=d['nodes'][0]['id'])),
                              ('extra node field', lambda d: d['nodes'][0].update(extra=1)),
                              ('start config', lambda d: d['nodes'][0].update(config={'x': 1})),
                              ('empty instruction', lambda d: next(n for n in d['nodes'] if n['kind'] == 'agent').update(config={'instruction': ' '})),
                              ('long instruction', lambda d: next(n for n in d['nodes'] if n['kind'] == 'agent').update(config={'instruction': 'x' * 1201})),
                              ('unknown kind', lambda d: d['nodes'][0].update(kind='condition'))):
            definition = pack_compiler.template(PACK)
            change(definition)
            with self.subTest(label), self.assertRaises(ControlError) as caught:
                pack_compiler.compile_definition(definition)
            self.assertEqual(caught.exception.status, 422)


class PackBuilderTest(PackFixture):
    def test_a_pack_draft_compiles_into_a_valid_compilation_without_a_knowledge_snapshot(self):
        draft, report, _version = self.candidate()
        self.assertEqual((report.compiler_version, report.manifest['compiler_version'], report.manifest['pack_id']), ('smb-pack-1', 'smb-pack-1', PACK))
        self.assertEqual(report.manifest['execution_mode'], 'pack_draft')
        self.assertFalse(report.knowledge_snapshot_id)
        self.assertEqual(draft.latest_compilation_id, report)
        self.assertEqual(draft._compile(), report)

    def test_the_compilation_is_found_valid_again_and_a_tampered_hash_is_not(self):
        _draft, report, _version = self.candidate()
        self.assertEqual(report._validate(fresh=True), report)
        models.Model.write(report.sudo(), {'manifest': dict(report.manifest, pack_id='inventory.replenishment')})
        report.invalidate_recordset()
        with self.assertRaises(ControlError):
            report._validate(fresh=True)

    def test_a_draft_of_a_pack_that_is_off_compiles_into_an_invalid_report(self):
        set_tool_packs(self.env, [])
        draft = self.env_for()['smb.agent.definition']._new(self.store, 'Off pack', self.definition(), str(uuid4()))
        report = draft._compile()
        self.assertFalse(report.valid)
        self.assertEqual([error['code'] for error in report.errors], ['tool_pack_not_enabled'])

    def test_the_candidate_is_a_pack_draft_asset_that_is_not_published_untried_or_used_for_a_spend_goal(self):
        _draft, report, version = self.candidate()
        self.assertEqual((version.execution_mode, version.publication_kind), ('pack_draft', 'evaluation_candidate'))
        self.assertEqual(report._candidate(), version)
        with self.assertRaises(ControlError) as caught:
            report._publish()  # test_pack_publish.py holds the rule: a verified real-model run of this asset comes first
        self.assertEqual(caught.exception.code, 'exact_candidate_real_evaluation_required')
        with self.assertRaises(ControlError) as caught:
            version.with_user(self.manager)._new_trial_goal('A spend goal must not start from a pack asset.')
        self.assertEqual(caught.exception.code, 'pack_asset_not_for_goals')

    def test_a_pack_asset_cannot_be_the_agent_of_a_deployment(self):
        _draft, _report, version = self.candidate()
        env = self.env_for()
        with self.assertRaises((ControlError, ValueError)):
            env['smb.agent.deployment']._setup(self.store, 'Pack as spend agent', '50000', str(uuid4()), agent_version=version)


class PackRunTest(PackFixture):
    def test_a_manager_creates_a_pending_run_for_a_connection_of_the_same_store(self):
        connection = self.connection('partial_refund')
        run = self.new_run(connection)
        self.assertEqual((run.status, run.pack_ref, run.subject), ('pending', PACK, {'connection_ref': connection.public_id}))
        self.assertFalse(run.facts)

    def test_the_same_request_key_returns_the_same_run_and_a_different_request_is_a_conflict(self):
        connection = self.connection('duplicate')
        version = self.candidate()[2]
        key = str(uuid4())
        first = self.new_run(connection, version, key)
        self.assertEqual(self.new_run(connection, version, key), first)
        with self.assertRaises(ControlError) as caught:
            self.new_run(self.connection('duplicate'), version, key)
        self.assertEqual(caught.exception.code, 'idempotency_conflict')

    def test_only_a_manager_of_the_store_may_create_a_run(self):
        connection, version = self.connection('duplicate'), self.candidate()[2]
        with self.assertRaises(ControlError) as caught:
            self.env_for(self.worker)['smb.pack.run']._new(version.with_user(self.worker), {'connection_ref': connection.public_id}, str(uuid4()))
        self.assertEqual(caught.exception.code, 'role_forbidden')
        with self.assertRaises((ControlError, AccessError)):
            self.env_for(self.other_manager)['smb.pack.run']._new(version.with_user(self.other_manager), {'connection_ref': connection.public_id}, str(uuid4()))

    def test_the_subject_must_name_exactly_a_connection_of_that_store(self):
        version = self.candidate()[2]
        env = self.env_for()
        elsewhere = self.connection('duplicate', store=self.other_store)
        for subject in ({}, {'connection_ref': 'x'}, {'connection_ref': 5}, {'connection_ref': self.connection().public_id, 'extra': 'x'},
                        {'connection_ref': elsewhere.public_id}, {'connection_ref': str(uuid4())}):
            with self.subTest(subject=subject), self.assertRaises((ControlError, AccessError)):
                env['smb.pack.run']._new(version, subject, str(uuid4()))

    def test_no_run_starts_while_the_pack_is_off_and_an_existing_asset_is_kept(self):
        connection, version = self.connection('duplicate'), self.candidate()[2]
        set_tool_packs(self.env, ['inventory.replenishment'])
        with self.assertRaises(ControlError) as caught:
            self.new_run(connection, version)
        self.assertEqual((caught.exception.code, caught.exception.status), ('tool_pack_not_enabled', 403))
        self.assertTrue(version.exists())
        set_tool_packs(self.env, [PACK])
        self.assertEqual(self.new_run(connection, version).status, 'pending')

    def test_a_version_that_is_not_a_pack_asset_is_refused(self):
        connection = self.connection('duplicate')
        fixture = self.env_for()['smb.agent.deployment']._setup(self.store, 'Fixture', '50000', str(uuid4()))
        fixture_version = self.env['smb.agent.deployment'].sudo().search([('public_id', '=', fixture['deployment_ref'])]).agent_version_id.with_user(self.manager)
        with self.assertRaises(ControlError) as caught:
            self.new_run(connection, fixture_version)
        self.assertEqual(caught.exception.code, 'pack_asset_required')

    def test_only_a_worker_of_the_store_begins_the_run_and_only_one_actor_owns_it(self):
        connection = self.connection('duplicate')
        run = self.new_run(connection)
        with self.assertRaises(ControlError) as caught:
            run._begin('stub', {'sdk': 'fixture'}, str(uuid4()))
        self.assertEqual(caught.exception.code, 'role_forbidden')
        with self.assertRaises((ControlError, AccessError)):
            run.with_user(self.outsider)._begin('stub', {'sdk': 'fixture'}, str(uuid4()))
        key = str(uuid4())
        worker_run = run.with_user(self.worker)
        worker_run._begin('stub', {'sdk': 'fixture'}, key)
        self.assertEqual((worker_run.status, worker_run.actor_id), ('running', self.worker))
        worker_run._begin('stub', {'sdk': 'fixture'}, key)
        worker_run._begin('stub', {'sdk': 'fixture'}, str(uuid4()))
        with self.assertRaises(ControlError):
            worker_run._begin('real', {'sdk': 'fixture'}, str(uuid4()))
        with self.assertRaises(ControlError):
            worker_run._begin('other', {'sdk': 'fixture'}, str(uuid4()))

    def test_nothing_can_be_read_before_the_run_begins(self):
        run = self.new_run(self.connection('duplicate')).with_user(self.worker)
        for call in (lambda: run._read_tool(POLICY, str(uuid4())), lambda: run._reserve(str(uuid4())),
                     lambda: run._log('decision', {'x': 1}, str(uuid4()))):
            with self.assertRaises(ControlError):
                call()


class PackReadTest(PackFixture):
    def test_the_requester_must_still_hold_the_function_before_a_frozen_read(self):
        _connection, run = self.started()
        run._read_tool(POLICY, str(uuid4()))
        self.assertEqual(run._requester(), self.manager)
        marker = self.env.ref('agentic_smb.group_fn_accounting')
        self.manager.sudo().write({'group_ids': [Command.unlink(marker.id)]})
        with self.assertRaisesRegex(ControlError, 'requester_function_revoked'):
            run._read_tool(POLICY, str(uuid4()))

    def test_the_policy_is_fixed_and_says_draft_only(self):
        _connection, run = self.started()
        policy = run._read_tool(POLICY, str(uuid4()))
        self.assertEqual((policy['currency'], policy['coverage'], policy['draft_only']), ('KRW', 'received_events_only', True))
        self.assertEqual(policy['evidence_ref'], 'settlement-policy@1')

    def test_the_reconciliation_read_returns_what_the_reconcile_job_stored(self):
        for scenario in SCENARIOS:
            with self.subTest(scenario=scenario):
                connection, run = self.started(scenario)
                job = self.job(connection)
                facts = run._read_tool(RECONCILIATION, str(uuid4()))
                stored = job.result
                self.assertEqual(facts['evidence_ref'], job.public_id)
                self.assertEqual(facts['is_match'], stored['is_match'])
                self.assertEqual(facts['source_expected'], stored['source_expected'])
                self.assertEqual(facts['projection_actual'], stored['projection_actual'])
                self.assertEqual(facts['difference_codes'], sorted(set(stored['difference_codes'])))
                self.assertEqual(facts['unresolved_event_count'], stored['unresolved_event_count'])
                self.assertEqual(facts['connection_ref'], connection.public_id)

    def test_the_partial_refund_scenario_has_the_amounts_the_scenario_defines(self):
        _connection, run = self.started('partial_refund')
        totals = run._read_tool(RECONCILIATION, str(uuid4()))['source_expected']
        self.assertEqual(totals, {'captured_minor': '10000', 'refunded_minor': '2000', 'net_minor': '8000'})

    def test_the_full_refund_scenario_nets_to_zero(self):
        _connection, run = self.started('full_refund')
        self.assertEqual(run._read_tool(RECONCILIATION, str(uuid4()))['source_expected']['net_minor'], '0')

    def test_a_read_is_frozen_at_its_first_value_even_when_a_newer_reconciliation_exists(self):
        connection, run = self.started('partial_refund')
        first = run._read_tool(RECONCILIATION, str(uuid4()))
        connection.with_user(self.manager)._reconcile(str(uuid4()), str(uuid4()))
        self.assertNotEqual(self.job(connection).public_id, first['evidence_ref'])
        self.assertEqual(run._read_tool(RECONCILIATION, str(uuid4())), first)
        self.assertEqual(run.facts[RECONCILIATION], first)
        self.assertEqual(run.facts_hash, run._facts_digest())

    def test_the_facts_hash_follows_what_has_been_read(self):
        _connection, run = self.started()
        self.assertFalse(run.facts)
        run._read_tool(POLICY, str(uuid4()))
        first = run.facts_hash
        run._read_tool(RECONCILIATION, str(uuid4()))
        self.assertNotEqual(run.facts_hash, first)
        self.assertEqual(set(run.facts), {POLICY, RECONCILIATION})

    def test_a_connection_without_a_reconciliation_cannot_be_read(self):
        run = self.new_run(self.connection()).with_user(self.worker)
        run._begin('stub', {'sdk': 'fixture'}, str(uuid4()))
        with self.assertRaises(ControlError) as caught:
            run._read_tool(RECONCILIATION, str(uuid4()))
        self.assertEqual(caught.exception.code, 'reconciliation_required')
        self.assertFalse(run.facts)

    def test_only_the_read_tools_of_the_compiled_asset_can_be_read(self):
        _connection, run = self.started()
        for key in (DRAFT, 'read_goal', 'read_replenishment_inventory', 'nothing', '', 5):
            with self.subTest(key=key), self.assertRaises(ControlError):
                run._read_tool(key, str(uuid4()))

    def test_a_worker_outside_the_store_or_another_worker_cannot_read(self):
        _connection, run = self.started()
        with self.assertRaises((ControlError, AccessError)):
            run.with_user(self.outsider)._read_tool(POLICY, str(uuid4()))
        other_member = new_test_user(self.env, login='pack_second_worker', groups='agentic_smb.group_smb_worker', company_id=self.company.id)
        self.store.sudo().member_ids = [Command.link(other_member.id)]
        with self.assertRaises(ControlError) as caught:
            run.with_user(other_member)._read_tool(POLICY, str(uuid4()))
        self.assertEqual(caught.exception.code, 'run_owner')


class PackModelCallTest(PackFixture):
    def test_a_call_reserves_the_worst_case_and_settles_at_the_reported_usage(self):
        _connection, run = self.started()
        call = run._reserve(str(uuid4()))
        self.assertEqual((call.status, call.reserved_tokens, call.reserved_micro_usd), ('held', 11000, 1500))
        call.with_user(self.worker)._settle(200, 80, 'unit-response-1')
        self.assertEqual((call.status, call.actual_micro_usd, call.overrun), ('settled', 60, False))
        self.assertEqual(run.budget()['used_or_held_micro_usd'], 60)

    def test_the_same_reservation_key_returns_the_same_call(self):
        _connection, run = self.started()
        key = str(uuid4())
        self.assertEqual(run._reserve(key), run._reserve(key))

    def test_an_unresolved_call_blocks_the_next_reservation(self):
        _connection, run = self.started()
        run._reserve(str(uuid4()))
        with self.assertRaises(ControlError) as caught:
            run._reserve(str(uuid4()))
        self.assertEqual(caught.exception.code, 'model_usage_unresolved')

    def test_a_call_that_ended_unknown_blocks_the_run_until_it_is_dealt_with(self):
        _connection, run = self.started()
        call = run._reserve(str(uuid4()))
        call.with_user(self.worker)._unknown()
        self.assertEqual(call.status, 'unknown')
        with self.assertRaises(ControlError) as caught:
            run._reserve(str(uuid4()))
        self.assertEqual(caught.exception.code, 'model_usage_unresolved')

    def test_the_number_of_calls_is_limited_by_the_pack(self):
        _connection, run = self.started()
        limit = contract.REGISTRY.get(PACK).agent['max_calls']
        for _index in range(limit):
            call = run._reserve(str(uuid4()))
            call.with_user(self.worker)._settle(10, 10, 'unit-response-' + uuid4().hex)
        with self.assertRaises(ControlError) as caught:
            run._reserve(str(uuid4()))
        self.assertEqual(caught.exception.code, 'model_budget_exhausted')

    def test_settling_twice_is_the_same_but_other_usage_is_a_conflict(self):
        _connection, run = self.started()
        call = run._reserve(str(uuid4())).with_user(self.worker)
        call._settle(10, 10, 'unit-response-1')
        call._settle(10, 10, 'unit-response-1')
        with self.assertRaises(ControlError) as caught:
            call._settle(11, 10, 'unit-response-1')
        self.assertEqual(caught.exception.code, 'usage_conflict')

    def test_usage_that_is_not_a_plain_count_is_refused(self):
        _connection, run = self.started()
        call = run._reserve(str(uuid4())).with_user(self.worker)
        for usage in ((-1, 1), (1, True), (1.5, 1), ('1', 1), (2 ** 31, 1)):
            with self.subTest(usage=usage), self.assertRaises(ControlError):
                call._settle(usage[0], usage[1], 'unit-response-x')

    def test_usage_above_the_reservation_is_marked_as_an_overrun(self):
        _connection, run = self.started()
        call = run._reserve(str(uuid4())).with_user(self.worker)
        call._settle(20000, 10, 'unit-response-big')
        self.assertTrue(call.overrun)

    def test_a_call_of_one_run_cannot_be_settled_by_a_stranger(self):
        _connection, run = self.started()
        call = run._reserve(str(uuid4()))
        with self.assertRaises((ControlError, AccessError)):
            call.with_user(self.outsider)._settle(1, 1, 'unit-response-x')


class PackDraftTest(PackFixture):
    def test_current_draft_needs_the_recorded_summary_and_adds_the_frozen_totals(self):
        with patch.object(type(self.env['smb.pack.run']), '_new_decision_protocol', return_value=protocol.CURRENT):
            run = self.new_run(self.connection('partial_refund')).with_user(self.worker)
        self.assertEqual(run.decision_protocol, protocol.CURRENT)
        self.assertTrue(run.agent_hash)
        with self.assertRaises(ControlError) as caught:
            run._begin('stub', {'sdk': 'old fixture'}, str(uuid4()))
        self.assertEqual(caught.exception.code, 'decision_protocol_unsupported')
        run._begin('stub', {protocol.SDK_KEY: protocol.CURRENT}, str(uuid4()))
        facts = self.read_both(run)
        expected = self.note(facts)
        payload = {'summary': expected['summary']}
        self.model_call(run, decision=payload)
        for rejected, code in ((dict(payload, captured_minor='1'), 'draft_payload_invalid'),
                               ({'summary': '다른 요약'}, 'pack_decision_not_received')):
            with self.subTest(code=code), self.assertRaises(ControlError) as caught:
                run._draft(DRAFT, rejected, str(uuid4()))
            self.assertEqual(caught.exception.code, code)
        draft = run._draft(DRAFT, payload, str(uuid4()))
        self.assertEqual(draft.payload, expected)

    def ready(self, scenario='partial_refund'):
        connection, run = self.started(scenario)
        facts = self.read_both(run)
        self.model_call(run)
        return connection, run, facts

    def test_a_note_that_matches_the_frozen_facts_becomes_a_draft_and_nothing_else(self):
        for scenario in SCENARIOS:
            with self.subTest(scenario=scenario):
                _connection, run, facts = self.ready(scenario)
                before = self.effect_counts()
                draft = run._draft(DRAFT, self.note(facts), str(uuid4()))
                self.assertEqual((draft.status, draft.tool_key, draft.pack_ref, draft.run_id), ('draft', DRAFT, PACK, run))
                self.assertEqual(draft.payload['net_minor'], facts[RECONCILIATION]['source_expected']['net_minor'])
                self.assertEqual(run.draft_id, draft)
                self.assertEqual(self.effect_counts(), before)

    def effect_counts(self):
        names = ('smb.operation', 'smb.goal', 'account.move', 'purchase.order', 'stock.move', 'smb.external.payment', 'smb.external.refund')
        return {name: self.env[name].sudo().search_count([]) for name in names if name in self.env}

    def test_the_same_note_again_returns_the_same_draft_and_a_different_note_is_a_conflict(self):
        _connection, run, facts = self.ready()
        key = str(uuid4())
        draft = run._draft(DRAFT, self.note(facts), key)
        self.assertEqual(run._draft(DRAFT, self.note(facts), key), draft)
        self.assertEqual(run._draft(DRAFT, self.note(facts), str(uuid4())), draft)
        with self.assertRaises(ControlError) as caught:
            run._draft(DRAFT, self.note(facts, summary='다른 요약입니다.'), str(uuid4()))
        self.assertEqual(caught.exception.code, 'draft_conflict')
        self.assertEqual(self.env['smb.tool.draft'].sudo().search_count([('run_id', '=', run.id)]), 1)

    def test_a_note_that_disagrees_with_the_frozen_facts_is_refused(self):
        _connection, run, facts = self.ready()
        reconciliation = facts[RECONCILIATION]
        wrong = {'net': {'net_minor': '1'}, 'captured': {'captured_minor': '1'}, 'refunded': {'refunded_minor': '1'},
                 'verdict': {'verdict': 'needs_review' if reconciliation['is_match'] else 'matched'},
                 'codes': {'difference_codes': ['made_up_code']}, 'refs': {'evidence_refs': list(reversed(self.note(facts)['evidence_refs']))},
                 'one ref': {'evidence_refs': self.note(facts)['evidence_refs'][:1]}, 'empty summary': {'summary': ' '},
                 'long summary': {'summary': 'x' * 601}, 'extra field': {'extra': 'x'}, 'number as text': {'net_minor': 8000}}
        for label, changes in wrong.items():
            with self.subTest(label), self.assertRaises(ControlError) as caught:
                run._draft(DRAFT, self.note(facts, **changes), str(uuid4()))
            self.assertEqual(caught.exception.status, 422)
        self.assertFalse(run.draft_id)

    def test_a_draft_needs_both_reads_and_a_settled_model_call(self):
        _connection, run = self.started()
        run._read_tool(POLICY, str(uuid4()))
        facts = {POLICY: run.facts[POLICY], RECONCILIATION: {'is_match': True, 'difference_codes': [], 'source_expected': {'captured_minor': '0', 'refunded_minor': '0', 'net_minor': '0'}, 'evidence_ref': 'x'}}
        with self.assertRaises(ControlError) as caught:
            run._draft(DRAFT, self.note(facts), str(uuid4()))
        self.assertEqual(caught.exception.code, 'reads_incomplete')
        facts = self.read_both(run)
        with self.assertRaises(ControlError) as caught:
            run._draft(DRAFT, self.note(facts), str(uuid4()))
        self.assertEqual(caught.exception.code, 'model_call_required')

    def test_only_the_declared_draft_tool_can_be_used(self):
        _connection, run, facts = self.ready()
        for key in (POLICY, 'synthetic.spend', 'apply_replenishment_decision', 'nothing'):
            with self.subTest(key=key), self.assertRaises(ControlError):
                run._draft(key, self.note(facts), str(uuid4()))

    def test_a_draft_cannot_be_edited_or_deleted(self):
        _connection, run, facts = self.ready()
        draft = run._draft(DRAFT, self.note(facts), str(uuid4()))
        with self.assertRaises(AccessError):
            draft.write({'status': 'draft'})
        with self.assertRaises(AccessError):
            draft.unlink()
        with self.assertRaises(ValueError):
            draft._set({'status': 'draft'})

    def test_the_draft_is_visible_to_the_store_and_not_to_another_store(self):
        _connection, run, facts = self.ready()
        draft = run._draft(DRAFT, self.note(facts), str(uuid4()))
        self.assertEqual(draft.with_user(self.worker).payload['verdict'], draft.payload['verdict'])
        with self.assertRaises(AccessError):
            draft.with_user(self.other_manager).read(['payload'])


class PackEvaluationTest(PackFixture):
    def drafted(self, scenario='partial_refund'):
        connection, run = self.started(scenario)
        facts = self.read_both(run)
        self.model_call(run)
        draft = run._draft(DRAFT, self.note(facts), str(uuid4()))
        return connection, run, facts, draft

    def test_a_note_that_still_matches_passes_the_evaluator(self):
        for scenario in SCENARIOS:
            with self.subTest(scenario=scenario):
                _connection, run, _facts, _draft = self.drafted(scenario)
                evaluation = run._evaluate()
                self.assertTrue(evaluation['passed'], evaluation)
                self.assertEqual(evaluation['evaluator'], 'settlement_note_matches_reconcile@1')
                self.assertTrue(all(evaluation['checks'].values()), evaluation)

    def test_a_newer_reconciliation_makes_the_evaluator_fail_without_changing_the_draft(self):
        connection, run, _facts, draft = self.drafted()
        payload = copy.deepcopy(draft.payload)
        connection.with_user(self.manager)._reconcile(str(uuid4()), str(uuid4()))
        evaluation = run._evaluate()
        self.assertFalse(evaluation['passed'])
        self.assertFalse(evaluation['checks']['reconciliation_unchanged'])
        self.assertEqual(draft.payload, payload)

    def test_without_a_draft_the_evaluator_fails(self):
        _connection, run = self.started()
        self.read_both(run)
        evaluation = run._evaluate()
        self.assertFalse(evaluation['passed'])
        self.assertFalse(evaluation['checks']['draft_exists'])


class PackFinishTest(PackFixture):
    def test_a_run_whose_note_matches_is_verified_for_every_scenario(self):
        for scenario in SCENARIOS:
            with self.subTest(scenario=scenario):
                _connection, run, _facts, draft, finished = self.finished(scenario)
                self.assertEqual((finished.status, finished.draft_id), ('verified', draft))
                self.assertTrue(finished.finished_at)
                self.assertTrue(finished.result['evaluation']['passed'])

    def test_finishing_again_with_the_same_result_is_the_same_and_another_result_is_refused(self):
        _connection, run, _facts, draft, finished = self.finished()
        result = dict(finished.result)
        self.assertEqual(finished._finish('verified', result), finished)
        with self.assertRaises(ControlError) as caught:
            finished._finish('verified', dict(result, summary='changed'))
        self.assertEqual(caught.exception.code, 'run_already_finished')
        with self.assertRaises(ControlError):
            finished._finish('failed', {'code': 'late'})

    def test_a_result_that_does_not_match_the_stored_state_is_refused(self):
        connection, run = self.started()
        facts = self.read_both(run)
        self.model_call(run)
        draft = run._draft(DRAFT, self.note(facts), str(uuid4()))
        good = {'verified': True, 'run_ref': run.public_id, 'draft_ref': draft.public_id, 'facts_hash': run.facts_hash, 'evaluation': run._evaluate()}
        for label, changes in (('verified false', {'verified': False}), ('draft ref', {'draft_ref': str(uuid4())}),
                               ('facts hash', {'facts_hash': 'f' * 64}), ('evaluation', {'evaluation': {'passed': True, 'checks': {}}}),
                               ('run ref', {'run_ref': str(uuid4())})):
            with self.subTest(label), self.assertRaises(ControlError):
                run._finish('verified', dict(good, **changes))
        self.assertEqual(run.status, 'running')
        self.assertEqual(run._finish('verified', good).status, 'verified')

    def test_a_run_cannot_be_verified_without_a_draft_a_call_or_a_passing_evaluation(self):
        connection, run = self.started()
        facts = self.read_both(run)
        result = {'verified': True, 'run_ref': run.public_id, 'draft_ref': None, 'facts_hash': run.facts_hash, 'evaluation': run._evaluate()}
        with self.assertRaises(ControlError):
            run._finish('verified', result)
        self.model_call(run)
        draft = run._draft(DRAFT, self.note(facts), str(uuid4()))
        connection.with_user(self.manager)._reconcile(str(uuid4()), str(uuid4()))
        stale = {'verified': True, 'run_ref': run.public_id, 'draft_ref': draft.public_id, 'facts_hash': run.facts_hash, 'evaluation': run._evaluate()}
        with self.assertRaises(ControlError) as caught:
            run._finish('verified', stale)
        self.assertEqual(caught.exception.code, 'evaluation_failed')

    def test_a_run_with_an_unsettled_call_or_a_missing_trace_is_not_verified(self):
        _connection, run = self.started()
        facts = self.read_both(run)
        self.model_call(run)
        draft = run._draft(DRAFT, self.note(facts), str(uuid4()))
        result = {'verified': True, 'run_ref': run.public_id, 'draft_ref': draft.public_id, 'facts_hash': run.facts_hash, 'evaluation': run._evaluate()}
        run.call_ids[:1].sudo()._set({'status': 'held'})
        with self.assertRaises(ControlError):
            run._finish('verified', result)
        run.call_ids[:1].sudo()._set({'status': 'settled'})
        events = self.env['smb.control.event'].sudo().search([('store_id', '=', self.store.id), ('kind', '=', 'pack.model.output')])
        self.assertTrue(events)
        self.env.cr.execute('DELETE FROM smb_control_event WHERE id = ANY(%s)', [events.ids])
        self.env.invalidate_all()
        with self.assertRaises(ControlError) as caught:
            run._finish('verified', result)
        self.assertEqual(caught.exception.code, 'trace_not_received')

    def test_a_run_can_end_failed_or_stopped_without_a_draft(self):
        for status in ('failed', 'stopped'):
            with self.subTest(status=status):
                _connection, run = self.started()
                finished = run._finish(status, {'code': 'unit_fixture', 'verified': False})
                self.assertEqual((finished.status, finished.result['code']), (status, 'unit_fixture'))

    def test_a_status_other_than_the_three_end_states_is_refused(self):
        _connection, run = self.started()
        for status in ('running', 'pending', 'succeeded', 5, None):
            with self.subTest(status=status), self.assertRaises(ControlError):
                run._finish(status, {'verified': False})

    def test_a_finished_run_accepts_no_more_work(self):
        _connection, run, _facts, _draft, finished = self.finished()
        for call in (lambda: finished._read_tool(POLICY, str(uuid4())), lambda: finished._reserve(str(uuid4())),
                     lambda: finished._log('decision', {'x': 1}, str(uuid4()))):
            with self.assertRaises(ControlError):
                call()


class PackTraceTest(PackFixture):
    def test_events_are_kept_with_the_run_reference_and_the_same_key_is_stored_once(self):
        _connection, run = self.started()
        key = str(uuid4())
        first = run._log('decision', {'action': 'draft'}, key)
        self.assertEqual(run._log('decision', {'action': 'draft'}, key), first)
        event = self.env['smb.control.event'].sudo().search([('public_id', '=', first)])
        self.assertEqual((event.kind, event.payload['run_ref']), ('pack.decision', run.public_id))
        with self.assertRaises(ControlError) as caught:
            run._log('decision', {'action': 'other'}, key)
        self.assertEqual(caught.exception.code, 'idempotency_conflict')

    def test_unknown_kinds_secrets_and_huge_payloads_are_refused(self):
        _connection, run = self.started()
        for kind, payload in (('unknown', {'x': 1}), ('decision', 'not a dict'), ('decision', {'api_key': 'x'}),
                              ('decision', {'authorization': 'Bearer x'}), ('result', {'blob': 'x' * 50000})):
            with self.subTest(kind=kind), self.assertRaises(ControlError):
                run._log(kind, payload, str(uuid4()))

    def test_the_payload_of_a_run_lists_its_facts_budget_and_asset_for_the_worker(self):
        _connection, run = self.started()
        self.read_both(run)
        payload = run._as_payload()
        self.assertEqual((payload['run_ref'], payload['pack_id'], payload['status']), (run.public_id, PACK, 'running'))
        self.assertEqual(set(payload['facts']), {POLICY, RECONCILIATION})
        self.assertEqual(payload['budget']['max_calls'], contract.REGISTRY.get(PACK).agent['max_calls'])
        self.assertEqual(payload['asset']['manifest']['compiler_version'], 'smb-pack-1')
        self.assertEqual(payload['decision_protocol'], protocol.LEGACY)
        self.assertEqual(payload['asset']['agent'], contract.REGISTRY.get(PACK).legacy_agent)
        self.assertEqual(payload['asset']['pack'], contract.REGISTRY.get(PACK).to_dict())
        self.assertNotIn('lease_token', str(payload))


class PackHandlersTest(BaseCommon):
    def test_every_tool_and_evaluator_of_a_generic_pack_has_exactly_one_handler(self):
        from odoo.addons.agentic_smb.models import pack_handlers
        for pack in contract.REGISTRY.packs():
            if pack.runtime != 'generic':
                continue
            for key in pack.read_tool_keys:
                self.assertIn(key, pack_handlers.READ_HANDLERS)
            for key in pack.action_tool_keys:
                self.assertIn(key, pack_handlers.DRAFT_HANDLERS)
            for key in pack.evaluator_keys:
                self.assertIn(key, pack_handlers.EVALUATORS)
            self.assertIn(pack.pack_id, pack_handlers.SUBJECT_CHECKS)

    def test_no_handler_exists_for_a_name_that_no_generic_pack_declares(self):
        from odoo.addons.agentic_smb.models import pack_handlers
        declared = {key for pack in contract.REGISTRY.packs() if pack.runtime == 'generic' or pack.kind == 'reads'
                    for key in (*pack.read_tool_keys, *pack.action_tool_keys, *pack.evaluator_keys)}
        for table in (pack_handlers.READ_HANDLERS, pack_handlers.DRAFT_HANDLERS, pack_handlers.EVALUATORS):
            self.assertLessEqual(set(table), declared)

    def test_registering_a_handler_twice_is_refused(self):
        from odoo.addons.agentic_smb.models import pack_handlers
        with self.assertRaises(ValueError):
            pack_handlers.read_handler(POLICY)(lambda env, run: {})


@tagged('-at_install', 'post_install')
class PackHttpTest(SmbHttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.company = cls.env.company
        cls.manager = new_test_user(cls.env, login='pack_http_manager', groups='agentic_smb.group_smb_manager')
        cls.worker = new_test_user(cls.env, login='pack_http_worker', groups='agentic_smb.group_smb_worker')
        cls.outsider = new_test_user(cls.env, login='pack_http_outsider', groups='agentic_smb.group_smb_worker')
        expiry = datetime.now() + timedelta(days=1)
        cls.worker_key = cls.worker.env['res.users.apikeys'].with_user(cls.worker)._generate('smb_control', 'pack worker', expiry)
        cls.outsider_key = cls.outsider.env['res.users.apikeys'].with_user(cls.outsider)._generate('smb_control', 'pack outsider', expiry)
        cls.manager_key = cls.manager.env['res.users.apikeys'].with_user(cls.manager)._generate('smb_control', 'pack manager', expiry)
        cls.store = cls.env['smb.store'].with_user(cls.manager).create({'name': 'Pack HTTP store', 'member_ids': [Command.link(cls.worker.id)]})
        assign_pack_accounting(cls.env, cls.manager, cls.store)
        set_tool_packs(cls.env, None)
        connection = cls.env['smb.connector.connection'].with_user(cls.manager).create(
            {'name': 'Pack HTTP POS', 'store_id': cls.store.id, 'external_store_id': uuid4().hex})
        cls.env['smb.synthetic.pos.scenario'].with_user(cls.manager).create({'connection_id': connection.id, 'scenario': 'partial_refund'}).action_run()
        env = cls.env['smb.agent.definition'].with_user(cls.manager).env
        draft = env['smb.agent.definition']._new(cls.store, 'HTTP settlement', pack_compiler.template(PACK), str(uuid4()))
        cls.version = draft._compile()._candidate()
        cls.pack_run = env['smb.pack.run']._new(cls.version, {'connection_ref': connection.public_id}, str(uuid4()))
        cls.run_ref = cls.pack_run.public_id

    def call(self, area, reference, action, body=None, *, credential=None, key=None):
        response = self.url_open(f'/smb/v1/packs/{area}/{reference}/{action}',
                                 json={'jsonrpc': '2.0', 'method': 'call', 'params': body or {}, 'id': 1},
                                 headers={'Authorization': 'Bearer ' + (credential or self.worker_key), 'Idempotency-Key': key or str(uuid4())})
        packet = response.json()
        self.assertNotIn('error', packet)
        return packet['result']

    def test_a_worker_runs_the_whole_pack_through_the_routes(self):
        begun = self.call('runs', self.run_ref, 'begin', {'execution_kind': 'stub', 'sdk_versions': {protocol.SDK_KEY: protocol.CURRENT}})
        self.assertTrue(begun['ok'], begun.get('error'))
        self.assertEqual(begun['data']['status'], 'running')
        facts = {}
        for key in (POLICY, RECONCILIATION):
            tool = self.call('runs', self.run_ref, 'tool', {'tool_key': key})
            self.assertTrue(tool['ok'], tool.get('error'))
            facts[key] = tool['data']
        reserved = self.call('runs', self.run_ref, 'reserve')
        self.assertTrue(reserved['ok'], reserved.get('error'))
        call_ref = reserved['data']['call_ref']
        for kind, payload in (('model.input', {'call_ref': call_ref, 'messages': [[{'role': 'human', 'content': 'unit fixture'}]]}),):
            self.assertTrue(self.call('runs', self.run_ref, 'event', {'kind': kind, 'payload': payload})['ok'])
        settled = self.call('calls', call_ref, 'settle', {'input_tokens': 200, 'output_tokens': 80, 'response_id': 'http-fixture-1'})
        self.assertEqual(settled['data']['status'], 'settled')
        note = {'summary': PackFixture.note(self, facts)['summary']}
        self.assertTrue(self.call('runs', self.run_ref, 'event', {'kind': 'model.output', 'payload': {
            'call_ref': call_ref, 'response_id': 'http-fixture-1', 'input_tokens': 200, 'output_tokens': 80,
            'message': {'tool_calls': [{'name': 'PackDecision', 'args': note}]}}})['ok'])
        drafted = self.call('runs', self.run_ref, 'draft', {'tool_key': DRAFT, 'payload': note})
        self.assertTrue(drafted['ok'], drafted.get('error'))
        self.assertEqual(drafted['data']['status'], 'draft')
        read = self.call('runs', self.run_ref, 'read')['data']
        self.assertEqual(read['facts'], facts)
        evaluated = self.call('runs', self.run_ref, 'evaluate')
        self.assertTrue(evaluated['ok'], evaluated.get('error'))
        self.assertTrue(evaluated['data']['passed'])
        self.assertEqual(evaluated['data'], self.pack_run.sudo()._evaluate())
        result = {'verified': True, 'run_ref': self.run_ref, 'draft_ref': drafted['data']['draft_ref'], 'facts_hash': read['facts_hash'],
                  'evaluation': evaluated['data']}
        finished = self.call('runs', self.run_ref, 'finish', {'status': 'verified', 'result': result})
        self.assertTrue(finished['ok'], finished.get('error'))
        self.assertEqual(finished['data']['status'], 'verified')

    def test_the_routes_refuse_the_wrong_role_a_stranger_and_extra_fields(self):
        wrong_role = self.call('runs', self.run_ref, 'read', credential=self.manager_key)
        self.assertEqual(wrong_role['error']['code'], 'role_forbidden')
        stranger = self.call('runs', self.run_ref, 'read', credential=self.outsider_key)
        self.assertEqual(stranger['error']['code'], 'not_found')
        self.assertEqual(self.call('runs', self.run_ref, 'evaluate', credential=self.manager_key)['error']['code'], 'role_forbidden')
        self.assertEqual(self.call('runs', self.run_ref, 'evaluate', credential=self.outsider_key)['error']['code'], 'not_found')
        self.assertEqual(self.call('runs', self.run_ref, 'evaluate', {'status': 'verified'})['error']['code'], 'invalid_fields')
        extra = self.call('runs', self.run_ref, 'tool', {'tool_key': POLICY, 'actor_id': 1})
        self.assertEqual(extra['error']['code'], 'invalid_fields')
        self.assertEqual(self.call('runs', self.run_ref, 'unknown_action')['error']['code'], 'unsupported_action')
        self.assertEqual(self.call('runs', str(uuid4()), 'read')['error']['code'], 'not_found')
        self.assertEqual(self.call('calls', str(uuid4()), 'settle', {'input_tokens': 1, 'output_tokens': 1, 'response_id': 'x'})['error']['code'], 'not_found')
