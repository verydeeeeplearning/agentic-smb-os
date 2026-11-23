"""Live effects of a tool pack: a draft is proposed, the store owner approves it, and only then can it be sent.

The tests use the sales and settlement pack, whose send tool has no amount, and patch the send handler where an amount is
needed to check delegation limits and budgets. No provider is called here: the executor side is tested with a signed
receipt that the tests write themselves."""

import sys
import time
import traceback
from datetime import datetime, timedelta, timezone
from functools import wraps
from threading import Barrier, Thread
from unittest import mock
from uuid import uuid4

from psycopg2.errors import UniqueViolation

from odoo import Command, SUPERUSER_ID, api
from odoo.exceptions import AccessError
from odoo.http.retrying import retrying
from odoo.modules.registry import Registry
from odoo.tests import new_test_user, tagged
from odoo.tests.common import BaseCase, get_db_name
from odoo.tools import SQL, mute_logger

from odoo.addons.agentic_smb import pack_effect_states as states
from odoo.addons.agentic_smb import tool_pack_contract as contract
from odoo.addons.agentic_smb.models import pack_compiler, pack_handlers
from odoo.addons.agentic_smb.models.control_record import ControlError, digest, now, signature
from odoo.addons.agentic_smb.models.pack_effect import LIVE_SETTING
from odoo.addons.agentic_smb.tests.http_case import SmbHttpCase
from odoo.addons.agentic_smb.tests.pack_settings import set_live_effects, set_receipt_secret, set_tool_packs
from .test_pack_runtime import DRAFT, PACK, assign_pack_accounting
from .test_pack_publish import PublishFixture

SEND = 'send_settlement_note'
COUNTERPARTY = 'settlement-mailbox'


class EffectFixture(PublishFixture):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.executor = new_test_user(cls.env, login='eff_executor', groups='agentic_smb.group_smb_executor', company_id=cls.company.id)
        cls.grantor = new_test_user(cls.env, login='eff_grantor', groups='agentic_smb.group_smb_manager', company_id=cls.company.id)
        cls.store.sudo().member_ids = [Command.link(cls.executor.id), Command.link(cls.grantor.id)]
        set_receipt_secret(cls.env)
        set_live_effects(cls.env, True)

    def effects(self):
        return self.env['smb.pack.effect'].sudo()

    def refused(self, code, function, *args, **kwargs):
        with self.assertRaises(ControlError) as caught:
            function(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)
        return caught.exception

    def proposed(self, scenario='partial_refund'):
        _connection, _run, _facts, draft, _finished = self.finished(scenario)
        effect = self.effects().search([('draft_id', '=', draft.id)])
        self.assertEqual(len(effect), 1)
        return effect

    def finished(self, scenario='partial_refund'):
        _draft, report, candidate = self.candidate()
        trial = self.verified(candidate, scenario=scenario)
        self.assertFalse(self.effects().search_count([('run_id', '=', trial.id)]))
        version = report._publish()
        live = self.verified(version, scenario=scenario)
        connection = self.env['smb.connector.connection'].sudo().search([('public_id', '=', live.subject['connection_ref'])])
        return connection, live, live.facts, live.draft_id, live

    def grant(self, *, limit='100000', actions=(SEND,), counterparties=(COUNTERPARTY,), amount_limit='100000', hours=24, user=None):
        env = self.env_for(user or self.manager)
        budget = env['smb.budget.account']._new(self.store, 'Effect budget ' + uuid4().hex[:6], 'KRW', limit, str(uuid4()))
        delegation = env['smb.delegation']._grant(self.store, budget, list(actions), list(counterparties), amount_limit, hours, str(uuid4()))
        return budget, delegation

    def approve(self, effect, delegation, user=None):
        return effect.with_user(user or self.manager)._approve(delegation, str(uuid4()))

    def approved(self, **options):
        effect = self.proposed()
        budget, delegation = self.grant(**options)
        self.approve(effect, delegation)
        return effect, budget, delegation

    def authorize(self, effect, user=None):
        return effect.with_user(user or self.executor)._authorize()

    def priced(self, amount):
        original = pack_handlers.SEND_HANDLERS[SEND]
        return mock.patch.dict(pack_handlers.SEND_HANDLERS, {SEND: lambda env, draft: dict(original(env, draft), amount_minor=amount)})

    def receipt(self, effect, outcome='confirmed', actual=None, **changes):
        effect = effect.sudo()
        payload = {'effect_ref': effect.public_id, 'dispatch_ref': effect.dispatch_ref, 'payload_hash': effect.payload_hash,
                   'outcome': outcome, 'actual_amount_minor': effect.amount_minor if actual is None and outcome == 'confirmed' else actual or '0',
                   'provider_request_id': 'provider-' + uuid4().hex[:8]}
        payload.update(changes)
        return payload, signature(self.env, payload)

    def receive(self, effect, outcome='confirmed', actual=None, user=None, **changes):
        payload, sign = self.receipt(effect, outcome, actual, **changes)
        return effect.with_user(user or self.executor)._receive(payload, sign)

    def events(self, kind, effect):
        return self.env['smb.control.event'].sudo().search([('kind', '=', kind)]).filtered(lambda e: e.payload.get('effect_ref') == effect.public_id)


class PackEffectContractTest(EffectFixture):
    def test_the_sales_pack_declares_one_send_tool_that_sends_its_draft(self):
        pack = contract.REGISTRY.get(PACK)
        self.assertEqual((pack.send_tool.key, pack.send_tool.sends, pack.send_tool.effect), (SEND, DRAFT, 'external'))
        self.assertEqual(pack.action_tool_keys, (DRAFT,))

    def test_every_send_tool_of_a_generic_pack_has_exactly_one_send_handler(self):
        senders = {pack.send_tool.key for pack in contract.REGISTRY.packs() if pack.runtime == 'generic' and pack.send_tool}
        self.assertEqual(set(pack_handlers.SEND_HANDLERS), senders)

    def test_a_workflow_cannot_hold_the_send_tool(self):
        definition = pack_compiler.template(PACK)
        next(node for node in definition['nodes'] if node['kind'] == 'action')['config'] = {'tool_key': SEND}
        with self.assertRaises(ControlError) as caught:
            pack_compiler.compile_definition(definition)
        self.assertEqual(caught.exception.code, 'pack_node_config')
        self.assertEqual(next(n for n in pack_compiler.template(PACK)['nodes'] if n['kind'] == 'action')['config'], {'tool_key': DRAFT})

    def test_the_agent_run_cannot_draft_or_call_the_send_tool(self):
        _connection, run = self.started()
        facts = self.read_both(run)
        self.model_call(run)
        self.refused('tool_not_in_asset', run._draft, SEND, self.note(facts), str(uuid4()))
        self.refused('tool_not_in_asset', run._read_tool, SEND, str(uuid4()))
        self.assertFalse(self.effects().search([('run_id', '=', run.id)]))

    def test_the_status_values_of_the_model_are_the_states_of_the_table(self):
        selection = self.env['smb.pack.effect']._fields['status'].selection
        self.assertEqual([key for key, _label in selection], list(states.STATES))
        self.assertEqual(dict(selection), dict(states.SELECTION))


class PackEffectGrantTest(EffectFixture):
    def test_a_manager_creates_a_budget_and_the_same_request_returns_the_same_one(self):
        env, key = self.env_for(), str(uuid4())
        budget = env['smb.budget.account']._new(self.store, 'Settlement mail', 'KRW', '50000', key)
        self.assertEqual((budget.currency, budget.limit_minor, budget.reserved_minor, budget.committed_minor, budget.over_limit_minor, budget.revision),
                         ('KRW', '50000', '0', '0', '0', 1))
        self.assertEqual(env['smb.budget.account']._new(self.store, 'Settlement mail', 'KRW', '50000', key), budget)
        self.refused('idempotency_conflict', env['smb.budget.account']._new, self.store, 'Settlement mail', 'KRW', '60000', key)

    def test_a_budget_needs_a_name_a_supported_currency_and_a_positive_limit(self):
        env = self.env_for()
        for name, currency, limit in (('', 'KRW', '1000'), (' ', 'KRW', '1000'), ('x' * 101, 'KRW', '1000'), (5, 'KRW', '1000'),
                                      ('Budget', 'USD', '1000'), ('Budget', 'KRW', '0'), ('Budget', 'KRW', '-1'), ('Budget', 'KRW', 1000),
                                      ('Budget', 'KRW', '1.5')):
            with self.subTest(name=name, currency=currency, limit=limit), self.assertRaises(ControlError) as caught:
                env['smb.budget.account']._new(self.store, name, currency, limit, str(uuid4()))
            self.assertEqual(caught.exception.status, 422)

    def test_only_a_manager_of_the_store_creates_a_budget_or_a_delegation(self):
        self.refused('role_forbidden', self.env_for(self.worker)['smb.budget.account']._new, self.store, 'Budget', 'KRW', '1000', str(uuid4()))
        self.refused('role_forbidden', self.env_for(self.executor)['smb.budget.account']._new, self.store, 'Budget', 'KRW', '1000', str(uuid4()))
        with self.assertRaises((ControlError, AccessError)):
            self.env_for(self.other_manager)['smb.budget.account']._new(self.store, 'Budget', 'KRW', '1000', str(uuid4()))
        budget, _delegation = self.grant()
        self.refused('role_forbidden', self.env_for(self.worker)['smb.delegation']._grant, self.store, budget, [SEND], [COUNTERPARTY], '10', 24, str(uuid4()))
        with self.assertRaises((ControlError, AccessError)):
            self.env_for(self.other_manager)['smb.delegation']._grant(self.store, budget, [SEND], [COUNTERPARTY], '10', 24, str(uuid4()))

    def test_a_delegation_names_tools_counterparties_a_limit_and_a_window(self):
        budget, delegation = self.grant(amount_limit='20000', hours=2)
        self.assertEqual((delegation.permitted_action_keys, delegation.allowed_counterparty_refs, delegation.amount_limit_minor),
                         ([SEND], [COUNTERPARTY], '20000'))
        self.assertEqual((delegation.status, delegation.revision, delegation.grantor_id, delegation.budget_id), ('active', 1, self.manager, budget))
        self.assertEqual(delegation.valid_until - delegation.valid_from, timedelta(hours=2))

    def test_a_delegation_with_a_bad_scope_is_refused(self):
        budget, _delegation = self.grant()
        env = self.env_for()
        for label, actions, counterparties, limit, hours in (
                ('no actions', [], [COUNTERPARTY], '10', 24), ('not a list', SEND, [COUNTERPARTY], '10', 24),
                ('bad action', ['bad action!'], [COUNTERPARTY], '10', 24), ('no counterparties', [SEND], [], '10', 24),
                ('bad counterparty', [SEND], ['x' * 200], '10', 24), ('too many', [SEND] * 21, [COUNTERPARTY], '10', 24),
                ('bad limit', [SEND], [COUNTERPARTY], '-1', 24), ('limit as number', [SEND], [COUNTERPARTY], 10, 24),
                ('no hours', [SEND], [COUNTERPARTY], '10', 0), ('too long', [SEND], [COUNTERPARTY], '10', 24 * 31),
                ('hours as text', [SEND], [COUNTERPARTY], '10', '24'), ('hours as bool', [SEND], [COUNTERPARTY], '10', True)):
            with self.subTest(label), self.assertRaises(ControlError) as caught:
                env['smb.delegation']._grant(self.store, budget, actions, counterparties, limit, hours, str(uuid4()))
            self.assertEqual(caught.exception.status, 422)

    def test_a_delegation_uses_a_budget_of_the_same_store_and_the_same_request_returns_the_same_one(self):
        env = self.env_for()
        elsewhere = self.env_for(self.other_manager)['smb.budget.account']._new(self.other_store, 'Other', 'KRW', '1000', str(uuid4()))
        with self.assertRaises((ControlError, AccessError)):
            env['smb.delegation']._grant(self.store, elsewhere, [SEND], [COUNTERPARTY], '10', 24, str(uuid4()))
        budget, delegation = self.grant()
        key = str(uuid4())
        first = env['smb.delegation']._grant(self.store, budget, [SEND], [COUNTERPARTY], '10', 24, key)
        self.assertEqual(env['smb.delegation']._grant(self.store, budget, [SEND], [COUNTERPARTY], '10', 24, key), first)
        self.refused('idempotency_conflict', env['smb.delegation']._grant, self.store, budget, [SEND], [COUNTERPARTY], '11', 24, key)
        self.assertNotEqual(first, delegation)


class PackEffectProposalTest(EffectFixture):
    def test_a_verified_run_gets_one_pending_effect_that_holds_exactly_what_would_be_sent(self):
        _connection, run, _facts, draft, finished = self.finished()
        trial = run.version_id.pack_evaluation_run_id
        self.refused('published_asset_required', self.env_for()['smb.pack.effect']._propose, trial.draft_id, str(uuid4()))
        effect = self.effects().search([('draft_id', '=', draft.id)])
        self.assertEqual(len(effect), 1)
        self.assertEqual((effect.status, effect.pack_ref, effect.send_tool_key, effect.counterparty_ref, effect.amount_minor, effect.currency),
                         ('pending', PACK, SEND, COUNTERPARTY, '0', 'KRW'))
        self.assertEqual((effect.run_id, effect.draft_hash, effect.payload_hash), (run, draft.payload_hash, digest(effect.payload)))
        self.assertEqual((effect.payload['draft_ref'], effect.payload['draft_hash'], effect.payload['tool_key']), (draft.public_id, draft.payload_hash, SEND))
        message = effect.payload['message']
        for key in ('verdict', 'summary', 'difference_codes', 'captured_minor', 'refunded_minor', 'net_minor', 'evidence_refs'):
            self.assertEqual(message[key], draft.payload[key], key)
        self.assertEqual(message['connection_ref'], run.subject['connection_ref'])
        self.assertTrue(effect.expires_at > effect.proposed_at)
        self.assertFalse(effect.dispatch_ref or effect.delegation_id or effect.budget_id)
        self.assertFalse(effect.receipt_ids)
        self.assertEqual(len(self.events('pack.effect.proposed', effect)), 1)
        finished._finish('verified', dict(finished.result))
        self.assertEqual(self.effects().search_count([('draft_id', '=', draft.id)]), 1)

    def test_nothing_is_proposed_while_live_effects_are_off_or_set_to_anything_but_the_on_value(self):
        for value in (False, '', 'true', 'yes', '2'):
            with self.subTest(value=value):
                set_live_effects(self.env, value)
                _connection, _run, _facts, draft, _finished = self.finished()
                self.assertEqual(self.effects().search_count([('draft_id', '=', draft.id)]), 0)
        self.assertEqual(LIVE_SETTING, 'agentic_smb.live_effects')

    def test_a_manager_proposes_a_verified_draft_once_live_effects_are_on(self):
        set_live_effects(self.env, False)
        _connection, _run, _facts, draft, _finished = self.finished()
        self.refused('live_effects_off', self.env_for()['smb.pack.effect']._propose, draft, str(uuid4()))
        set_live_effects(self.env, True)
        key = str(uuid4())
        effect = self.env_for()['smb.pack.effect']._propose(draft, key)
        self.assertEqual(effect.status, 'pending')
        self.assertEqual(self.env_for()['smb.pack.effect']._propose(draft, key), effect)
        self.assertEqual(self.env_for()['smb.pack.effect']._propose(draft, str(uuid4())), effect)
        self.assertEqual(self.effects().search_count([('draft_id', '=', draft.id)]), 1)

    def test_only_a_manager_of_the_store_proposes_and_only_a_verified_run_has_an_effect(self):
        set_live_effects(self.env, False)
        _connection, _run, _facts, draft, _finished = self.finished()
        set_live_effects(self.env, True)
        self.refused('role_forbidden', self.env_for(self.worker)['smb.pack.effect']._propose, draft.with_user(self.worker), str(uuid4()))
        with self.assertRaises((ControlError, AccessError)):
            self.env_for(self.other_manager)['smb.pack.effect']._propose(draft.with_user(self.other_manager), str(uuid4()))
        _connection, running = self.started()
        facts = self.read_both(running)
        self.model_call(running)
        unfinished = running._draft(DRAFT, self.note(facts), str(uuid4()))
        self.refused('run_not_verified', self.env_for()['smb.pack.effect']._propose, unfinished, str(uuid4()))
        self.assertFalse(self.effects().search([('draft_id', '=', unfinished.id)]))

    def test_an_effect_is_seen_by_its_store_only_and_cannot_be_edited(self):
        effect = self.proposed()
        self.assertEqual(effect.with_user(self.worker).status, 'pending')
        with self.assertRaises(AccessError):
            effect.with_user(self.other_manager).read(['status'])
        with self.assertRaises(AccessError):
            effect.write({'status': 'approved'})
        with self.assertRaises(AccessError):
            effect.unlink()
        with self.assertRaises(AccessError):
            self.env['smb.pack.effect'].create({})

    @mute_logger('odoo.sql_db')
    def test_one_draft_has_at_most_one_effect(self):
        effect = self.proposed()
        with self.assertRaises(UniqueViolation), self.env.cr.savepoint():
            self.env['smb.pack.effect'].sudo()._make(effect.store_id, {
                'draft_id': effect.draft_id.id, 'run_id': effect.run_id.id, 'pack_ref': PACK, 'send_tool_key': SEND,
                'counterparty_ref': COUNTERPARTY, 'amount_minor': '0', 'currency': 'KRW', 'payload': effect.payload,
                'payload_hash': effect.payload_hash, 'draft_hash': effect.draft_hash, 'status': 'pending', 'revision': 1,
                'proposed_at': effect.proposed_at, 'expires_at': effect.expires_at, 'reservation_state': 'none', 'reserved_minor': '0'})


class PackEffectApprovalTest(EffectFixture):
    def test_a_manager_approves_with_a_delegation_and_the_approval_names_who_and_what(self):
        effect = self.proposed()
        budget, delegation = self.grant()
        revision = effect.revision
        approved = self.approve(effect, delegation)
        self.assertEqual((approved.status, approved.decided_by_id, approved.delegation_id, approved.budget_id, approved.revision),
                         ('approved', self.manager, delegation, budget, revision + 1))
        self.assertTrue(approved.decided_at)
        self.assertFalse(approved.dispatch_ref)
        self.assertEqual(len(self.events('pack.effect.approved', effect)), 1)

    def test_approving_again_with_the_same_delegation_changes_nothing_and_another_delegation_is_refused(self):
        effect, _budget, delegation = self.approved()
        revision = effect.revision
        self.assertEqual(self.approve(effect, delegation).revision, revision)
        self.assertEqual(len(self.events('pack.effect.approved', effect)), 1)
        _other_budget, other = self.grant()
        self.refused('effect_transition_invalid', self.approve, effect, other)
        self.assertEqual(effect.delegation_id, delegation)

    def test_a_delegation_that_does_not_cover_the_effect_is_refused_and_nothing_changes(self):
        self.enterContext(self.priced('30000'))
        for label, options, code in (
                ('tool', {'actions': ('other_tool',)}, 'delegation_scope'),
                ('counterparty', {'counterparties': ('someone-else',)}, 'delegation_scope'),
                ('amount limit', {'amount_limit': '20000'}, 'delegation_limit'),
                ('budget', {'limit': '10000'}, 'budget_exhausted')):
            with self.subTest(label):
                effect = self.proposed()
                _budget, delegation = self.grant(**options)
                self.refused(code, self.approve, effect, delegation)
                self.assertEqual((effect.status, effect.delegation_id), ('pending', self.env['smb.delegation']))

    def test_a_revoked_expired_or_ungranted_delegation_is_refused(self):
        effect = self.proposed()
        _budget, revoked = self.grant()
        revoked.with_user(self.manager)._revoke(revoked.revision, 'unit test')
        self.refused('delegation_required', self.approve, effect, revoked)
        _budget, expired = self.grant()
        stamp = now(self.env)
        expired.sudo()._set({'valid_from': stamp - timedelta(hours=2), 'valid_until': stamp - timedelta(hours=1)})
        self.refused('delegation_required', self.approve, effect, expired)
        _budget, demoted = self.grant(user=self.grantor)
        self.grantor.sudo().write({'group_ids': [Command.unlink(self.env.ref('agentic_smb.group_smb_manager').id)]})
        self.refused('grantor_permission_revoked', self.approve, effect, demoted)
        self.assertEqual(effect.status, 'pending')

    def test_only_a_manager_of_the_same_store_approves_and_only_with_a_delegation_of_that_store(self):
        effect = self.proposed()
        _budget, delegation = self.grant()
        for user in (self.worker, self.executor):
            self.refused('role_forbidden', self.approve, effect, delegation, user)
        with self.assertRaises((ControlError, AccessError)):
            self.approve(effect, delegation, self.other_manager)
        other_budget = self.env_for(self.other_manager)['smb.budget.account']._new(self.other_store, 'Other', 'KRW', '1000', str(uuid4()))
        other = self.env_for(self.other_manager)['smb.delegation']._grant(self.other_store, other_budget, [SEND], [COUNTERPARTY], '10', 24, str(uuid4()))
        with self.assertRaises((ControlError, AccessError)):
            self.approve(effect, other)
        self.assertEqual(effect.status, 'pending')

    def test_a_declined_or_withdrawn_effect_can_never_be_approved_or_sent(self):
        _budget, delegation = self.grant()
        declined = self.proposed()
        declined.with_user(self.manager)._decline('Not needed.', str(uuid4()))
        self.assertEqual((declined.status, declined.decision_reason), ('declined', 'Not needed.'))
        self.refused('effect_transition_invalid', self.approve, declined, delegation)
        self.refused('effect_not_approved', self.authorize, declined)
        withdrawn = self.proposed()
        withdrawn.with_user(self.manager)._withdraw('Changed mind.', str(uuid4()))
        self.assertEqual(withdrawn.status, 'withdrawn')
        self.refused('effect_transition_invalid', self.approve, withdrawn, delegation)

    def test_an_approval_can_be_withdrawn_before_the_send_and_then_nothing_is_sent(self):
        effect, _budget, _delegation = self.approved()
        effect.with_user(self.manager)._withdraw('Wrong counterparty.', str(uuid4()))
        self.assertEqual(effect.status, 'withdrawn')
        self.refused('effect_not_approved', self.authorize, effect)
        self.assertFalse(effect.dispatch_ref)

    def test_only_a_manager_declines_or_withdraws(self):
        effect = self.proposed()
        for user in (self.worker, self.executor):
            self.refused('role_forbidden', effect.with_user(user)._decline, 'x', str(uuid4()))
            self.refused('role_forbidden', effect.with_user(user)._withdraw, 'x', str(uuid4()))
        with self.assertRaises((ControlError, AccessError)):
            effect.with_user(self.other_manager)._decline('x', str(uuid4()))
        self.assertEqual(effect.status, 'pending')

    def test_a_reason_must_be_text(self):
        effect = self.proposed()
        for reason in (None, 5, ''):
            with self.subTest(reason=reason), self.assertRaises(ControlError) as caught:
                effect.with_user(self.manager)._decline(reason, str(uuid4()))
            self.assertEqual(caught.exception.status, 422)

    def test_an_effect_that_waited_too_long_expires_instead_of_being_approved(self):
        effect = self.proposed()
        _budget, delegation = self.grant()
        effect._set({'expires_at': now(self.env) - timedelta(minutes=1)})
        expired = self.approve(effect, delegation)
        self.assertEqual((expired.status, expired.delegation_id), ('expired', self.env['smb.delegation']))
        self.assertEqual(len(self.events('pack.effect.expired', effect)), 1)


class PackEffectAuthorizeTest(EffectFixture):
    def test_nothing_is_authorized_without_an_approval(self):
        for state in sorted(states.STATES):
            if state in ('approved', 'dispatched', 'unknown', 'expired'):
                continue
            with self.subTest(state=state):
                effect = self.proposed()
                effect._set({'status': state})
                self.refused('effect_not_approved', self.authorize, effect)
                self.assertFalse(effect.dispatch_ref)
                self.assertEqual(effect.status, state)

    def test_an_expired_effect_is_never_authorized(self):
        effect, _budget, _delegation = self.approved()
        effect._set({'expires_at': now(self.env) - timedelta(minutes=1)})
        ticket = self.authorize(effect)
        self.assertEqual((ticket['status'], ticket['send_allowed']), ('expired', False))
        self.assertEqual(effect.status, 'expired')
        self.assertFalse(effect.dispatch_ref)
        self.assertEqual((self.authorize(effect)['status'], self.authorize(effect)['send_allowed']), ('expired', False))

    def test_an_approved_effect_is_authorized_once_and_the_ticket_carries_what_was_approved(self):
        effect, _budget, delegation = self.approved()
        ticket = self.authorize(effect)
        self.assertEqual((effect.status, ticket['status'], ticket['send_allowed']), ('dispatched', 'dispatched', True))
        self.assertEqual((ticket['effect_ref'], ticket['payload'], ticket['payload_hash']), (effect.public_id, effect.payload, effect.payload_hash))
        self.assertEqual((ticket['dispatch_ref'], ticket['idempotency_key']), (effect.dispatch_ref, effect.public_id))
        self.assertTrue(ticket['dispatch_token'] and ticket['same_request_retry_supported'])
        self.assertNotIn(ticket['dispatch_token'], str(effect.read()))
        again = self.authorize(effect)
        self.assertEqual((again['dispatch_ref'], again['dispatch_token'], again['send_allowed'], again['status']),
                         (ticket['dispatch_ref'], ticket['dispatch_token'], False, 'dispatched'))
        self.assertEqual(len(self.events('pack.effect.dispatch_authorized', effect)), 1)
        self.assertEqual(effect.delegation_id, delegation)

    def test_authorizing_reserves_the_amount_once_in_the_shared_budget(self):
        self.enterContext(self.priced('30000'))
        effect, budget, _delegation = self.approved(limit='50000')
        self.assertEqual((budget.reserved_minor, effect.reservation_state), ('0', 'none'))
        self.authorize(effect)
        self.authorize(effect)
        self.assertEqual((budget.sudo().reserved_minor, budget.sudo().committed_minor, effect.reservation_state, effect.reserved_minor),
                         ('30000', '0', 'held', '30000'))

    def test_a_second_effect_cannot_use_money_that_the_first_one_holds(self):
        self.enterContext(self.priced('30000'))
        first, second = self.proposed(), self.proposed()
        budget, delegation = self.grant(limit='50000')
        self.approve(first, delegation)
        self.approve(second, delegation)
        self.authorize(first)
        self.refused('budget_exhausted', self.authorize, second)
        self.assertEqual((second.status, second.reservation_state, budget.sudo().reserved_minor), ('approved', 'none', '30000'))

    def test_only_the_executor_of_the_store_authorizes(self):
        effect, _budget, _delegation = self.approved()
        for user in (self.manager, self.worker):
            self.refused('role_forbidden', self.authorize, effect, user)
        outsider = new_test_user(self.env, login='eff_executor_outsider', groups='agentic_smb.group_smb_executor', company_id=self.company.id)
        with self.assertRaises((ControlError, AccessError)):
            self.authorize(effect, outsider)
        self.assertEqual(effect.status, 'approved')

    def test_live_effects_must_still_be_on(self):
        effect, _budget, _delegation = self.approved()
        set_live_effects(self.env, False)
        error = self.refused('live_effects_off', self.authorize, effect)
        self.assertEqual(error.status, 403)
        self.assertEqual((effect.status, effect.dispatch_ref), ('approved', False))
        set_live_effects(self.env, True)
        self.assertTrue(self.authorize(effect)['send_allowed'])

    def test_the_pack_must_still_be_enabled(self):
        effect, _budget, _delegation = self.approved()
        set_tool_packs(self.env, [])
        error = self.refused('tool_pack_not_enabled', self.authorize, effect)
        self.assertEqual(error.status, 403)
        self.assertEqual(effect.status, 'approved')
        set_tool_packs(self.env, None)
        self.assertTrue(self.authorize(effect)['send_allowed'])

    def test_a_draft_or_an_effect_that_changed_after_the_approval_is_not_sent(self):
        effect, _budget, _delegation = self.approved()
        self.env.cr.execute('UPDATE smb_tool_draft SET payload_hash = %s WHERE id = %s', ['0' * 64, effect.draft_id.id])
        effect.draft_id.invalidate_recordset()
        self.refused('effect_payload_changed', self.authorize, effect)
        self.assertEqual((effect.status, effect.dispatch_ref), ('approved', False))
        other, _budget, _delegation = self.approved()
        other._set({'payload': dict(other.payload, message=dict(other.payload['message'], summary='changed after approval'))})
        self.refused('effect_payload_changed', self.authorize, other)
        third, _budget, _delegation = self.approved()
        self.env.cr.execute('UPDATE smb_tool_draft SET payload = payload || %s::jsonb WHERE id = %s', ['{"summary": "edited"}', third.draft_id.id])
        third.draft_id.invalidate_recordset()
        self.refused('effect_payload_changed', self.authorize, third)

    def test_a_delegation_revoked_after_the_approval_stops_the_send(self):
        effect, _budget, delegation = self.approved()
        delegation.with_user(self.manager)._revoke(delegation.revision, 'revoked after approval')
        self.refused('delegation_required', self.authorize, effect)
        self.assertEqual((effect.status, effect.dispatch_ref), ('approved', False))

    def test_a_delegation_that_ran_out_stops_the_send(self):
        effect, _budget, delegation = self.approved()
        stamp = now(self.env)
        delegation.sudo()._set({'valid_from': stamp - timedelta(hours=2), 'valid_until': stamp - timedelta(hours=1)})
        self.refused('delegation_required', self.authorize, effect)

    def test_a_grantor_who_is_no_longer_a_manager_of_the_store_stops_the_send(self):
        effect = self.proposed()
        _budget, delegation = self.grant(user=self.grantor)
        self.approve(effect, delegation)
        self.store.sudo().write({'member_ids': [Command.unlink(self.grantor.id)]})
        self.refused('grantor_permission_revoked', self.authorize, effect)
        self.assertEqual(effect.status, 'approved')

    def test_a_budget_lowered_after_the_approval_stops_the_send(self):
        self.enterContext(self.priced('30000'))
        effect, budget, _delegation = self.approved()
        budget.with_user(self.manager)._set_limit('10000')
        self.refused('budget_exhausted', self.authorize, effect)
        self.assertEqual((effect.status, effect.reservation_state, budget.sudo().reserved_minor), ('approved', 'none', '0'))


class PackEffectResultTest(EffectFixture):
    def dispatched(self, amount=None):
        if amount:
            self.enterContext(self.priced(amount))
        effect, budget, delegation = self.approved(limit='50000')
        self.authorize(effect)
        return effect, budget, delegation

    def test_a_confirmed_receipt_ends_the_effect_and_commits_the_amount(self):
        effect, budget, _delegation = self.dispatched('30000')
        result = self.receive(effect)
        self.assertEqual((result.status, result.reservation_state), ('confirmed', 'committed'))
        self.assertEqual((budget.sudo().reserved_minor, budget.sudo().committed_minor), ('0', '30000'))
        receipts = effect.receipt_ids
        self.assertEqual(len(receipts), 1)
        self.assertEqual((receipts.payload['outcome'], receipts.payload['payload_hash']), ('confirmed', effect.payload_hash))
        self.assertTrue(receipts.receipt_hash and receipts.received_at)
        self.assertEqual(len(self.events('pack.effect.confirmed', effect)), 1)

    def test_the_same_receipt_again_changes_nothing(self):
        effect, _budget, _delegation = self.dispatched()
        payload, sign = self.receipt(effect)
        effect.with_user(self.executor)._receive(payload, sign)
        revision = effect.revision
        self.assertEqual(effect.with_user(self.executor)._receive(payload, sign).revision, revision)
        self.assertEqual(len(effect.receipt_ids), 1)

    def test_a_rejected_receipt_releases_the_reservation(self):
        effect, budget, _delegation = self.dispatched('30000')
        self.assertEqual(budget.sudo().reserved_minor, '30000')
        result = self.receive(effect, 'rejected')
        self.assertEqual((result.status, result.reservation_state), ('rejected', 'released'))
        self.assertEqual((budget.sudo().reserved_minor, budget.sudo().committed_minor), ('0', '0'))
        other, _budget, _delegation = self.dispatched()
        self.refused('invalid_evidence', self.receive, other, 'rejected', '5')

    def test_a_receipt_of_a_lost_response_is_taken_from_the_unknown_state(self):
        effect, budget, _delegation = self.dispatched('30000')
        unknown = effect.with_user(self.executor)._unknown()
        self.assertEqual(unknown.status, 'unknown')
        self.assertEqual(effect.with_user(self.executor)._unknown().revision, unknown.revision)
        ticket = self.authorize(effect)
        self.assertEqual((ticket['status'], ticket['send_allowed']), ('unknown', False))
        self.assertEqual(self.receive(effect).status, 'confirmed')
        self.assertEqual(budget.sudo().committed_minor, '30000')

    def test_an_amount_that_differs_from_the_approval_is_confirmed_but_flagged(self):
        effect, budget, _delegation = self.dispatched('30000')
        result = self.receive(effect, 'confirmed', '31000')
        self.assertEqual((result.status, result.policy_violation), ('confirmed', 'actual_amount_mismatch'))
        self.assertEqual((budget.sudo().committed_minor, budget.sudo().reserved_minor), ('31000', '0'))

    def test_a_different_receipt_after_the_end_is_kept_and_flagged_without_moving_money(self):
        effect, budget, _delegation = self.dispatched('30000')
        self.receive(effect)
        result = self.receive(effect, 'rejected')
        self.assertEqual((result.status, result.policy_violation, len(effect.receipt_ids)), ('confirmed', 'conflicting_evidence', 2))
        self.assertEqual((budget.sudo().committed_minor, budget.sudo().reserved_minor), ('30000', '0'))

    def test_a_receipt_must_be_signed_and_must_name_this_effect_and_this_dispatch(self):
        effect, _budget, _delegation = self.dispatched()
        payload, _sign = self.receipt(effect)
        self.refused('evidence_signature', effect.with_user(self.executor)._receive, payload, '0' * 64)
        self.refused('evidence_signature', effect.with_user(self.executor)._receive, payload, 5)
        for key in ('effect_ref', 'dispatch_ref', 'payload_hash'):
            changed = dict(payload, **{key: 'other-' + uuid4().hex})
            self.refused('evidence_scope', effect.with_user(self.executor)._receive, changed, signature(self.env, changed))
        self.assertEqual((effect.status, len(effect.receipt_ids)), ('dispatched', 0))

    def test_a_receipt_with_the_wrong_shape_is_refused(self):
        effect, _budget, _delegation = self.dispatched()
        payload, _sign = self.receipt(effect)
        for label, changed in (('missing', {k: v for k, v in payload.items() if k != 'outcome'}), ('extra', dict(payload, extra='x')),
                               ('outcome', dict(payload, outcome='done')), ('amount number', dict(payload, actual_amount_minor=0)),
                               ('provider id', dict(payload, provider_request_id='bad id!'))):
            with self.subTest(label), self.assertRaises(ControlError) as caught:
                effect.with_user(self.executor)._receive(changed, signature(self.env, changed))
            self.assertEqual(caught.exception.status, 422)
        self.refused('invalid_evidence', effect.with_user(self.executor)._receive, 'text', 'x')

    def test_no_receipt_is_taken_before_the_send_was_authorized(self):
        effect, _budget, _delegation = self.approved()
        payload = {'effect_ref': effect.public_id, 'dispatch_ref': str(uuid4()), 'payload_hash': effect.payload_hash, 'outcome': 'confirmed',
                   'actual_amount_minor': '0', 'provider_request_id': 'early'}
        with self.assertRaises(ControlError):
            effect.with_user(self.executor)._receive(payload, signature(self.env, payload))
        self.assertEqual((effect.status, len(effect.receipt_ids)), ('approved', 0))

    def test_only_the_executor_reports_results(self):
        effect, _budget, _delegation = self.dispatched()
        payload, sign = self.receipt(effect)
        for user in (self.manager, self.worker):
            self.refused('role_forbidden', effect.with_user(user)._receive, payload, sign)
            self.refused('role_forbidden', effect.with_user(user)._unknown)

    def test_an_ended_effect_accepts_no_move_and_a_result_needs_a_send(self):
        effect, _budget, _delegation = self.dispatched()
        self.receive(effect)
        self.refused('effect_transition_invalid', effect.with_user(self.executor)._unknown)
        self.refused('effect_transition_invalid', effect.with_user(self.manager)._withdraw, 'late', str(uuid4()))
        self.refused('effect_transition_invalid', effect.with_user(self.manager)._decline, 'late', str(uuid4()))
        approved, _budget, _delegation = self.approved()
        self.refused('effect_transition_invalid', approved.with_user(self.executor)._unknown)

    def test_a_receipt_cannot_be_edited_or_deleted(self):
        effect, _budget, _delegation = self.dispatched()
        self.receive(effect)
        receipt = effect.receipt_ids
        with self.assertRaises(AccessError):
            receipt.write({'receipt_hash': 'x'})
        with self.assertRaises(AccessError):
            receipt.unlink()
        with self.assertRaises(ValueError):
            receipt._set({'receipt_hash': 'x'})
        self.assertEqual(receipt.with_user(self.worker).payload['outcome'], 'confirmed')
        with self.assertRaises(AccessError):
            receipt.with_user(self.other_manager).read(['payload'])


def registry_lock_released(test):
    """Let the test's own threads finish their transactions.

    Odoo's test runner holds ``Registry._lock`` in the test thread for the whole run, and a commit, a rollback or a cursor
    close looks the registry up under that lock. A thread that waited for a row lock would then wait for the end of the
    run. The lock is given up for the length of one test and taken back, with the same depth, when the test is over."""
    @wraps(test)
    def wrapper(self):
        lock = Registry._lock
        if not lock._is_owned():
            return test(self)
        state = lock._release_save()
        try:
            return test(self)
        finally:
            lock._acquire_restore(state)
    return wrapper


def seed_chain(env, store, version, tag, requester):
    """A verified run with a draft and a pending effect, written directly so a committed test needs no POS data."""
    note = {'verdict': 'matched', 'summary': 'fixture ' + tag, 'difference_codes': [], 'captured_minor': '10000', 'refunded_minor': '0',
            'net_minor': '10000', 'evidence_refs': ['settlement-policy@1', 'job-' + tag]}
    run = env['smb.pack.run']._make(store, {'version_id': version.id, 'pack_ref': PACK, 'subject': {'connection_ref': 'connection-' + tag},
                                            'requested_by_id': requester.id,
                                            'status': 'verified', 'profile': {'version': 'fixture'}, 'max_calls': 2, 'facts_hash': digest({}),
                                            'started_at': now(env), 'finished_at': now(env)})
    draft = env['smb.tool.draft']._make(store, {'run_id': run.id, 'pack_ref': PACK, 'tool_key': DRAFT, 'payload': note,
                                                'payload_hash': digest(note), 'status': 'draft', 'created_at': now(env)})
    run._set({'draft_id': draft.id})
    return env['smb.pack.effect']._open(draft)


@tagged('-at_install', 'post_install')
class PackEffectConcurrencyTest(BaseCase):
    def committed(self, count, limit='50000', amount='30000'):
        """Committed data for real concurrent transactions. The cleanup removes all of it and puts the settings back."""
        registry, suffix = Registry(get_db_name()), uuid4().hex
        # A new process may still hold the registry sequence of an earlier signal. Odoo would then rebuild the registry at
        # the first environment, which it forbids while tests run, so take over the database's current sequence first.
        with registry.cursor() as cr:
            registry.registry_sequence = registry.get_sequences(cr)[0]
        self.enterContext(mock.patch.dict(pack_handlers.SEND_HANDLERS, {SEND: self.priced(amount)}))
        keys = (LIVE_SETTING, 'agentic_smb.i2_receipt_secret', 'agentic_smb.tool_packs')
        with registry.cursor() as cr:
            parameters = api.Environment(cr, SUPERUSER_ID, {})['ir.config_parameter'].sudo()
            # None means the setting did not exist, so the cleanup deletes it again instead of leaving an empty one behind.
            original = {key: (parameters.search([('key', '=', key)]).value if parameters.search([('key', '=', key)]) else None) for key in keys}

        def restore_settings():
            with registry.cursor() as cr:
                parameters = api.Environment(cr, SUPERUSER_ID, {})['ir.config_parameter'].sudo()
                for key, value in original.items():
                    record = parameters.search([('key', '=', key)])
                    if value is None:
                        record.unlink()
                    elif record:
                        record.write({'value': value})
        # Registered first, so it runs last, and it runs even when the removal of the rows fails.
        self.addCleanup(restore_settings)
        with registry.cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {})
            parameters = env['ir.config_parameter'].sudo()
            for key, value in zip(keys, ('1', 'concurrency-key', '')):
                record = parameters.search([('key', '=', key)])
                record.write({'value': value}) if record else parameters.create({'key': key, 'value': value})
            manager = new_test_user(env, login='eff_race_manager_' + suffix, groups='agentic_smb.group_smb_manager')
            executor = new_test_user(env, login='eff_race_executor_' + suffix, groups='agentic_smb.group_smb_executor')
            users, partners = [manager.id, executor.id], [manager.partner_id.id, executor.partner_id.id]
            store = env['smb.store'].with_user(manager).create({'name': suffix, 'member_ids': [Command.link(executor.id)]})
            assignment = assign_pack_accounting(env, manager, store)
            assignment_id, template_id = assignment.id, assignment.template_id.id
            store_id, company_id = store.id, store.company_id.id
            version = env['smb.agent.version']._make(store, {'name': suffix, 'definition': {'fixture': suffix}, 'artifact_hash': digest(suffix),
                                                            'execution_mode': 'pack_draft', 'publication_kind': 'evaluation_candidate'})
            manager_env = env['smb.budget.account'].with_user(manager).env
            budget = manager_env['smb.budget.account']._new(store, suffix, 'KRW', limit, str(uuid4()))
            delegation = manager_env['smb.delegation']._grant(store, budget, [SEND], [COUNTERPARTY], '100000', 24, str(uuid4()))
            effect_ids = []
            for index in range(count):
                effect = seed_chain(env, store, version, f'{suffix[:8]}{index}', manager)
                effect.with_user(manager)._approve(delegation.with_user(manager), str(uuid4()))
                effect_ids.append(effect.id)
            ids = {'manager': manager.id, 'executor': executor.id, 'delegation': delegation.id, 'budget': budget.id}

        def cleanup():
            with registry.cursor() as cr:
                cr.execute('UPDATE smb_pack_run SET draft_id=NULL WHERE store_id=%s', [store_id])
                for table in ('smb_pack_effect_receipt', 'smb_pack_effect', 'smb_tool_draft', 'smb_pack_run', 'smb_control_request', 'smb_control_event'):
                    cr.execute(SQL('DELETE FROM %s WHERE store_id=%s', SQL.identifier(table), store_id))
                cr.execute('UPDATE smb_agent_deployment SET active_snapshot_id=NULL WHERE store_id=%s', [store_id])
                for table in ('smb_delegation', 'smb_budget_account', 'smb_agent_version'):
                    cr.execute(SQL('DELETE FROM %s WHERE store_id=%s', SQL.identifier(table), store_id))
                cr.execute('UPDATE smb_config_item SET current_revision_id=NULL WHERE store_id=%s', [store_id])
                for table in ('smb_config_revision', 'smb_config_item'):
                    cr.execute(SQL('DELETE FROM %s WHERE store_id=%s', SQL.identifier(table), store_id))
                cr.execute('DELETE FROM smb_role_assignment WHERE id=%s', [assignment_id])
                cr.execute('DELETE FROM smb_role_template WHERE id=%s', [template_id])
                cr.execute('DELETE FROM smb_store_user_rel WHERE store_id=%s', [store_id])
                cr.execute('DELETE FROM smb_store WHERE id=%s', [store_id])
                env = api.Environment(cr, SUPERUSER_ID, {})
                env['res.users'].browse(users).unlink()
                env['res.partner'].browse(partners).unlink()
        self.addCleanup(cleanup)
        return registry, {'store': store_id, 'company': company_id, 'effects': effect_ids, **ids}

    @staticmethod
    def priced(amount):
        original = pack_handlers.SEND_HANDLERS[SEND]
        return lambda env, draft: dict(original(env, draft), amount_minor=amount)

    def spawn(self, registry, info, user, function, barrier=None):
        """Run ``function(env)`` in a thread, in a transaction of its own, with the retry Odoo applies to a request.

        The cursor and the environment are made here, in the test thread. Odoo holds the registry lock for the whole test
        run, so a thread that made its own environment would wait until the run is over."""
        cr = registry.cursor()
        env = api.Environment(cr, info[user], {'allowed_company_ids': [info['company']]})
        attempts = []

        def attempt():
            attempts.append(1)
            if barrier is not None and len(attempts) == 1:
                barrier.wait(10)
            return function(env)

        def work():
            try:
                return retrying(attempt, env, close_on_commit=False)
            finally:
                cr.close()
        return self.threaded(work)

    def waiting_for_a_lock(self, registry, timeout=20):
        deadline = time.time() + timeout
        with registry.cursor() as cr:
            while time.time() < deadline:
                cr.execute("SELECT count(*) FROM pg_stat_activity WHERE datname = current_database() AND wait_event_type = 'Lock'")
                if cr.fetchone()[0]:
                    return True
                time.sleep(0.05)
        return False

    def state(self, registry, info, index=0):
        with registry.cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {})
            effect = env['smb.pack.effect'].browse(info['effects'][index])
            return {'status': effect.status, 'dispatch_ref': effect.dispatch_ref, 'reserved': env['smb.budget.account'].browse(info['budget']).reserved_minor,
                    'delegation': env['smb.delegation'].browse(info['delegation']).status}

    def joined(self, *threads, timeout=40):
        for thread in threads:
            thread.join(timeout)
        stuck = [thread for thread in threads if thread.is_alive()]
        if stuck:
            frames = sys._current_frames()
            stacks = [''.join(traceback.format_stack(frames[thread.ident])) for thread in stuck if thread.ident in frames]
            self.fail(f'threads still running after {timeout}s:\n' + '\n'.join(stacks))

    def threaded(self, function):
        box = {}

        def target():
            try:
                box['result'] = function()
            except Exception as error:  # noqa: BLE001 - the test reads the error the request would have returned
                box['error'] = error
        thread = Thread(target=target)
        thread.start()
        return thread, box

    def authorize_effect(self, info, index=0):
        return lambda env: env['smb.pack.effect'].browse(info['effects'][index])._authorize()

    @mute_logger('odoo.sql_db')
    @registry_lock_released
    def test_a_revoke_that_commits_first_stops_a_send_that_was_waiting_for_the_delegation(self):
        registry, info = self.committed(1)
        with registry.cursor() as revoke_cr:
            revoke_env = api.Environment(revoke_cr, info['manager'], {'allowed_company_ids': [info['company']]})
            delegation = revoke_env['smb.delegation'].browse(info['delegation'])
            delegation._revoke(delegation.revision, 'race')
            thread, box = self.spawn(registry, info, 'executor', self.authorize_effect(info))
            self.assertTrue(self.waiting_for_a_lock(registry), 'the authorization should wait for the delegation row: %s' % box)
            revoke_cr.commit()
        self.joined(thread)
        self.assertIsInstance(box.get('error'), ControlError, box)
        self.assertEqual(box['error'].code, 'delegation_required')
        self.assertEqual(self.state(registry, info), {'status': 'approved', 'dispatch_ref': False, 'reserved': '0', 'delegation': 'revoked'})

    @mute_logger('odoo.sql_db')
    @registry_lock_released
    def test_a_send_that_commits_first_is_kept_and_the_revoke_that_waited_comes_after_it(self):
        registry, info = self.committed(1)
        with registry.cursor() as auth_cr:
            auth_env = api.Environment(auth_cr, info['executor'], {'allowed_company_ids': [info['company']]})
            ticket = auth_env['smb.pack.effect'].browse(info['effects'][0])._authorize()
            self.assertTrue(ticket['send_allowed'])

            def revoke(env):
                delegation = env['smb.delegation'].browse(info['delegation'])
                return delegation._revoke(delegation.revision, 'race').status
            thread, box = self.spawn(registry, info, 'manager', revoke)
            self.assertTrue(self.waiting_for_a_lock(registry), 'the revoke should wait for the delegation row: %s' % box)
            auth_cr.commit()
        self.joined(thread)
        self.assertNotIn('error', box)
        state = self.state(registry, info)
        self.assertEqual((state['status'], state['delegation'], state['reserved']), ('dispatched', 'revoked', '30000'))
        self.assertEqual(state['dispatch_ref'], ticket['dispatch_ref'])

    @mute_logger('odoo.sql_db')
    @registry_lock_released
    def test_two_overlapping_authorizations_of_one_approval_send_once(self):
        registry, info = self.committed(1)
        barrier = Barrier(2)
        first, first_box = self.spawn(registry, info, 'executor', self.authorize_effect(info), barrier)
        second, second_box = self.spawn(registry, info, 'executor', self.authorize_effect(info), barrier)
        self.joined(first, second)
        self.assertNotIn('error', first_box)
        self.assertNotIn('error', second_box)
        tickets = [first_box['result'], second_box['result']]
        self.assertEqual(sorted(ticket['send_allowed'] for ticket in tickets), [False, True])
        self.assertEqual(tickets[0]['dispatch_ref'], tickets[1]['dispatch_ref'])
        state = self.state(registry, info)
        self.assertEqual((state['status'], state['reserved'], state['dispatch_ref']), ('dispatched', '30000', tickets[0]['dispatch_ref']))
        with registry.cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {})
            events = env['smb.control.event'].search([('kind', '=', 'pack.effect.dispatch_authorized')]).filtered(
                lambda e: e.payload.get('effect_ref') == env['smb.pack.effect'].browse(info['effects'][0]).public_id)
            self.assertEqual(len(events), 1)

    @mute_logger('odoo.sql_db')
    @registry_lock_released
    def test_two_effects_that_do_not_fit_the_budget_together_send_only_one(self):
        registry, info = self.committed(2, limit='50000', amount='30000')
        barrier = Barrier(2)
        threads = [self.spawn(registry, info, 'executor', self.authorize_effect(info, index), barrier) for index in (0, 1)]
        self.joined(*(thread for thread, _box in threads))
        boxes = [box for _thread, box in threads]
        sent = [box for box in boxes if 'result' in box]
        refused = [box for box in boxes if 'error' in box]
        self.assertEqual((len(sent), len(refused)), (1, 1), boxes)
        self.assertEqual(refused[0]['error'].code, 'budget_exhausted')
        self.assertTrue(sent[0]['result']['send_allowed'])
        statuses = sorted(self.state(registry, info, index)['status'] for index in (0, 1))
        self.assertEqual(statuses, ['approved', 'dispatched'])
        self.assertEqual(self.state(registry, info)['reserved'], '30000')


@tagged('-at_install', 'post_install')
class PackEffectHttpTest(SmbHttpCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.manager = new_test_user(cls.env, login='eff_http_manager', groups='agentic_smb.group_smb_manager')
        cls.worker = new_test_user(cls.env, login='eff_http_worker', groups='agentic_smb.group_smb_worker')
        cls.executor = new_test_user(cls.env, login='eff_http_executor', groups='agentic_smb.group_smb_executor')
        cls.outsider = new_test_user(cls.env, login='eff_http_outsider', groups='agentic_smb.group_smb_executor')
        expiry = datetime.now() + timedelta(days=1)
        cls.keys = {name: user.env['res.users.apikeys'].with_user(user)._generate('smb_control', 'effect ' + name, expiry)
                    for name, user in (('manager', cls.manager), ('worker', cls.worker), ('executor', cls.executor), ('outsider', cls.outsider))}
        cls.store = cls.env['smb.store'].with_user(cls.manager).create(
            {'name': 'Effect HTTP store', 'member_ids': [Command.link(cls.worker.id), Command.link(cls.executor.id)]})
        assign_pack_accounting(cls.env, cls.manager, cls.store)
        set_tool_packs(cls.env, None)
        set_live_effects(cls.env, True)
        set_receipt_secret(cls.env, 'effect-http-key')
        version = cls.env['smb.agent.version']._make(cls.store, {'name': 'Effect HTTP', 'definition': {'fixture': 'http'}, 'artifact_hash': digest('http'),
                                                                 'execution_mode': 'pack_draft', 'publication_kind': 'evaluation_candidate'})
        cls.effect = seed_chain(cls.env, cls.store, version, 'http', cls.manager)

    def call(self, area, reference, action, body=None, *, who='manager', key=None):
        response = self.url_open(f'/smb/v1/{area}/{reference}/{action}',
                                 json={'jsonrpc': '2.0', 'method': 'call', 'params': body or {}, 'id': 1},
                                 headers={'Authorization': 'Bearer ' + self.keys[who], 'Idempotency-Key': key or str(uuid4())})
        packet = response.json()
        self.assertNotIn('error', packet)
        return packet['result']

    def test_the_owner_grants_approves_and_the_executor_sends_and_reports_through_the_routes(self):
        ref = self.effect.public_id
        budget = self.call('packs/stores', self.store.public_id, 'budget', {'name': 'HTTP mail', 'currency': 'KRW', 'limit_minor': '50000'})
        self.assertTrue(budget['ok'], budget.get('error'))
        delegation = self.call('packs/stores', self.store.public_id, 'delegation', {
            'budget_ref': budget['data']['budget_ref'], 'action_keys': [SEND], 'counterparties': [COUNTERPARTY], 'amount_limit_minor': '10', 'hours': 2})
        self.assertTrue(delegation['ok'], delegation.get('error'))
        read = self.call('packs/effects', ref, 'read')
        self.assertEqual((read['data']['status'], read['data']['counterparty_ref']), ('pending', COUNTERPARTY))
        self.assertEqual(self.call('executor/effects', ref, 'authorize', who='executor')['error']['code'], 'effect_not_approved')
        approved = self.call('packs/effects', ref, 'approve', {'delegation_ref': delegation['data']['delegation_ref']})
        self.assertTrue(approved['ok'], approved.get('error'))
        self.assertEqual(approved['data']['status'], 'approved')
        ticket = self.call('executor/effects', ref, 'authorize', who='executor')
        self.assertTrue(ticket['ok'], ticket.get('error'))
        self.assertTrue(ticket['data']['send_allowed'])
        self.assertFalse(self.call('executor/effects', ref, 'authorize', who='executor')['data']['send_allowed'])
        payload = {'effect_ref': ref, 'dispatch_ref': ticket['data']['dispatch_ref'], 'payload_hash': ticket['data']['payload_hash'],
                   'outcome': 'confirmed', 'actual_amount_minor': '0', 'provider_request_id': 'http-provider-1'}
        done = self.call('executor/effects', ref, 'receipt', {'payload': payload, 'signature': signature(self.env, payload)}, who='executor')
        self.assertTrue(done['ok'], done.get('error'))
        self.assertEqual(done['data']['status'], 'confirmed')
        self.assertEqual(self.call('packs/effects', ref, 'read')['data']['receipt_count'], 1)

    def test_each_route_accepts_only_its_role_and_a_member_of_the_store(self):
        ref = self.effect.public_id
        for who in ('worker', 'executor'):
            self.assertEqual(self.call('packs/effects', ref, 'read', who=who)['error']['code'], 'role_forbidden', who)
            self.assertEqual(self.call('packs/stores', self.store.public_id, 'budget', {'name': 'x', 'currency': 'KRW', 'limit_minor': '1'}, who=who)['error']['code'], 'role_forbidden')
        for who in ('manager', 'worker'):
            self.assertEqual(self.call('executor/effects', ref, 'authorize', who=who)['error']['code'], 'role_forbidden', who)
        self.assertEqual(self.call('executor/effects', ref, 'authorize', who='outsider')['error']['code'], 'not_found')
        self.assertEqual(self.call('executor/effects', str(uuid4()), 'authorize', who='executor')['error']['code'], 'not_found')

    def test_the_routes_refuse_extra_fields_and_unknown_actions(self):
        ref = self.effect.public_id
        self.assertEqual(self.call('packs/effects', ref, 'read', {'status': 'approved'})['error']['code'], 'invalid_fields')
        self.assertEqual(self.call('packs/effects', ref, 'approve', {})['error']['code'], 'invalid_fields')
        self.assertEqual(self.call('packs/effects', ref, 'decline', {'reason': 'x', 'status': 'declined'})['error']['code'], 'invalid_fields')
        self.assertEqual(self.call('executor/effects', ref, 'authorize', {'send': True}, who='executor')['error']['code'], 'invalid_fields')
        self.assertEqual(self.call('packs/effects', ref, 'send')['error']['code'], 'unsupported_action')
        self.assertEqual(self.call('executor/effects', ref, 'send', who='executor')['error']['code'], 'unsupported_action')
        self.assertEqual(self.call('packs/stores', self.store.public_id, 'secret', {})['error']['code'], 'unsupported_action')
        self.assertEqual(self.call('packs/drafts', self.effect.draft_id.public_id, 'send')['error']['code'], 'unsupported_action')


@tagged('-at_install', 'post_install')
class TestDecisionNoticePackEffect(EffectFixture):
    def test_the_pack_approval_notifies_each_manager_without_deadline_messages(self):
        if 'smb.decision.notice' not in self.env:
            self.skipTest('Decision notices require the workspace addon.')
        effect = self.proposed()
        model = self.env['smb.decision.notice'].sudo()
        before = self.env['mail.mail'].sudo().search_count([])
        due = effect.expires_at.replace(tzinfo=timezone.utc)
        model._reconcile(at=due - timedelta(minutes=20))
        notices = model.search([('source_kind', '=', 'core.pack_effect'), ('source_ref', '=', effect.public_id)])
        self.assertEqual(set(notices.user_id.ids), {self.manager.id, self.grantor.id})
        activities = notices.activity_ids
        self.assertEqual(len(activities), 2)
        model._reconcile(at=due - timedelta(minutes=10))
        self.assertEqual(notices.activity_ids, activities)
        self.assertFalse(any(notices.mapped('reminded_at')))
        self.env.cr.execute('UPDATE smb_pack_effect SET expires_at = %s WHERE id = %s',
                            [now(self.env) - timedelta(seconds=1), effect.id])
        effect.invalidate_recordset()
        model._reconcile()
        self.assertEqual(effect.status, 'expired')
        self.assertFalse(notices.activity_ids)
        self.assertFalse(any(notices.mapped('expiry_notified_at')))
        self.assertEqual(self.env['mail.mail'].sudo().search_count([]), before)
