"""Owner approval of a customer purchase: the Agent drafts it, the owner confirms it, and nothing else can.

Every model message is an explicit unit stub. The purchase documents are native Odoo documents; no mail is sent."""

import json
from datetime import datetime, timedelta
from unittest.mock import patch
from uuid import uuid4

from odoo import Command
from odoo.addons.base.tests.common import BaseCommon
from odoo.exceptions import AccessError
from odoo.tests import new_test_user

from odoo.addons.agentic_smb.api.display import term
from odoo.addons.agentic_smb.api.records import ControlError, iso, now

from .. import approval_messages as messages
from .. import approval_states as states
from .common import MANAGER_GROUP, ReplenishmentCommon
from .test_portfolio_budget import SharedBudgetFixture
from .test_replenishment import EnvironmentRuleHelpers

APPROVAL = 'smb.replenishment.approval'


class TestApprovalStates(BaseCommon):
    """The only table that says which change may follow which; it has the form of the table of the effect requests."""

    def test_a_request_is_decided_once_and_a_decided_request_never_changes(self):
        self.assertEqual(states.INITIAL, states.PENDING)
        self.assertEqual(states.next_state(states.PENDING, 'approve'), states.APPROVED)
        self.assertEqual(states.next_state(states.PENDING, 'decline'), states.DECLINED)
        self.assertEqual(states.next_state(states.PENDING, 'withdraw'), states.WITHDRAWN)
        self.assertEqual(states.next_state(states.PENDING, 'expire'), states.EXPIRED)
        self.assertEqual(states.next_state(states.APPROVED, 'confirm'), states.CONFIRMED)
        for state in (states.DECLINED, states.WITHDRAWN, states.EXPIRED, states.CONFIRMED):
            self.assertIn(state, states.TERMINAL)
            for event in states.EVENTS:
                self.assertFalse(states.can(state, event), (state, event))

    def test_the_table_has_exactly_the_changes_of_the_flow(self):
        self.assertEqual({state: set(row) for state, row in states.TRANSITIONS.items()},
                         {'pending': {'approve', 'auto_approve', 'decline', 'withdraw', 'expire'}, 'approved': {'confirm'},
                          'declined': set(), 'withdrawn': set(), 'expired': set(), 'confirmed': set()})

    def test_a_change_that_is_not_in_the_table_is_refused(self):
        for state, event in ((states.PENDING, 'confirm'), (states.APPROVED, 'decline'), (states.APPROVED, 'expire'), ('nowhere', 'approve')):
            with self.assertRaises(states.ApprovalStateError):
                states.next_state(state, event)
        self.assertEqual(states.STATES, tuple(key for key, _label in states.SELECTION))


class TestReplenishmentApproval(EnvironmentRuleHelpers, ReplenishmentCommon):
    def give_buyer_role(self, user, store, *, stock=False):
        env = store.sudo().env
        functions = env['smb.job.function'].search([('key', 'in', ['purchasing', 'stock'] if stock else ['purchasing'])])
        template = env['smb.role.template'].create({'name': 'Buying fixture', 'company_id': store.company_id.id,
            'scope': 'sites', 'function_ids': [Command.set(functions.ids)]})
        return env['smb.role.assignment']._assignment(store.company_id, user, template, store)

    def test_a_buyer_with_stock_access_can_own_and_approve_a_goal(self):
        parts = self.switch_environment(self.customer())
        roles = parts.native['smb.role.assignment']
        previous = roles._active_roles(parts.company, parts.owner)
        backup = new_test_user(parts.native, login='fictional_alternate_owner', groups=MANAGER_GROUP,
            company_id=parts.company.id, company_ids=[Command.set(parts.company.ids)])
        roles._assignment(parts.company, backup, roles._owner_template(parts.company), parts.native['smb.store'])
        self.give_buyer_role(parts.owner, parts.store, stock=True)
        previous._revoke()
        self.assertFalse(parts.owner.has_group(MANAGER_GROUP))
        self.set_stock(parts, 2)
        task = self.task()
        self.step(task, 'order', '10')
        request = self.as_owner(task.approval_ids)
        self.assertEqual(request.action_open_approve()['res_model'], 'smb.replenishment.approval.decision')
        request._approve()
        self.assertEqual((request.status, task.purchase_id.sudo().state), ('confirmed', 'purchase'))
        self.assertTrue(parts.owner.has_group('purchase.group_purchase_user'))
        self.assertTrue(parts.owner.has_group('stock.group_stock_user'))
        self.assertFalse(parts.owner.has_group('purchase.group_purchase_manager'))
        self.assertFalse(parts.owner.has_group('stock.group_stock_manager'))
        purchase = task.purchase_id.with_user(parts.owner).with_company(parts.company)
        self.assertFalse(purchase.env.su)
        receipt = self.staff_receive(parts, purchase, 10)
        self.assertEqual((receipt.state, receipt.write_uid, purchase.order_line.qty_received), ('done', parts.owner, 10))
        self.assertEqual(int(task._facts()['inventory']['free']), 12)

    def test_decision_delegation_is_scoped_and_expires_at_the_end(self):
        owner = self.owner_env()
        self.native['smb.role.assignment']._ensure_owner(owner=self.owner)
        manager = new_test_user(self.native, login='approval_delegate', groups='agentic_smb.group_smb_manager',
                                company_id=self.virtual_company.id, company_ids=[Command.set(self.virtual_company.ids)])
        self.store.sudo().write({'member_ids': [Command.link(manager.id)]})
        self.give_buyer_role(manager, self.store)
        delegates = owner['smb.decision.delegate']
        start = datetime(2026, 11, 20, 14, 59)
        end = start + timedelta(hours=2)
        args = (self.store, manager, 'replenishment.purchase', 'per_day', 100, start, end, 'delegate-approval')
        grant = delegates._grant(*args)
        self.assertEqual(delegates._grant(*args), grant)
        self.assertEqual(grant._allows(manager, 'replenishment.purchase', 40, 60, start), grant)
        self.refused(lambda: grant._allows(manager, 'replenishment.purchase', 41, 60, start), 'decision_delegate_limit')
        self.refused(lambda: grant._allows(manager, 'replenishment.purchase', 40, 60, end), 'decision_delegate_period')
        self.refused(lambda: delegates.with_user(manager)._grant(*args), 'role_forbidden')
        service_args = (self.store, self.worker, *args[2:])
        self.refused(lambda: delegates._grant(*service_args), 'decision_delegate_grantee')
        with self.assertRaises(AccessError):
            grant.write({'scope': 'per_order'})
        self.assertEqual(grant._revoke(1).revision, 2)

        totals = self.native['smb.decision.day.total']
        total = totals._add(self.store, 'purchase', 60, start)
        self.assertEqual((str(total.business_date), total.amount_minor), ('2026-11-20', 60))
        next_total = totals._add(self.store, 'purchase', 20, start + timedelta(minutes=2))
        self.assertEqual((next_total.id, str(next_total.business_date), next_total.amount_minor),
                         (total.id, '2026-11-21', 20))
        self.assertEqual(term(owner, 'site'), '사업장')
        names = owner['smb.display.term']
        renamed = names._rename('site', '매장')
        self.assertEqual((renamed.revision, term(owner, 'site')), (2, '매장'))
        self.refused(lambda: names.with_user(manager)._rename('site', '지점'), 'role_forbidden')

    def test_delegate_approves_within_daily_limit_and_cannot_increase_document(self):
        parts, task, run, _receipt, approval = self.opened()
        owner = self.owner_env()
        roles = parts.native['smb.role.assignment']
        roles._grant(parts.owner, roles._owner_template(parts.company), parts.native['smb.store'], 'daily-delegation-owner')
        manager = new_test_user(parts.native, login='daily_approval_delegate', groups='agentic_smb.group_smb_manager',
                                company_id=parts.company.id, company_ids=[Command.set(parts.company.ids)])
        self.store.sudo().write({'member_ids': [Command.link(manager.id)]})
        self.give_buyer_role(manager, self.store)
        stamp = now(owner)
        delegates = owner['smb.decision.delegate']
        grant = delegates._grant(self.store, manager, 'replenishment.purchase', 'per_day', 30000,
                                 stamp - timedelta(minutes=1), stamp + timedelta(hours=1), 'first-day-limit')
        totals = parts.native['smb.decision.day.total']
        total = totals._add(self.store, 'purchase', 20001, stamp)
        as_delegate = approval.with_user(manager).with_context(allowed_company_ids=[parts.company.id])
        self.refused(as_delegate._approve, 'decision_day_limit')
        self.assertEqual((approval.status, task.purchase_id.sudo().state, total.amount_minor), ('pending', 'draft', 20001))
        grant._revoke(1)
        updated = delegates._grant(self.store, manager, 'replenishment.purchase', 'per_day', 30001,
                                   stamp - timedelta(minutes=1), stamp + timedelta(hours=1), 'second-day-limit')
        as_delegate._approve()
        self.assertEqual((approval.status, approval.decided_by_id, approval.run_id), ('confirmed', manager, run))
        self.assertEqual(approval.decision_basis['delegation_ref'], updated.public_id)
        self.assertEqual(total.amount_minor, 30001)
        purchase = task.purchase_id.sudo()
        self.refused(lambda: purchase.order_line.write({'price_unit': 1100}), 'replenishment_approved_amount_changed')
        self.assertEqual((purchase.state, purchase.amount_total), ('purchase', 10000))

    def test_confirmed_threshold_before_goal_starts_approves_only_within_limit(self):
        parts = self.switch_environment(self.customer())
        roles = parts.native['smb.role.assignment']
        roles._grant(parts.owner, roles._owner_template(parts.company), parts.native['smb.store'], 'threshold-owner')
        owner = self.owner_env()
        inputs = {'value_key': 'purchase.approval_threshold', 'scope_ref': parts.environment.public_id,
                  'value_data': {'scope': 'per_order', 'limit_minor': 10000}}
        rule = owner['smb.rule.value']._propose(parts.store, inputs, 'purchase-threshold')
        self.refused(rule._confirm, 'rule_confirmation_required')
        rule._confirm(rule._confirmation_proof(rule._current()))
        self.set_stock(parts, 2)
        task = self.task(target='12')
        run, receipt = self.step(task, 'order', '10')
        approval = task.approval_ids
        self.assertEqual((approval.status, task.purchase_id.sudo().state, approval.run_id), ('confirmed', 'purchase', run))
        self.assertFalse(approval.decided_by_id)
        self.assertEqual(approval.decision_basis['rule_ref'], rule.public_id)
        self.assertEqual(receipt['effect']['approval_status'], 'confirmed')
        self.assertIn('replenishment.approval_auto_approved', self.event_kinds(task))

    def opened(self, *, email=False, stock=2, target='12', budget='20000', count='10'):
        """A customer goal whose Agent has decided to order: the draft purchase and its open request."""
        parts = self.switch_environment(self.customer(supplier_email=email))
        self.set_stock(parts, stock)
        task = self.task(target=target, budget=budget)
        run, receipt = self.step(task, 'order', count)
        return parts, task, run, receipt, task.approval_ids

    def as_owner(self, approval):
        return approval.with_env(self.owner_env())

    def mails(self):
        return self.env['mail.mail'].sudo().search_count([])

    def refused(self, call, code, status=None):
        with self.assertRaises(ControlError) as caught:
            call()
        self.assertEqual(caught.exception.code, code)
        if status:
            self.assertEqual(caught.exception.status, status)

    def event_kinds(self, task):
        return self.native['smb.control.event'].search([('store_id', '=', task.store_id.id)]).mapped('kind')

    def test_an_order_makes_a_draft_and_an_open_request_and_confirms_nothing(self):
        mails = self.mails()
        parts, task, _run, receipt, approval = self.opened(email='unit-supplier@example.invalid')
        purchase = task.purchase_id.sudo()
        effect = receipt['effect']
        self.assertEqual((effect['ordered_qty'], effect['amount_minor'], effect['approval_ref'], effect['approval_status']),
                         (10, '10000', approval.public_id, 'pending'))
        self.assertEqual((purchase.state, len(purchase.picking_ids), self.native_onhand()), ('draft', 0, 2))
        self.assertEqual((approval.status, approval.quantity, approval.amount_minor, approval.unit_price_minor),
                         ('pending', '10', '10000', '1000'))
        self.assertEqual((approval.supplier_id, approval.purchase_id, approval.task_id), (parts.supplier, purchase, task))
        self.assertAlmostEqual(approval.expires_at, now(self.env) + timedelta(hours=24), delta=timedelta(minutes=1))
        self.assertEqual((task.status, task.reason), ('waiting', 'approval_pending'))
        self.assertEqual(task._facts()['approval'], {'approval_ref': approval.public_id, 'status': 'pending', 'expires_at': iso(approval.expires_at)})
        self.assertEqual(task._facts()['purchase']['state'], 'draft')
        self.assertIn('replenishment.approval_requested', self.event_kinds(task))
        self.assertEqual(self.mails(), mails, 'The draft must not send anything to the supplier.')

    def test_a_task_without_a_request_has_no_approval_fact_and_a_virtual_order_still_confirms(self):
        parts = self.switch_environment(self.virtual())
        self.set_stock(parts, 2)
        task = self.task()
        self.assertNotIn('approval', task._facts())
        _run, _receipt, purchase = self.order(task)
        self.assertEqual((purchase.state, task.approval_ids.ids), ('purchase', []))
        self.assertNotIn('approval', task._facts())

    def test_the_agent_may_wait_for_the_owner(self):
        parts, task, _run, _receipt, _approval = self.opened()
        self.set_stock(parts, 1)  # a sale: the facts differ, so a decision is due
        _run, receipt = self.step(task, 'wait')
        self.assertEqual((task.status, task.reason), ('waiting', 'approval_pending'))
        self.assertEqual(receipt['effect'], {'goal_succeeded': False, 'waiting_for': 'owner_approval'})

    def test_the_agent_cannot_end_or_repeat_the_goal_while_the_owner_has_not_decided(self):
        for action, count, code in (('complete', '0', 'stock_target_not_met'), ('fail', '0', 'failure_condition_missing'),
                                    ('order', '10', 'purchase_already_exists')):
            with self.subTest(action=action):
                parts, task, _run, _receipt, approval = self.opened()
                self.set_stock(parts, 1)
                run = self.start(task)
                decision = self.decision(run, action, count)
                self.trace_decision(run, decision)
                self.refused(lambda: run._apply(decision), code)
                self.assertEqual((approval.status, task.status, task.purchase_id.state), ('pending', 'waiting', 'draft'))

    def test_the_owner_approves_and_the_purchase_is_confirmed_once(self):
        mails = self.mails()
        parts, task, _run, _receipt, approval = self.opened(email='unit-supplier@example.invalid')
        revision = task.revision
        self.as_owner(approval)._approve()
        purchase = task.purchase_id.sudo()
        self.assertEqual((task.revision, bool(task.next_action_at)), (revision + 1, True))
        self.assertEqual((approval.status, approval.decided_by_id, bool(approval.decided_at), bool(approval.confirmed_at)),
                         ('confirmed', parts.owner, True, True))
        self.assertEqual((purchase.state, round(purchase.amount_total)), ('purchase', 10000))
        self.assertEqual(len(purchase.picking_ids.filtered(lambda picking: picking.state not in ('done', 'cancel'))), 1)
        self.assertEqual((task.status, task.reason), ('waiting', 'receipt_pending'))
        facts = task._facts()
        self.assertEqual((facts['approval']['status'], facts['purchase']['state'], facts['purchase']['outstanding_qty']), ('confirmed', 'purchase', 10))
        self.assertEqual(self.native_onhand(), 2, 'The goods are not received by an approval.')
        self.assertTrue({'replenishment.approval_requested', 'replenishment.approval_approved'} <= set(self.event_kinds(task)))
        self.refused(lambda: self.as_owner(approval)._approve(), 'approval_not_pending')
        self.refused(lambda: self.start(task), 'replenishment_decision_not_due')  # the confirmation needs no model run
        self.assertEqual(self.mails(), mails)

    def test_only_the_owner_decides(self):
        parts, task, _run, _receipt, approval = self.opened()
        other = new_test_user(parts.native, login='replenishment_second_manager_' + uuid4().hex[:8], groups=MANAGER_GROUP,
            company_id=parts.company.id, company_ids=[Command.set(parts.company.ids)])
        parts.store.sudo().write({'member_ids': [Command.link(other.id)]})
        self.give_buyer_role(other, parts.store)
        for user, code in ((parts.worker, 'decider_function_missing'), (other, 'replenishment_owner_required')):
            env = parts.native['smb.replenishment.task'].with_user(user).env
            for call in (lambda: approval.with_env(env)._approve(), lambda: approval.with_env(env)._decline('Not mine'),
                         lambda: approval.with_env(env)._withdraw('Not mine')):
                with self.subTest(user=user.login):
                    self.refused(call, code)
        stranger = new_test_user(parts.native, login='replenishment_stranger_' + uuid4().hex[:8], groups=MANAGER_GROUP,
            company_id=parts.company.id, company_ids=[Command.set(parts.company.ids)])
        with self.assertRaises((ControlError, AccessError)):
            approval.with_env(parts.native['smb.replenishment.task'].with_user(stranger).env)._approve()
        self.assertEqual((approval.status, task.purchase_id.state, task.status), ('pending', 'draft', 'waiting'))

    def test_declining_or_withdrawing_cancels_the_draft_and_ends_the_goal_for_good(self):
        for method, status, reason in (('_decline', 'declined', 'approval_declined'), ('_withdraw', 'withdrawn', 'approval_withdrawn')):
            with self.subTest(method=method):
                _parts, task, _run, _receipt, approval = self.opened()
                for bad in ('', '   ', 'x' * 257, None, 5):
                    self.refused(lambda: getattr(self.as_owner(approval), method)(bad), 'invalid_approval_reason', 422)
                self.assertEqual(approval.status, 'pending')
                getattr(self.as_owner(approval), method)('  Not this supplier  ')
                purchase = task.purchase_id.sudo()
                self.assertEqual((approval.status, approval.reason, approval.decided_by_id), (status, 'Not this supplier', task.owner_id))
                self.assertTrue(approval.decided_at)
                self.assertEqual((purchase.state, len(purchase.picking_ids)), ('cancel', 0))
                self.assertEqual((task.status, task.reason, task.active_key), ('failed', reason, False))
                self.assertEqual(self.native_onhand(), 2)
                self.refused(lambda: self.start(task), 'replenishment_task_not_ready')  # the Agent does not ask again
                self.refused(lambda: getattr(self.as_owner(approval), method)('Again'), 'approval_not_pending')
                self.refused(lambda: self.as_owner(approval)._approve(), 'approval_not_pending')
                self.assertIn('replenishment.approval_' + status, self.event_kinds(task))

    def test_a_request_nobody_decides_expires_and_ends_the_goal(self):
        parts, task, _run, _receipt, approval = self.opened()
        self.env.cr.execute('UPDATE smb_replenishment_approval SET expires_at = %s WHERE id = %s', [now(self.env) - timedelta(seconds=1), approval.id])
        approval.invalidate_recordset()
        self.refused(lambda: self.as_owner(approval)._approve(), 'approval_expired', 422)
        self.assertEqual((approval.status, task.purchase_id.state, task.status), ('pending', 'draft', 'waiting'))
        self.assertEqual(self.env[APPROVAL].sudo()._expire_due(), 1)
        purchase = task.purchase_id.sudo()
        self.assertEqual((approval.status, purchase.state, task.status, task.reason, task.active_key), ('expired', 'cancel', 'failed', 'approval_expired', False))
        self.assertEqual(self.env[APPROVAL].sudo()._expire_due(), 0)
        self.assertIn('replenishment.approval_expired', self.event_kinds(task))

    def test_a_decision_that_is_running_when_the_goal_ends_is_refused_and_leaves_the_ending_of_the_goal_as_it_is(self):
        parts, task, _run, _receipt, approval = self.opened()
        self.set_stock(parts, 1)
        run = self.start(task)  # the Agent is deciding while nobody has decided the request
        decision = self.decision(run, 'wait', '0')
        self.trace_decision(run, decision)
        self.env.cr.execute('UPDATE smb_replenishment_approval SET expires_at = %s WHERE id = %s', [now(self.env) - timedelta(seconds=1), approval.id])
        approval.invalidate_recordset()
        self.assertEqual(self.env[APPROVAL].sudo()._expire_due(), 1)  # the request, the draft and the goal end meanwhile
        self.refused(lambda: run._apply(decision), 'replenishment_facts_changed')
        self.assertEqual((run.status, task.status, task.reason, approval.status, task.purchase_id.state), ('running', 'failed', 'approval_expired', 'expired', 'cancel'))
        run._finish('failed', {'code': 'replenishment_facts_changed'})  # what the worker reports; it is not an error of the server
        self.assertEqual((run.status, task.status, task.reason, task.purchase_id.state), ('failed', 'failed', 'approval_expired', 'cancel'))
        self.assertFalse(task.active_run_id)
        self.assertFalse(run.effect_receipt)

    def test_expiry_leaves_alone_what_is_not_due_and_what_is_decided(self):
        _parts, task, _run, _receipt, approval = self.opened()
        self.assertEqual(self.env[APPROVAL].sudo()._expire_due(), 0)
        self.as_owner(approval)._approve()
        self.env.cr.execute('UPDATE smb_replenishment_approval SET expires_at = %s WHERE id = %s', [now(self.env) - timedelta(days=2), approval.id])
        approval.invalidate_recordset()
        self.assertEqual(self.env[APPROVAL].sudo()._expire_due(), 0)
        self.assertEqual((approval.status, task.purchase_id.state, task.status), ('confirmed', 'purchase', 'waiting'))

    def test_a_draft_that_was_changed_cannot_be_approved(self):
        def more(purchase):
            purchase.order_line.copy({'order_id': purchase.id, 'product_qty': 1})

        def other_supplier(purchase):
            purchase.partner_id = purchase.env['res.partner'].create({'name': 'Unit changed supplier', 'supplier_rank': 1, 'company_id': False})

        changes = (('quantity', lambda purchase: purchase.order_line.write({'product_qty': 11})),
                   ('price', lambda purchase: purchase.order_line.write({'price_unit': 1100})),
                   ('supplier', other_supplier), ('another line', more), ('cancelled by hand', lambda purchase: purchase.button_cancel()))
        for label, change in changes:
            with self.subTest(change=label):
                parts, task, _run, _receipt, approval = self.opened()
                purchase = task.purchase_id.sudo().with_company(parts.company)
                change(purchase)
                state = purchase.state
                self.refused(lambda: self.as_owner(approval)._approve(), 'approval_changed')
                self.assertEqual((approval.status, purchase.state, task.status), ('pending', state, 'waiting'))
                self.assertFalse(purchase.picking_ids)

    def test_a_request_is_not_approved_when_the_stock_no_longer_needs_it(self):
        parts, task, _run, _receipt, approval = self.opened()
        self.set_stock(parts, 12)
        self.refused(lambda: self.as_owner(approval)._approve(), 'approval_no_longer_needed')
        self.assertEqual((approval.status, task.purchase_id.state), ('pending', 'draft'))
        self.as_owner(approval)._decline('The shelf is full')
        self.assertEqual((approval.status, task.status), ('declined', 'failed'))

    def test_approval_needs_the_goal_to_be_alive_and_inside_its_deadline(self):
        parts, task, _run, _receipt, approval = self.opened()
        self.env.cr.execute('UPDATE smb_replenishment_task SET due_at = %s WHERE id = %s', [now(self.env) - timedelta(seconds=1), task.id])
        task.invalidate_recordset()
        self.refused(lambda: self.as_owner(approval)._approve(), 'replenishment_deadline_passed')
        self.assertEqual((approval.status, task.purchase_id.state), ('pending', 'draft'))
        parts, task, _run, _receipt, approval = self.opened()
        task.with_env(self.owner_env()).action_revoke()
        self.refused(lambda: self.as_owner(approval)._approve(), 'replenishment_authorization_revoked')
        self.assertEqual((approval.status, task.purchase_id.state), ('pending', 'draft'))

    def test_ending_the_goal_closes_the_open_request_and_cancels_the_draft(self):
        parts, task, _run, _receipt, approval = self.opened()
        task.with_env(self.owner_env()).action_cancel()
        self.assertEqual((task.status, approval.status, task.purchase_id.state), ('cancelled', 'withdrawn', 'cancel'))
        self.assertTrue(approval.reason)
        self.refused(lambda: self.as_owner(approval)._approve(), 'approval_not_pending')

    def test_a_draft_cannot_be_confirmed_without_the_approval_by_any_other_way(self):
        parts, task, _run, _receipt, approval = self.opened()
        purchase = task.purchase_id.sudo().with_user(parts.owner).with_company(parts.company)
        for call in (purchase.button_confirm, purchase.button_approve):
            self.refused(call, 'replenishment_approval_required', 403)
            self.assertEqual((purchase.state, len(purchase.picking_ids)), ('draft', 0))
        self.as_owner(approval)._approve()
        self.assertEqual(task.purchase_id.state, 'purchase')

    def purchase_employee(self, parts):
        """An employee who works on purchase documents in Odoo, as the staff of a shop that receives its goods does."""
        return new_test_user(parts.native, login='replenishment_buyer_' + uuid4().hex[:8], groups='base.group_user,purchase.group_purchase_user',
            company_id=parts.company.id, company_ids=[Command.set(parts.company.ids)])

    def test_an_employee_cannot_loosen_the_draft_from_its_goal_or_set_it_to_confirmed_by_writing_the_fields(self):
        parts, task, _run, _receipt, approval = self.opened()
        buyer = self.purchase_employee(parts)
        purchase = task.purchase_id.with_user(buyer).with_company(parts.company)
        for values in ({'replenishment_task_id': False}, {'state': 'purchase'}, {'state': 'to approve'}):
            with self.subTest(values=values):
                try:
                    purchase.write(values)
                except (AccessError, ControlError):
                    pass
                purchase.sudo().invalidate_recordset()
                self.assertEqual((purchase.sudo().replenishment_task_id, purchase.sudo().state), (task, 'draft'))
                self.refused(purchase.button_confirm, 'replenishment_approval_required', 403)
        self.assertEqual((approval.status, task.purchase_id.state, len(task.purchase_id.picking_ids)), ('pending', 'draft', 0))

    def test_an_employee_cannot_make_a_confirmed_purchase_for_the_goal_either(self):
        parts, task, _run, _receipt, approval = self.opened()
        buyer = self.purchase_employee(parts)
        order = parts.native['purchase.order'].with_user(buyer).with_company(parts.company)
        for state in ('purchase', 'to approve'):
            with self.subTest(state=state):
                self.refused(lambda: order.create({'partner_id': task._supplier().id, 'replenishment_task_id': task.id, 'state': state}),
                             'replenishment_approval_required', 403)
        self.assertEqual((approval.status, task.purchase_id.state), ('pending', 'draft'))

    def test_a_state_or_link_given_by_the_defaults_of_the_context_is_held_to_the_same_rule(self):
        parts, task, _run, _receipt, approval = self.opened()
        order = parts.native['purchase.order'].with_user(self.purchase_employee(parts)).with_company(parts.company)
        for context in ({'default_state': 'purchase'}, {'default_state': 'to approve'}):
            with self.subTest(context=context):
                self.refused(lambda: order.with_context(**context).create({'partner_id': task._supplier().id, 'replenishment_task_id': task.id}),
                             'replenishment_approval_required', 403)
        self.assertEqual((approval.status, task.purchase_id.state), ('pending', 'draft'))

    def test_a_confirmed_purchase_that_an_employee_sets_back_to_a_draft_cannot_be_confirmed_by_writing_the_state(self):
        parts, task, _run, _receipt, approval = self.opened()
        self.as_owner(approval)._approve()
        purchase = task.purchase_id.with_user(self.purchase_employee(parts)).with_company(parts.company)
        self.assertEqual((approval.status, purchase.state), ('confirmed', 'purchase'))
        purchase.button_draft()
        self.refused(lambda: purchase.write({'state': 'purchase'}), 'replenishment_approval_required', 403)
        self.refused(purchase.button_confirm, 'replenishment_approval_required', 403)
        self.assertEqual(purchase.sudo().state, 'draft')

    def test_only_the_owner_of_a_goal_may_make_a_purchase_for_it(self):
        parts, task, _run, _receipt, approval = self.opened()
        order = parts.native['purchase.order'].with_user(self.purchase_employee(parts)).with_company(parts.company)
        self.refused(lambda: order.create({'partner_id': task._supplier().id, 'replenishment_task_id': task.id}), 'replenishment_goal_locked', 403)

    def test_a_request_that_was_turned_down_cannot_be_confirmed_by_hand_either(self):
        parts, task, _run, _receipt, approval = self.opened()
        purchase = task.purchase_id.sudo().with_user(parts.owner).with_company(parts.company)
        self.as_owner(approval)._decline('No')
        purchase.button_draft()  # an employee resets the cancelled draft
        self.assertEqual(purchase.state, 'draft')
        self.refused(purchase.button_confirm, 'replenishment_approval_required', 403)
        self.assertEqual((purchase.state, len(purchase.picking_ids)), ('draft', 0))

    def test_purchases_without_a_goal_and_virtual_purchases_are_not_held_back(self):
        parts = self.switch_environment(self.customer())
        staff = self.staff_purchase(parts, 3)
        self.assertEqual(staff.state, 'purchase')
        parts = self.switch_environment(self.virtual())
        self.set_stock(parts, 2)
        _run, _receipt, purchase = self.order(self.task())
        self.assertEqual(purchase.state, 'purchase')

    def test_a_decided_order_run_can_still_be_recovered(self):
        _parts, task, run, _receipt, approval = self.opened()
        self.as_owner(approval)._decline('No')
        self.assertEqual(run._recover(), run)
        self.assertEqual(run.status, 'verified')

    def test_the_decision_wizard_applies_the_choice_and_asks_for_a_reason(self):
        def wizard():
            return self.env['smb.replenishment.approval.decision'].with_env(self.owner_env())

        _parts, task, _run, _receipt, approval = self.opened()
        with self.assertRaises(ControlError) as caught:
            wizard().create({'approval_id': approval.id, 'decision': 'decline', 'reason': ''}).action_apply()
        self.assertEqual((caught.exception.code, caught.exception.status), ('invalid_approval_reason', 422))
        self.assertEqual(str(caught.exception), messages.explain('invalid_approval_reason'))
        self.assertIn('이유를 1자 이상 256자 이하로 적어 주세요.', str(caught.exception))
        self.assertEqual(approval.status, 'pending')
        self.assertEqual(wizard().create({'approval_id': approval.id, 'decision': 'approve'}).action_apply(), {'type': 'ir.actions.act_window_close'})
        self.assertEqual((approval.status, task.purchase_id.state), ('confirmed', 'purchase'))
        _parts, task, _run, _receipt, approval = self.opened()  # another environment, so another owner
        wizard().create({'approval_id': approval.id, 'decision': 'withdraw', 'reason': 'Changed my mind'}).action_apply()
        self.assertEqual((approval.status, task.status), ('withdrawn', 'failed'))
        _parts, task, _run, _receipt, approval = self.opened()
        wizard().create({'approval_id': approval.id, 'decision': 'decline', 'reason': 'Too much'}).action_apply()
        self.assertEqual((approval.status, task.status, approval.reason), ('declined', 'failed', 'Too much'))

    def test_the_request_has_a_screen_a_menu_and_an_expiry_job(self):
        model = self.env[APPROVAL]
        for view_type in ('list', 'form'):
            self.assertTrue(model.get_view(view_type=view_type)['arch'])
        self.assertTrue(self.env.ref('agentic_smb_replenishment.replenishment_approval_menu'))
        cron = self.env.ref('agentic_smb_replenishment.approval_expiry_cron')
        self.assertEqual((cron.active, cron.interval_number, cron.interval_type, cron.model_id.model), (True, 15, 'minutes', APPROVAL))
        self.assertIn('_expire_due', cron.code)

    def test_the_worker_reads_but_never_changes_a_request(self):
        parts, task, _run, _receipt, approval = self.opened()
        seen = approval.with_user(parts.worker).with_context(allowed_company_ids=[parts.company.id])
        self.assertEqual(seen.status, 'pending')
        with self.assertRaises((ControlError, AccessError)):
            seen.write({'status': 'approved'})
        self.assertEqual(approval.status, 'pending')

    def test_a_request_changes_only_through_its_table(self):
        _parts, task, _run, _receipt, approval = self.opened()
        for values, code in (({'status': 'confirmed'}, 'approval_transition_invalid'), ({'status': 'pending'}, 'approval_transition_invalid'),
                             ({'quantity': '1'}, 'approval_field_immutable'), ({'purchase_id': task.purchase_id.id}, 'approval_field_immutable')):
            with self.subTest(values=values):
                self.refused(lambda: approval._set(values), code)
        self.as_owner(approval)._decline('No')
        self.refused(lambda: approval._set({'status': 'pending'}), 'approval_transition_invalid')
        self.assertEqual((approval.status, approval.quantity), ('declined', '10'))

    def test_a_decision_made_in_between_is_seen_after_the_lock(self):
        _parts, task, _run, _receipt, approval = self.opened()
        stale = self.as_owner(approval)
        self.assertEqual(stale.status, 'pending')  # the owner's screen was read before the other decision
        self.env.cr.execute("UPDATE smb_replenishment_approval SET status = 'declined' WHERE id = %s", [approval.id])
        for call in (stale._approve, lambda: stale._decline('Late'), lambda: stale._withdraw('Late')):
            self.refused(call, 'approval_not_pending')
        approval.invalidate_recordset()
        self.assertEqual((approval.status, task.purchase_id.state), ('declined', 'draft'))

    def test_the_expiry_of_one_request_looks_again_before_it_ends_it(self):
        _parts, task, _run, _receipt, approval = self.opened()
        self.assertEqual(approval.sudo()._expire_one(), 0)  # not due yet
        self.assertEqual((approval.status, task.status, task.purchase_id.state), ('pending', 'waiting', 'draft'))
        self.as_owner(approval)._approve()
        self.env.cr.execute('UPDATE smb_replenishment_approval SET expires_at = %s WHERE id = %s', [now(self.env) - timedelta(days=1), approval.id])
        approval.invalidate_recordset()
        self.assertEqual(approval.sudo()._expire_one(), 0)  # decided before the time
        self.assertEqual((approval.status, task.purchase_id.state, task.status), ('confirmed', 'purchase', 'waiting'))

    def test_the_request_ends_no_later_than_the_deadline_of_the_goal(self):
        parts = self.switch_environment(self.customer())
        self.set_stock(parts, 2)
        task = self.task()
        due = now(self.env) + timedelta(hours=3)  # the goal was long when it was made; the order comes late
        self.env.cr.execute('UPDATE smb_replenishment_task SET due_at = %s WHERE id = %s', [due, task.id])
        task.invalidate_recordset()
        self.step(task, 'order', '10')
        self.assertAlmostEqual(task.approval_ids.expires_at, due, delta=timedelta(seconds=2))

    def test_a_draft_cancelled_by_hand_is_not_something_to_wait_for(self):
        parts, task, _run, _receipt, approval = self.opened()
        task.purchase_id.sudo().with_company(parts.company).button_cancel()
        run = self.start(task)
        waiting = self.decision(run, 'wait')
        self.trace_decision(run, waiting)
        self.refused(lambda: run._apply(waiting), 'wait_condition_missing')
        failing = self.decision(run, 'fail')
        self.trace_decision(run, failing)
        run._apply(failing)
        self.assertEqual((task.status, task.reason, task.active_key), ('failed', 'replenishment_replan_required', False))
        self.assertEqual((approval.status, task.purchase_id.state), ('withdrawn', 'cancel'))

    def test_a_purchase_that_odoo_does_not_confirm_leaves_the_request_pending(self):
        parts, task, _run, _receipt, approval = self.opened()
        with patch.object(type(task.purchase_id), '_approval_allowed', return_value=False):
            self.refused(lambda: self.as_owner(approval)._approve(), 'native_purchase_confirmation_required')
        self.assertEqual((approval.status, task.purchase_id.state, task.status, task.reason), ('pending', 'draft', 'waiting', 'approval_pending'))
        self.assertFalse(approval.decided_at)
        self.as_owner(approval)._approve()
        self.assertEqual((approval.status, task.purchase_id.state), ('confirmed', 'purchase'))

    def test_a_draft_is_not_confirmed_by_hand_in_a_company_with_a_second_purchase_step(self):
        parts, task, _run, _receipt, _approval = self.opened()
        purchase = task.purchase_id.sudo().with_user(parts.owner).with_company(parts.company)
        with patch.object(type(purchase), '_approval_allowed', return_value=False):  # Odoo would only hold it for its own approval
            self.refused(purchase.button_confirm, 'replenishment_approval_required', 403)
        self.assertEqual(purchase.state, 'draft')

    def test_the_effect_of_an_order_is_verified_against_its_own_request(self):
        _parts, _task, run, _receipt, approval = self.opened()
        self.assertEqual(run._verify_effect(), run.effect_receipt)
        _parts, _other, _other_run, _other_receipt, other_approval = self.opened()
        for reference in (other_approval.public_id, 'no-such-request'):
            with self.subTest(reference=reference):
                receipt = dict(run.effect_receipt, effect=dict(run.effect_receipt['effect'], approval_ref=reference))
                self.env.cr.execute('UPDATE smb_replenishment_run SET effect_receipt = %s::jsonb WHERE id = %s', [json.dumps(receipt), run.id])
                run.invalidate_recordset()
                self.refused(run._verify_effect, 'native_purchase_state_changed')
        self.assertEqual(approval.status, 'pending')

    def test_one_request_that_cannot_be_ended_does_not_stop_the_others(self):
        _parts, _task, _run, _receipt, first = self.opened()
        _parts, _task, _run, _receipt, second = self.opened()
        for approval in (first, second):
            self.env.cr.execute('UPDATE smb_replenishment_approval SET expires_at = %s WHERE id = %s', [now(self.env) - timedelta(seconds=1), approval.id])
            approval.invalidate_recordset()
        with patch.object(type(first), '_expire_one', side_effect=[RuntimeError('unit failure'), 1]):
            with self.assertLogs('odoo.addons.agentic_smb_replenishment.models.approval', 'WARNING') as logged:
                self.assertEqual(self.env[APPROVAL].sudo()._expire_due(), 1)
        self.assertIn('could not expire approval', logged.output[0])


class TestApprovalBudget(SharedBudgetFixture, ReplenishmentCommon):
    """A shared budget stays reserved while the owner decides, becomes spent when the owner approves and is given back otherwise."""

    def customer_task(self):
        customer = self.extra_environment('Unit approval customer product', 2, mode='customer_erp', approval_required=True)
        monitor = self.shared_monitor('30000', [self.policy(customer)])
        monitor._enable()
        self.scan(monitor)
        task = self.line_task(monitor, customer)
        self.step(task, 'order', '10')
        return monitor, task, task.approval_ids

    def spent(self, monitor):
        budget = self.budget(monitor)
        return budget['reserved_minor'], budget['committed_minor']

    def test_the_budget_stays_reserved_until_the_owner_approves(self):
        monitor, task, approval = self.customer_task()
        hold = task.budget_hold_id
        self.assertEqual((hold.state, self.spent(monitor)[1]), ('reserved', '0'))
        self.assertNotEqual(self.spent(monitor)[0], '0')
        self.as_owner(approval)._approve()
        self.assertEqual((hold.state, hold.amount_minor, self.spent(monitor)), ('committed', '10000', ('0', '10000')))

    def as_owner(self, approval):
        return approval.with_env(self.owner_env())

    def test_declining_withdrawing_and_expiring_give_the_budget_back_and_the_line_stays_failed(self):
        for label in ('_decline', '_withdraw', 'expire'):
            with self.subTest(how=label):
                monitor, task, approval = self.customer_task()
                if label == 'expire':
                    self.env.cr.execute('UPDATE smb_replenishment_approval SET expires_at = %s WHERE id = %s', [now(self.env) - timedelta(seconds=1), approval.id])
                    approval.invalidate_recordset()
                    self.env[APPROVAL].sudo()._expire_due()
                else:
                    getattr(self.as_owner(approval), label)('No thanks')
                self.assertEqual((task.budget_hold_id.state, task.status), ('released', 'failed'))
                self.assertEqual(self.spent(monitor), ('0', '0'))
                payload = self.scan(monitor)
                self.assertEqual((payload['created_tasks'], [row['state'] for row in payload['products']]), (1, ['failed']))

    def test_a_paused_monitor_holds_back_the_approval(self):
        monitor, task, approval = self.customer_task()
        monitor._disable()
        self.refused_approval(approval)
        self.assertEqual((approval.status, task.purchase_id.state), ('pending', 'draft'))
        monitor._enable()
        self.as_owner(approval)._approve()
        self.assertEqual(approval.status, 'confirmed')

    def refused_approval(self, approval):
        with self.assertRaises(ControlError) as caught:
            self.as_owner(approval)._approve()
        self.assertEqual(caught.exception.code, 'monitor_authorization_revoked')
