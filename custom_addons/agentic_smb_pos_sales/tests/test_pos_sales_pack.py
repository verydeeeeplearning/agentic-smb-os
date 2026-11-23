"""The POS sales pack on the generic pack runtime: an Agent reads the reconciliation of one business day and drafts one
close note. The model is a stub: these tests write the trace and the usage a model call would leave. The pack has no send
tool, so a verified run leaves a draft record and nothing else."""

import copy
import json
from unittest.mock import patch
from uuid import uuid4

from odoo import Command
from odoo.addons.agentic_smb.api import decision_protocol as protocol
from odoo.addons.agentic_smb import tool_pack_contract as contract
from odoo.addons.agentic_smb.models import pack_compiler, pack_handlers, tool_pack
from odoo.addons.agentic_smb.api.records import ControlError
from odoo.addons.agentic_smb.tests.pack_settings import set_live_effects, set_tool_packs
from odoo.exceptions import AccessError
from odoo.tests import new_test_user, tagged

from .. import pos_sales_rules as rules
from .common import MERCHANT
from .test_reconcile import ReconcileCommon, past, past_orders

PACK = 'pos.sales'
POLICY, RECONCILIATION, DRAFT = 'read_pos_sales_policy', 'read_pos_sales_reconciliation', 'draft_pos_sales_close_note'
EVALUATOR = 'pos_sales_close_note_matches_reconcile@1'


class PackCommon(ReconcileCommon):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(type(self.env['smb.pack.run']), '_new_decision_protocol', return_value=protocol.LEGACY))

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.agent_worker = new_test_user(cls.env, login='pos_pack_agent_worker', groups='agentic_smb.group_smb_worker',
                                         company_id=cls.shop.id, company_ids=[Command.set([cls.shop.id])])
        cls.store.sudo().write({'member_ids': [Command.link(cls.agent_worker.id)]})
        admin = cls.env(su=True)
        admin['smb.role.assignment']._ensure_owner(cls.owner)
        other_store = admin['smb.store'].with_user(cls.owner).with_context(allowed_company_ids=[cls.shop.id]).create({
            'name': 'Other POS pack store'})
        cls.elsewhere_ref = admin['smb.provider.connection'].with_user(cls.owner)._new(
            other_store, 'Other POS pack connection', MERCHANT, 'mock_contract', 'local:mock-contract', str(uuid4())).sudo().public_id
        set_tool_packs(cls.env, None)

    def owner_env(self):
        return self.env['smb.agent.definition'].with_user(self.owner).env

    def candidate(self):
        draft = self.owner_env()['smb.agent.definition']._new(self.store, 'POS close ' + uuid4().hex[:6], pack_compiler.template(PACK), str(uuid4()))
        report = draft._compile()
        self.assertTrue(report.valid, report.errors)
        return report._candidate()

    def subject(self, **changes):
        return dict({'connection_ref': self.connection.sudo().public_id, 'business_date': self.day_text}, **changes)

    def new_run(self, subject=None, version=None):
        return self.owner_env()['smb.pack.run']._new(version or self.candidate(), self.subject() if subject is None else subject, str(uuid4()))

    def started(self):
        run = self.new_run().with_user(self.agent_worker)
        run._begin('stub', {'sdk': 'fixture'}, str(uuid4()))
        return run

    def read_both(self, run):
        return {key: run._read_tool(key, str(uuid4())) for key in (POLICY, RECONCILIATION)}

    def model_call(self, run, *, decision=None):
        call = run._reserve(str(uuid4()))
        run._log('model.input', {'call_ref': call.public_id, 'messages': [[{'role': 'human', 'content': 'Explicit unit fixture, not a model.'}]]}, str(uuid4()))
        call.with_user(self.agent_worker)._settle(200, 80, 'unit-fixture-' + uuid4().hex)
        payload = {'call_ref': call.public_id, 'response_id': call.provider_response_id, 'input_tokens': 200, 'output_tokens': 80}
        if decision is not None:
            payload['message'] = {'tool_calls': [{'name': 'PackDecision', 'args': decision}]}
        run._log('model.output', payload, str(uuid4()))
        return call

    def note(self, facts, **changes):
        value = dict(rules.close_note(facts[POLICY], facts[RECONCILIATION]), summary='하루 매출 대조 결과를 요약했습니다.')
        value.update(changes)
        return value

    def day_ready(self, orders=None):
        """Orders collected for the whole day, the ready ones projected, and the day reconciled."""
        self.collect(orders)
        self.project_all()
        return self.reconcile()

    def drafted(self, orders=None):
        job = self.day_ready(orders)
        run = self.started()
        facts = self.read_both(run)
        self.model_call(run)
        return job, run, facts, run._draft(DRAFT, self.note(facts), str(uuid4()))


@tagged('-at_install', 'post_install')
class TestPosSalesPack(PackCommon):
    def test_the_pack_is_registered_with_a_handler_for_every_name_it_declares(self):
        pack = contract.REGISTRY.get(PACK)
        self.assertEqual((pack.runtime, pack.subject_fields), ('generic', ('connection_ref', 'business_date')))
        self.assertIsNone(pack.send_tool)
        self.assertLessEqual(set(pack.read_tool_keys), set(pack_handlers.READ_HANDLERS))
        self.assertLessEqual(set(pack.action_tool_keys), set(pack_handlers.DRAFT_HANDLERS))
        self.assertLessEqual(set(pack.evaluator_keys), set(pack_handlers.EVALUATORS))
        self.assertIn(PACK, pack_handlers.SUBJECT_CHECKS)

    def test_the_pack_is_on_only_where_the_setting_allows_it(self):
        def enabled():
            return [pack.pack_id for pack in tool_pack.enabled_packs(self.env).packs]
        self.day_ready()
        version = self.candidate()
        self.assertIn(PACK, enabled())
        set_tool_packs(self.env, ['sales.settlement'])
        self.assertNotIn(PACK, enabled())
        with self.assertRaises(ControlError) as caught:
            self.new_run(version=version)
        self.assertEqual((caught.exception.code, caught.exception.status), ('tool_pack_not_enabled', 403))
        set_tool_packs(self.env, [PACK])
        self.assertEqual(self.new_run(version=version).status, 'pending')

    def test_the_template_reads_twice_asks_the_agent_drafts_and_verifies(self):
        definition = pack_compiler.template(PACK)
        self.assertEqual([node['kind'] for node in definition['nodes']], ['start', 'read', 'read', 'agent', 'action', 'verify', 'end'])
        self.assertEqual(sorted(node['config']['tool_key'] for node in definition['nodes'] if node['kind'] == 'read'), [POLICY, RECONCILIATION])
        self.assertEqual(next(node for node in definition['nodes'] if node['kind'] == 'action')['config'], {'tool_key': DRAFT})
        self.assertEqual(next(node for node in definition['nodes'] if node['kind'] == 'verify')['config'], {'evaluator': EVALUATOR})

    def test_a_run_names_a_connection_of_the_same_store_and_one_business_day(self):
        version = self.candidate()
        run = self.new_run(version=version)
        self.assertEqual((run.status, run.pack_ref, run.subject), ('pending', PACK, self.subject()))
        refused = (({}, 'invalid_subject'), ({'connection_ref': self.subject()['connection_ref']}, 'invalid_subject'),
                   (self.subject(business_date=5), 'invalid_subject'), (self.subject(extra='x'), 'invalid_subject'),
                   (self.subject(business_date='2026-13-01'), 'invalid_business_date'),
                   (self.subject(business_date='20261109'), 'invalid_business_date'),
                   (self.subject(connection_ref=self.elsewhere_ref), 'subject_unavailable'),      # a connection of another store
                   (self.subject(connection_ref=str(uuid4())), 'subject_unavailable'))
        for subject, code in refused:
            with self.subTest(subject=subject), self.assertRaises(ControlError) as caught:
                self.new_run(subject, version)
            self.assertEqual(caught.exception.code, code)

    def test_the_policy_says_what_is_compared_and_that_the_pack_only_drafts(self):
        self.day_ready()
        policy = self.started()._read_tool(POLICY, str(uuid4()))
        self.assertEqual((policy['evidence_ref'], policy['currency'], policy['timezone'], policy['draft_only'], policy['summary_max_chars']),
                         ('pos-sales-policy@1', 'KRW', 'Asia/Seoul', True, 600))
        self.assertEqual(policy['boundary'], {'invoice_created': False, 'accounting_posted': False, 'automatic_reversal': False,
                                              'message_sent': False})

    def test_the_reconciliation_read_returns_what_the_reconciliation_stored(self):
        job = self.day_ready()
        facts = self.started()._read_tool(RECONCILIATION, str(uuid4()))
        stored = job.result
        self.assertEqual((facts['evidence_ref'], facts['connection_ref'], facts['business_date'], facts['timezone']),
                         (job.public_id, self.connection.public_id, self.day_text, 'Asia/Seoul'))
        self.assertEqual((facts['is_match'], facts['source_complete'], facts['order_count']), (False, True, 4))
        self.assertEqual((facts['provider'], facts['odoo'], facts['unprojected_minor']),
                         (stored['provider'], stored['odoo'], stored['unprojected_minor']))
        self.assertEqual((facts['difference_codes'], facts['difference_count'], facts['differences']),
                         (['not_projected'], 1, stored['differences']))
        self.assertEqual(facts['scope_manifest_hash'], job.scope_manifest_hash)

    def test_a_run_freezes_a_bounded_list_of_differences_and_the_whole_count(self):
        # Thirty completed orders of an item without a product code: none can become a sales order.
        self.collect([past('1%02d' % index, [(3, 1)]) for index in range(30)])
        job = self.reconcile()
        self.assertEqual(job.difference_count, 30)
        run = self.started()
        facts = self.read_both(run)
        reconciliation = facts[RECONCILIATION]
        self.assertEqual((reconciliation['difference_count'], len(reconciliation['differences'])), (30, 20))
        self.assertEqual(reconciliation['differences'], job.result['differences'][:20])
        self.assertEqual(facts[POLICY]['difference_sample'], 20)
        # What the worker sends to the model stays far below its input limit of 8000 bytes.
        self.assertLess(len(json.dumps(facts, ensure_ascii=False).encode()), 4000)
        self.model_call(run)
        self.assertEqual(run._draft(DRAFT, self.note(facts), str(uuid4())).payload['unprojected_minor'], '60000')

    def test_a_day_that_was_not_reconciled_cannot_be_read(self):
        self.collect()
        run = self.started()
        with self.assertRaises(ControlError) as caught:
            run._read_tool(RECONCILIATION, str(uuid4()))
        self.assertEqual(caught.exception.code, 'reconciliation_required')
        self.assertFalse(run.facts)

    def test_a_reconciliation_older_than_the_documents_cannot_be_read(self):
        self.collect()
        self.reconcile()
        self.project_all()                                 # the documents changed after the reconciliation
        run = self.started()
        with self.assertRaises(ControlError) as caught:
            run._read_tool(RECONCILIATION, str(uuid4()))
        self.assertEqual(caught.exception.code, 'reconciliation_stale')
        job = self.reconcile()
        self.assertEqual(run._read_tool(RECONCILIATION, str(uuid4()))['evidence_ref'], job.public_id)

    def test_a_read_is_frozen_at_its_first_value(self):
        self.day_ready()
        run = self.started()
        first = run._read_tool(RECONCILIATION, str(uuid4()))
        newer = self.reconcile()
        self.assertNotEqual(newer.public_id, first['evidence_ref'])
        self.assertEqual(run._read_tool(RECONCILIATION, str(uuid4())), first)

    def test_a_note_that_repeats_the_facts_becomes_a_draft_and_changes_no_document(self):
        self.day_ready()
        run = self.started()
        facts = self.read_both(run)
        self.model_call(run)
        names = ('sale.order', 'stock.move', 'account.move', 'smb.pos.sales.receipt', 'smb.pos.sales.reconcile', 'smb.pack.effect')
        before = {name: self.admin[name].search_count([]) for name in names}
        draft = run._draft(DRAFT, self.note(facts, summary='  코드 없는 상품 주문 1건을 확인해야 합니다.  '), str(uuid4()))
        self.assertEqual((draft.status, draft.tool_key, draft.pack_ref, run.draft_id), ('draft', DRAFT, PACK, draft))
        self.assertEqual(draft.payload, self.note(facts, summary='코드 없는 상품 주문 1건을 확인해야 합니다.'))
        self.assertEqual((draft.payload['verdict'], draft.payload['completed_minor'], draft.payload['sale_minor'],
                          draft.payload['unprojected_minor']), ('needs_review', '11800', '9800', '2000'))
        self.assertEqual({name: self.admin[name].search_count([]) for name in names}, before)

    def test_a_note_that_disagrees_with_the_frozen_facts_is_refused(self):
        self.day_ready()
        run = self.started()
        facts = self.read_both(run)
        self.model_call(run)
        wrong = {'verdict': {'verdict': 'matched'}, 'completed': {'completed_minor': '1'}, 'sale': {'sale_minor': '11800'},
                 'unprojected': {'unprojected_minor': '0'}, 'codes': {'difference_codes': []},
                 'refs': {'evidence_refs': list(reversed(self.note(facts)['evidence_refs']))}, 'empty summary': {'summary': ' '},
                 'long summary': {'summary': 'x' * 601}, 'extra field': {'extra': 'x'}, 'number': {'sale_minor': 9800}}
        for label, changes in wrong.items():
            with self.subTest(label), self.assertRaises(ControlError) as caught:
                run._draft(DRAFT, self.note(facts, **changes), str(uuid4()))
            self.assertEqual(caught.exception.status, 422)
        self.assertFalse(run.draft_id)

    def test_a_matching_note_passes_and_a_later_change_of_the_documents_fails_the_evaluator(self):
        _job, run, _facts, draft = self.drafted()
        evaluation = run._evaluate()
        self.assertEqual((evaluation['passed'], evaluation['evaluator']), (True, EVALUATOR))
        self.assertTrue(all(evaluation['checks'].values()), evaluation)
        self.reconcile()                                   # a repeated reconciliation of unchanged documents changes nothing
        self.assertTrue(run._evaluate()['passed'])
        payload = copy.deepcopy(draft.payload)
        self.sale_of('001').order_line[0].price_unit = 999
        evaluation = run._evaluate()
        self.assertEqual((evaluation['passed'], evaluation['checks']['reconciliation_unchanged'], evaluation['checks']['note_matches']),
                         (False, False, True))
        self.assertEqual(draft.payload, payload)

    def test_without_a_draft_the_evaluator_fails(self):
        self.day_ready()
        run = self.started()
        self.read_both(run)
        evaluation = run._evaluate()
        self.assertEqual((evaluation['passed'], evaluation['checks']['draft_exists']), (False, False))

    def test_a_verified_run_leaves_a_draft_and_asks_for_no_approval_because_nothing_is_sent(self):
        set_live_effects(self.env, True)
        _job, run, _facts, draft = self.drafted(past_orders()[:3])
        self.assertEqual(draft.payload['verdict'], 'matched')
        result = {'verified': True, 'run_ref': run.public_id, 'draft_ref': draft.public_id, 'facts_hash': run.facts_hash,
                  'evaluation': run._evaluate()}
        finished = run._finish('verified', result)
        self.assertEqual((finished.status, finished.draft_id), ('verified', draft))
        self.assertFalse(self.admin['smb.pack.effect'].search([('draft_id', '=', draft.id)]))

    def test_a_run_whose_documents_changed_cannot_be_verified(self):
        _job, run, _facts, draft = self.drafted()
        self.sale_of('002')._action_cancel()
        stale = {'verified': True, 'run_ref': run.public_id, 'draft_ref': draft.public_id, 'facts_hash': run.facts_hash,
                 'evaluation': run._evaluate()}
        with self.assertRaises(ControlError) as caught:
            run._finish('verified', stale)
        self.assertEqual(caught.exception.code, 'evaluation_failed')
        self.assertEqual(run.status, 'running')

    def test_a_worker_of_another_group_or_store_cannot_run_the_pack(self):
        self.day_ready()
        run = self.new_run()
        with self.assertRaises(ControlError) as caught:
            run.with_user(self.worker)._begin('stub', {'sdk': 'fixture'}, str(uuid4()))     # the collection worker is not an Agent worker
        self.assertEqual(caught.exception.code, 'role_forbidden')
        stranger = new_test_user(self.env, login='pos_pack_stranger', groups='agentic_smb.group_smb_worker',
                                 company_id=self.shop.id, company_ids=[Command.set([self.shop.id])])
        with self.assertRaises((ControlError, AccessError)):
            run.with_user(stranger)._begin('stub', {'sdk': 'fixture'}, str(uuid4()))
