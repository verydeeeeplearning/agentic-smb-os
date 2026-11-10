"""The screens of the effect requests of tool packs: the list, the form, the menu and who sees what.

The screens only show what the server already holds. They never change a request: the decisions are the wizards of the next
tests, and those call the same server methods as the routes."""

import inspect
import re
from datetime import timedelta
from uuid import uuid4

from odoo.exceptions import AccessError, UserError

from .. import models
from ..models.control_record import ControlError, now
from .test_pack_effects import COUNTERPARTY, SEND, EffectFixture

MENU = 'agentic_smb.smb_pack_effect_menu'
ROOT_MENU = 'agentic_smb.agentic_smb_menu_root'


class ScreenFixture(EffectFixture):
    def views(self, user=None):
        model = self.env['smb.pack.effect'].with_user(user or self.manager)
        return model.get_views([(False, 'list'), (False, 'form'), (False, 'search')])

    def button(self, name, user=None):
        """The tag of one header button as the given user receives it, or nothing when the user does not get it."""
        match = re.search(r'<button[^>]*name="%s"[^>]*>' % name, self.views(user)['views']['form']['arch'])
        return match.group(0) if match else None


class PackEffectScreenTest(ScreenFixture):

    def test_the_three_views_open_and_cannot_create_edit_or_delete(self):
        views = self.views()
        fields = views['models']['smb.pack.effect']['fields']
        for kind in ('list', 'form'):
            with self.subTest(view=kind):
                defined = self.env.ref(f'agentic_smb.smb_pack_effect_view_{kind}')  # the view of this module, not Odoo's default one
                self.assertEqual(defined.model, 'smb.pack.effect')
                for attribute in ('create="0"', 'edit="0"', 'delete="0"'):
                    self.assertIn(attribute, defined.arch_db)
                self.assertIn('create="0"', views['views'][kind]['arch'])  # the view served to the client is this one
        for name in ('counterparty_ref', 'amount_display', 'status', 'expires_at', 'message_text', 'store_id', 'receipt_ids'):
            self.assertIn(name, fields)
        self.assertIn('name="pending"', views['views']['search']['arch'])

    def test_the_list_shows_a_line_that_tells_requests_apart(self):
        effect = self.proposed()
        message = effect.payload['message']
        net = format(int(message['net_minor']), ',')
        self.assertEqual(effect.headline, f"대조 판정: {message['verdict']} · 순 합계: {net}원 · 요약: 합성 POS 대조 결과를 요약했습니다.")
        self.assertIn('name="headline"', self.views()['views']['list']['arch'])

    def test_a_budget_and_a_delegation_are_named_by_what_they_are_not_by_their_number(self):
        with self.priced('5000'):
            effect = self.proposed()
        budget = self.env_for()['smb.budget.account']._new(self.store, '점포 승인 예산', 'KRW', '90000', str(uuid4()))
        delegation = self.env_for()['smb.delegation']._grant(self.store, budget, [SEND], [COUNTERPARTY], '5000', 24, str(uuid4()))
        self.assertEqual(budget.display_name, '점포 승인 예산')
        self.assertTrue(delegation.display_name.startswith('점포 승인 예산 · 한 건당 5,000원 · '))
        self.assertTrue(delegation.display_name.endswith('까지'))
        self.assertNotIn(delegation.public_id, delegation.display_name)
        self.assertEqual(effect.status, 'pending')

    def test_the_menu_comes_right_after_the_store_and_an_empty_list_says_why(self):
        menu = self.env.ref(MENU).sudo()
        self.assertTrue(self.env.ref('agentic_smb.smb_store_menu').sequence < menu.sequence < self.env.ref('agentic_smb.smb_foundation_check_menu').sequence)
        self.assertIn('승인을 기다리는 요청이 없습니다', str(menu.action.help))

    def test_the_text_fields_are_computed_from_the_request_and_are_not_stored(self):
        fields = self.env['smb.pack.effect']._fields
        for name in ('amount_display', 'message_text', 'headline'):
            self.assertTrue(fields[name].compute)
            self.assertFalse(fields[name].store)

    def test_the_amount_is_written_in_won_and_the_message_is_written_for_reading(self):
        free = self.proposed()
        self.assertEqual(free.amount_display, '0원')
        with self.priced('1234567'):
            priced = self.proposed()
        self.assertEqual(priced.amount_display, '1,234,567원')
        lines = free.message_text.splitlines()
        self.assertIn('요약: 합성 POS 대조 결과를 요약했습니다.', lines)
        self.assertTrue(any(line.startswith('결제 합계: ') and line.endswith('원') for line in lines), lines)

    def test_the_message_shown_is_the_message_that_will_be_sent(self):
        effect = self.proposed()
        for key, value in effect.payload['message'].items():
            if isinstance(value, str) and not key.endswith('_minor') and key not in ('kind', 'connection_ref', 'verdict'):
                self.assertIn(value, effect.message_text)

    def test_only_members_of_the_store_see_its_requests(self):
        effect = self.proposed()
        seen = lambda user: effect in self.env['smb.pack.effect'].with_user(user).search([])  # noqa: E731
        self.assertTrue(seen(self.worker) and seen(self.manager) and seen(self.grantor))
        self.assertFalse(seen(self.outsider))
        self.assertFalse(seen(self.other_manager))

    def test_the_menu_is_under_the_app_and_opens_the_waiting_requests_first(self):
        menu = self.env.ref(MENU).sudo()
        self.assertEqual(menu.parent_id, self.env.ref(ROOT_MENU).sudo())
        action = menu.action
        self.assertEqual((action._name, action.res_model, action.view_mode), ('ir.actions.act_window', 'smb.pack.effect', 'list,form'))
        self.assertIn("'search_default_pending': 1", action.context)
        for user in (self.manager, self.worker):
            self.assertIn(menu.id, self.env['ir.ui.menu'].with_user(user)._visible_menu_ids())

    def test_the_form_shows_the_receipts_of_a_sent_request(self):
        effect, _budget, _delegation = self.approved()
        self.authorize(effect)
        self.receive(effect)
        effect.invalidate_recordset()
        self.assertEqual(effect.status, 'confirmed')
        self.assertEqual(len(effect.with_user(self.manager).receipt_ids), 1)


class PackEffectDecisionTest(ScreenFixture):
    """The owner decides in a wizard. The wizard calls the same server methods as the routes and adds no rule of its own."""

    def wizard(self, effect, kind, user=None, **values):
        return self.env['smb.pack.effect.decision'].with_user(user or self.manager).create(dict(effect_id=effect.id, kind=kind, **values))

    def refused_with(self, wizard, code, phrase):
        with self.assertRaises(UserError) as caught:
            wizard.action_confirm()
        self.assertNotIsInstance(caught.exception, ControlError)  # the owner reads a sentence, not a bare code
        message = str(caught.exception)
        self.assertIn(f'({code})', message)
        self.assertIn(phrase, message)

    def snapshot(self, effect):
        effect.invalidate_recordset()
        return (effect.status, effect.revision, effect.delegation_id.id, effect.budget_id.id, effect.decided_by_id.id, effect.decision_reason)

    def event_shape(self, kind, effect):
        return [{key: value for key, value in event.payload.items() if key not in ('effect_ref', 'run_ref')} for event in self.events(kind, effect)]

    # --- approve -------------------------------------------------------------------------------------------------------

    def test_approving_in_the_wizard_leaves_the_same_record_as_the_route(self):
        by_wizard, by_route = self.proposed(), self.proposed()
        _budget, delegation = self.grant()
        self.wizard(by_wizard, 'approve', delegation_id=delegation.id).action_confirm()
        self.approve(by_route, delegation)
        self.assertEqual(self.snapshot(by_wizard)[:5], self.snapshot(by_route)[:5])
        self.assertEqual((by_wizard.status, by_wizard.decided_by_id, by_wizard.delegation_id), ('approved', self.manager, delegation))
        self.assertTrue(by_wizard.decided_at)
        self.assertEqual(len(self.events('pack.effect.approved', by_wizard)), 1)
        self.assertEqual(self.event_shape('pack.effect.approved', by_wizard), self.event_shape('pack.effect.approved', by_route))

    def test_the_wizard_closes_so_that_the_request_screen_under_it_keeps_its_place_and_reloads(self):
        effect = self.proposed()
        _budget, delegation = self.grant()
        action = self.wizard(effect, 'approve', delegation_id=delegation.id).action_confirm()
        self.assertEqual(action, {'type': 'ir.actions.act_window_close'})

    def test_the_wizard_offers_only_the_delegations_that_can_carry_this_request(self):
        with self.priced('5000'):
            effect = self.proposed()
        _budget, good = self.grant(amount_limit='5000')
        self.grant(amount_limit='4999')  # the limit is below the amount of the request
        self.grant(counterparties=('another-mailbox',))
        self.grant(actions=('another_tool',))
        _budget, revoked = self.grant()
        revoked.with_user(self.manager)._revoke(revoked.revision, 'unit test')
        _budget, expired = self.grant()
        expired.sudo()._set({'valid_from': now(self.env) - timedelta(hours=2), 'valid_until': now(self.env) - timedelta(hours=1)})
        other_budget = self.env_for(self.other_manager)['smb.budget.account']._new(self.other_store, 'Other', 'KRW', '100000', str(uuid4()))
        self.env_for(self.other_manager)['smb.delegation']._grant(self.other_store, other_budget, [SEND], [COUNTERPARTY], '100000', 24, str(uuid4()))
        self.assertEqual(self.wizard(effect, 'approve').usable_delegation_ids, good)

    def test_a_delegation_must_be_chosen_to_approve(self):
        effect = self.proposed()
        with self.assertRaises(UserError) as caught:
            self.wizard(effect, 'approve').action_confirm()
        self.assertIn('위임', str(caught.exception))
        self.assertEqual(self.snapshot(effect)[0], 'pending')

    def test_a_refusal_of_the_server_is_read_as_a_sentence_with_its_code_and_changes_nothing(self):
        with self.priced('5000'):
            effect = self.proposed()
        before = self.snapshot(effect)
        cases = (
            ('delegation_scope', '허용한 도구나 상대', self.grant(counterparties=('another-mailbox',))[1]),
            ('delegation_limit', '한도를 넘습니다', self.grant(amount_limit='1000')[1]),
            ('budget_exhausted', '예산이 부족', self.grant(limit='1000')[1]),
        )
        for code, phrase, delegation in cases:
            with self.subTest(code=code):
                self.refused_with(self.wizard(effect, 'approve', delegation_id=delegation.id), code, phrase)
                self.assertEqual(self.snapshot(effect), before)
                self.assertFalse(self.events('pack.effect.approved', effect))

    def test_a_request_that_is_not_waiting_cannot_be_decided_again(self):
        effect = self.proposed()
        effect.with_user(self.manager)._decline('Not needed.', str(uuid4()))
        _budget, delegation = self.grant()
        self.refused_with(self.wizard(effect, 'approve', delegation_id=delegation.id), 'effect_transition_invalid', '이미 처리')
        self.assertEqual(self.snapshot(effect)[0], 'declined')

    def test_a_request_that_waited_too_long_says_so_and_is_not_approved(self):
        effect = self.proposed()
        _budget, delegation = self.grant()
        effect.sudo()._set({'expires_at': now(self.env) - timedelta(minutes=1)})
        action = self.wizard(effect, 'approve', delegation_id=delegation.id).action_confirm()
        self.assertEqual((action['type'], action['tag'], action['params']['type']), ('ir.actions.client', 'display_notification', 'warning'))
        self.assertIn('만료', action['params']['message'])
        self.assertEqual(action['params']['next'], {'type': 'ir.actions.act_window_close'})  # the screen under the dialog reloads, now as expired
        effect.invalidate_recordset()
        self.assertEqual((effect.status, effect.delegation_id.id), ('expired', False))
        self.assertEqual(len(self.events('pack.effect.expired', effect)), 1)

    def test_pressing_the_button_twice_decides_once(self):
        effect = self.proposed()
        _budget, delegation = self.grant()
        wizard = self.wizard(effect, 'approve', delegation_id=delegation.id)
        wizard.action_confirm()
        wizard.action_confirm()
        self.assertEqual((self.snapshot(effect)[0], len(self.events('pack.effect.approved', effect))), ('approved', 1))

    # --- decline and withdraw ------------------------------------------------------------------------------------------

    def test_declining_and_withdrawing_keep_the_reason(self):
        declined, withdrawn_pending, withdrawn_approved = self.proposed(), self.proposed(), self.proposed()
        _budget, delegation = self.grant()
        self.approve(withdrawn_approved, delegation)
        self.wizard(declined, 'decline', reason='금액이 맞지 않습니다.').action_confirm()
        self.wizard(withdrawn_pending, 'withdraw', reason='점주가 취소했습니다.').action_confirm()
        self.wizard(withdrawn_approved, 'withdraw', reason='승인 뒤 취소했습니다.').action_confirm()
        self.assertEqual([self.snapshot(effect)[0] for effect in (declined, withdrawn_pending, withdrawn_approved)],
                         ['declined', 'withdrawn', 'withdrawn'])
        self.assertEqual((declined.decision_reason, declined.decided_by_id), ('금액이 맞지 않습니다.', self.manager))
        self.assertEqual(withdrawn_approved.decision_reason, '승인 뒤 취소했습니다.')
        self.assertEqual(len(self.events('pack.effect.declined', declined)), 1)
        self.assertEqual(len(self.events('pack.effect.withdrawn', withdrawn_approved)), 1)

    def test_a_reason_is_needed_to_decline_or_withdraw(self):
        effect = self.proposed()
        for kind in ('decline', 'withdraw'):
            for reason in (False, '   '):
                with self.subTest(kind=kind, reason=reason):
                    self.refused_with(self.wizard(effect, kind, reason=reason), 'invalid_reason', '이유')
        self.assertEqual(self.snapshot(effect)[0], 'pending')

    # --- who may -------------------------------------------------------------------------------------------------------

    def test_a_store_user_who_is_not_a_manager_cannot_open_the_wizard(self):
        effect = self.proposed()
        _budget, delegation = self.grant()
        with self.assertRaises(AccessError):
            self.wizard(effect, 'approve', user=self.worker, delegation_id=delegation.id)
        self.assertEqual(self.snapshot(effect)[0], 'pending')

    def test_the_decision_buttons_are_for_managers_and_for_the_right_states(self):
        shown = {'action_open_approve': "invisible=\"status != 'pending'\"",
                 'action_open_decline': "invisible=\"status != 'pending'\"",
                 'action_open_withdraw': "invisible=\"status not in ('pending', 'approved')\""}
        for name, condition in shown.items():
            with self.subTest(button=name):
                manager_button = self.button(name)
                self.assertIsNotNone(manager_button)
                self.assertIn(condition, manager_button)
                self.assertIn('type="object"', manager_button)
                self.assertIsNone(self.button(name, self.worker))

    def test_the_buttons_open_the_wizard_for_this_request(self):
        effect = self.proposed()
        for kind in ('approve', 'decline', 'withdraw'):
            with self.subTest(kind=kind):
                action = getattr(effect.with_user(self.manager), f'action_open_{kind}')()
                self.assertEqual((action['res_model'], action['target'], action['context']['default_kind'], action['context']['default_effect_id']),
                                 ('smb.pack.effect.decision', 'new', kind, effect.id))

    def test_a_worker_cannot_open_the_wizard_from_the_model(self):
        effect = self.proposed()
        with self.assertRaises(ControlError) as caught:
            effect.with_user(self.worker).action_open_approve()
        self.assertEqual(caught.exception.code, 'role_forbidden')

    def test_the_wizard_has_no_rule_of_its_own(self):
        """It may call the three decisions and read; it never writes a request, a delegation or a budget."""
        source = inspect.getsource(models.pack_effect_wizard)
        for forbidden in ('_move(', '_set(', '.write(', 'next_state', 'import states', 'pack_effect_states', '_lock('):
            self.assertNotIn(forbidden, source)
        for required in ('_approve', '_decline', '_withdraw'):
            self.assertRegex(source, r'\.%s\b' % required)  # a call or a reference to the server method, not only a word in the docstring


class PackEffectGrantWizardTest(ScreenFixture):
    """The owner makes a budget and a delegation on the request screen. The wizard calls the same two server methods as the routes."""

    def priced_effect(self, amount='5000'):
        with self.priced(amount):
            return self.proposed()

    def wizard(self, effect, user=None, **values):
        action = effect.with_user(user or self.manager).action_open_grant()
        model = self.env['smb.pack.effect.grant'].with_user(user or self.manager).with_context(**action['context'])
        return model.create(values)

    def budget(self, limit='100000'):
        return self.env_for()['smb.budget.account']._new(self.store, 'Wizard budget ' + uuid4().hex[:6], 'KRW', limit, str(uuid4()))

    def counts(self):
        return tuple(self.env[name].sudo().search_count([]) for name in ('smb.budget.account', 'smb.delegation'))

    def delegation_of(self, action):
        return self.env['smb.delegation'].with_user(self.manager).browse(action['context']['default_delegation_id'])

    def event_shape(self, kind, ref_key, record):
        events = self.env['smb.control.event'].sudo().search([('kind', '=', kind)]).filtered(lambda event: event.payload.get(ref_key) == record.public_id)
        return [{key: value for key, value in event.payload.items() if not key.endswith('_ref')} for event in events]

    def refused_with(self, wizard, code):
        before = self.counts()
        with self.assertRaises(UserError) as caught:
            wizard.action_confirm()
        self.assertNotIsInstance(caught.exception, ControlError)
        self.assertIn(f'({code})', str(caught.exception))
        self.assertEqual(self.counts(), before)  # nothing was made, not even the new budget

    # --- the button and the starting values ------------------------------------------------------------------------------

    def test_the_wizard_starts_from_the_request_and_cannot_change_what_it_is_for(self):
        effect = self.priced_effect('5000')
        action = effect.with_user(self.manager).action_open_grant()
        self.assertEqual((action['res_model'], action['target']), ('smb.pack.effect.grant', 'new'))
        wizard = self.wizard(effect)
        self.assertEqual((wizard.effect_id, wizard.send_tool_key, wizard.counterparty_ref, wizard.amount_limit_minor, wizard.hours),
                         (effect, SEND, COUNTERPARTY, '5000', 24))
        arch = self.env.ref('agentic_smb.smb_pack_effect_grant_view_form').sudo().arch_db
        for name in ('send_tool_key', 'counterparty_ref'):
            self.assertRegex(arch, r'<field name="%s"[^>]*readonly="1"' % name)  # the delegation is for this request only

    def test_the_button_is_for_managers_and_for_a_request_that_waits(self):
        button = self.button('action_open_grant')
        self.assertIsNotNone(button)
        self.assertIn("invisible=\"status != 'pending'\"", button)
        self.assertIsNone(self.button('action_open_grant', self.worker))

    def test_only_a_manager_opens_or_runs_the_wizard(self):
        effect = self.priced_effect()
        with self.assertRaises(ControlError) as caught:
            effect.with_user(self.worker).action_open_grant()
        self.assertEqual(caught.exception.code, 'role_forbidden')
        before = self.counts()
        with self.assertRaises(AccessError):
            self.env['smb.pack.effect.grant'].with_user(self.worker).create({'effect_id': effect.id})
        self.assertEqual(self.counts(), before)

    # --- making the delegation ---------------------------------------------------------------------------------------

    def test_a_delegation_made_in_the_wizard_matches_the_one_the_route_makes(self):
        effect = self.priced_effect('5000')
        budget = self.budget()
        by_route = self.grant(amount_limit='5000')[1]
        before = self.counts()
        action = self.wizard(effect, budget_id=budget.id).action_confirm()
        by_wizard = self.delegation_of(action)
        self.assertEqual(self.counts(), (before[0], before[1] + 1))  # a delegation, and no new budget
        for name in ('store_id', 'permitted_action_keys', 'allowed_counterparty_refs', 'amount_limit_minor', 'grantor_id', 'status', 'revision'):
            self.assertEqual(by_wizard[name], by_route[name], name)
        self.assertEqual((by_wizard.budget_id, by_wizard.grantor_id), (budget, self.manager))
        self.assertEqual(by_wizard.valid_until - by_wizard.valid_from, timedelta(hours=24))
        self.assertEqual(self.event_shape('delegation.granted', 'delegation_ref', by_wizard), self.event_shape('delegation.granted', 'delegation_ref', by_route))

    def test_a_new_budget_is_made_in_the_same_step(self):
        effect = self.priced_effect('5000')
        before = self.counts()
        action = self.wizard(effect, new_budget_name='점포 승인 예산', new_budget_limit='80000').action_confirm()
        delegation = self.delegation_of(action)
        budget = delegation.budget_id
        self.assertEqual((budget.name, budget.limit_minor, budget.currency, budget.store_id), ('점포 승인 예산', '80000', 'KRW', self.store))
        self.assertEqual(self.counts(), (before[0] + 1, before[1] + 1))
        self.assertEqual(self.event_shape('budget.created', 'budget_ref', budget), [{'limit_minor': '80000'}])

    def test_the_approval_wizard_opens_with_the_new_delegation_chosen(self):
        effect = self.priced_effect('5000')
        action = self.wizard(effect, budget_id=self.budget().id).action_confirm()
        self.assertEqual((action['type'], action['res_model'], action['target'], action['context']['default_kind'], action['context']['default_effect_id']),
                         ('ir.actions.act_window', 'smb.pack.effect.decision', 'new', 'approve', effect.id))
        decision = self.env['smb.pack.effect.decision'].with_user(self.manager).with_context(**action['context']).create({})
        self.assertEqual(decision.delegation_id, self.delegation_of(action))
        self.assertIn(decision.delegation_id, decision.usable_delegation_ids)

    def test_from_the_request_to_the_one_authorization_to_send(self):
        self.enterContext(self.priced('5000'))  # the executor asks the send handler again, so the price must stay until the end
        effect = self.proposed()
        budget_action = self.wizard(effect, new_budget_name='끝까지 예산', new_budget_limit='10000').action_confirm()
        decision = self.env['smb.pack.effect.decision'].with_user(self.manager).with_context(**budget_action['context']).create({})
        decision.action_confirm()
        effect.invalidate_recordset()
        self.assertEqual(effect.status, 'approved')
        ticket = self.authorize(effect)
        self.assertEqual((ticket['status'], ticket['send_allowed']), ('dispatched', True))
        self.assertEqual((effect.budget_id.reserved_minor, effect.budget_id.limit_minor), ('5000', '10000'))

    def test_pressing_the_button_twice_makes_one_budget_and_one_delegation(self):
        effect = self.priced_effect('5000')
        wizard = self.wizard(effect, new_budget_name='두 번 누름', new_budget_limit='20000')
        before = self.counts()
        first, second = wizard.action_confirm(), wizard.action_confirm()
        self.assertEqual(first['context']['default_delegation_id'], second['context']['default_delegation_id'])
        self.assertEqual(self.counts(), (before[0] + 1, before[1] + 1))

    # --- what the wizard refuses ------------------------------------------------------------------------------------------

    def test_a_limit_below_the_request_or_a_period_out_of_range_makes_nothing(self):
        effect = self.priced_effect('5000')
        budget = self.budget()
        cases = (('delegation_limit', {'amount_limit_minor': '4999'}), ('invalid_delegation', {'hours': 0}),
                 ('invalid_delegation', {'hours': 721}), ('invalid_amount', {'amount_limit_minor': 'abc'}))
        for code, values in cases:
            with self.subTest(code=code, values=values):
                self.refused_with(self.wizard(effect, budget_id=budget.id, **values), code)

    def test_a_bad_new_budget_makes_nothing_not_even_the_delegation(self):
        effect = self.priced_effect('5000')
        cases = (('invalid_budget', {'new_budget_name': '   ', 'new_budget_limit': '80000'}),
                 ('invalid_budget', {'new_budget_name': 'x' * 101, 'new_budget_limit': '80000'}),
                 ('invalid_amount', {'new_budget_name': '예산', 'new_budget_limit': '0'}),
                 ('invalid_amount', {'new_budget_name': '예산', 'new_budget_limit': '80,000'}))
        for code, values in cases:
            with self.subTest(code=code, values=values):
                self.refused_with(self.wizard(effect, **values), code)

    def test_one_budget_must_be_named_either_by_choice_or_by_making_one(self):
        effect = self.priced_effect('5000')
        for values in ({}, {'new_budget_name': '예산'}, {'budget_id': self.budget().id, 'new_budget_name': '예산', 'new_budget_limit': '1000'}):
            with self.subTest(values=sorted(values)):
                before = self.counts()
                with self.assertRaises(UserError) as caught:
                    self.wizard(effect, **values).action_confirm()
                self.assertIn('예산', str(caught.exception))
                self.assertEqual(self.counts(), before)

    def test_a_budget_of_another_store_cannot_carry_the_delegation(self):
        effect = self.priced_effect('5000')
        other = self.env_for(self.other_manager)['smb.budget.account']._new(self.other_store, 'Other', 'KRW', '100000', str(uuid4()))
        before = self.counts()
        with self.assertRaises(UserError):
            self.wizard(effect, budget_id=other.id).action_confirm()
        self.assertEqual(self.counts(), before)

    def test_the_wizard_has_no_rule_of_its_own(self):
        """It may call the two creations and read; it never writes a budget or a delegation."""
        source = inspect.getsource(models.pack_effect_wizard)
        for forbidden in ('_make(', '_set(', '.write(', '.create(', '_lock('):
            self.assertNotIn(forbidden, source)
        for required in ('_new', '_grant'):
            self.assertRegex(source, r'\.%s\b' % required)
