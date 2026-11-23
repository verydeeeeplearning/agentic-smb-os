from dataclasses import replace
from datetime import datetime, timedelta, timezone
from unittest.mock import patch
from uuid import uuid4
from zoneinfo import ZoneInfo

from odoo import Command
from odoo.addons.agentic_smb.api.registries import DecisionCard, local_date
from odoo.addons.agentic_smb.api.registries import DecisionSource, decision_source
from odoo.addons.agentic_smb.models.decision_source import _SOURCES
from odoo.addons.agentic_smb.tests.test_operations import toss_fixture
from odoo.addons.base.tests.common import BaseCommon
from odoo.exceptions import AccessError
from odoo.tests import new_test_user

MODEL = 'smb.decision.notice'
CRON = 'agentic_smb_workspace.decision_notice_cron'
KIND = 'replenishment.purchase'
USER_GROUP = 'agentic_smb.group_smb_user'
MANAGER_GROUP = 'agentic_smb.group_smb_manager'


class TestDecisionNotice(BaseCommon):
    _test_user_groups = ()

    @classmethod
    def default_env_context(cls):
        return {'no_reset_password': True}

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.enterClassContext(toss_fixture(cls.env))
        cls.owner = new_test_user(cls.env, login='notice_owner', groups=MANAGER_GROUP, company_id=cls.company.id, tz='Asia/Seoul')
        cls.member = new_test_user(cls.env, login='notice_member', groups=MANAGER_GROUP, company_id=cls.company.id)
        else_company = cls.env['res.company'].sudo().create({'name': 'No notice access'})
        cls.outsider = new_test_user(cls.env, login='notice_outsider', groups=USER_GROUP, company_id=else_company.id,
                                    company_ids=[Command.set(else_company.ids)])
        cls.store = cls.env['smb.store'].with_user(cls.owner).create({'name': '결정 시험', 'member_ids': [Command.link(cls.member.id)]})
        connection = cls.env['smb.provider.connection'].with_user(cls.owner)._new(
            cls.store, '알림 시험 연결', '420000000003', 'mock_contract', 'local:mock-contract', str(uuid4()))
        cls.original = connection._incident('data_stale', '수집이 늦어졌습니다.')

    def setUp(self):
        super().setUp()
        self.notices = self.env[MODEL].sudo()
        self.now = datetime.now(timezone.utc).replace(microsecond=0)
        self.card = DecisionCard(kind=KIND, source_ref='test-purchase', record_id=self.original.id,
                                 store_id=self.store.id, timezone=self.store.timezone, question='콩 10개 발주를 승인하시겠습니까?',
                                 reason='재고 부족', impact='발주 확정', amount_minor='12000', evidence=(self.original.public_id,),
                                 lines=(), opened_at=self.now - timedelta(hours=4), expires_at=self.now + timedelta(hours=2),
                                 expiry_text='발주 초안을 취소합니다.', actions=('open', 'approve'), status='pending')
        self.cards = {self.card.source_ref: self.card}
        self.recipients = {self.owner.id: 'decider', self.member.id: 'creator'}
        self.expirations = 0
        case = self
        self.enterContext(patch.dict(_SOURCES))
        _SOURCES.pop(KIND, None)

        @decision_source(KIND)
        class NoticeFixture(DecisionSource):
            model = 'smb.operations.incident'

            def _notice_cards(self, since):
                return case.cards.values()

            def _decision_card(self, source_ref):
                return case.cards.get(source_ref)

            def _decision_recipients(self, record):
                return case.recipients

            def _decision_expire(self):
                case.expirations += 1

        self.enterContext(patch('odoo.addons.agentic_smb_workspace.models.decision_notice.decision_sources',
                                side_effect=lambda env: (NoticeFixture(env),)))

    def lookup(self, ref=None):
        return self.notices.search([('source_kind', '=', KIND), ('source_ref', '=', ref or self.card.source_ref)])

    def reconcile(self, at=None):
        return self.notices._reconcile(at=at or self.now)

    def mail_count(self):
        return self.env['mail.mail'].sudo().search_count([])

    def test_due_activity_appears_in_the_user_menu_without_mail_or_duplicates(self):
        before = self.mail_count()
        self.reconcile()
        notice = self.lookup()
        activity = notice.activity_ids
        self.assertEqual(len(notice), 1)
        self.assertEqual(activity.user_id, self.owner)
        self.assertEqual(activity.date_deadline, local_date(self.card.opened_at, self.card.timezone))
        self.assertIn(self.card.expires_at.astimezone(ZoneInfo(self.card.timezone)).strftime('%H:%M'), activity.summary)
        groups = self.env['res.users'].with_user(self.owner)._get_activity_groups()
        self.assertEqual(next(group['total_count'] for group in groups if group['model'] == MODEL), 1)
        self.reconcile()
        self.assertEqual((self.lookup(), notice.activity_ids, self.mail_count()), (notice, activity, before))

    def test_reminder_and_expiry_are_delivered_once_after_the_source_moves(self):
        before = self.mail_count()
        self.reconcile()
        notice = self.lookup()
        activity = notice.activity_ids
        due = self.card.expires_at
        self.reconcile(due - timedelta(minutes=61))
        self.assertFalse(notice.reminded_at)
        self.reconcile(due - timedelta(minutes=59))
        self.assertEqual(notice.activity_ids, activity)
        self.assertIn('기한 1시간 이내', activity.summary)
        reminded = notice.reminded_at
        self.reconcile(due - timedelta(minutes=15))
        self.assertEqual(notice.reminded_at, reminded)
        self.reconcile(due + timedelta(minutes=1))
        self.assertFalse(notice.expiry_notified_at)
        self.assertEqual(self.lookup(), notice)

        self.cards[self.card.source_ref] = replace(self.card, status='expired', actions=('open',))
        self.reconcile(due + timedelta(minutes=2))
        self.assertFalse(activity.exists())
        expired = self.lookup()
        self.assertEqual(set(expired.user_id.ids), {self.owner.id, self.member.id})
        activities = expired.activity_ids
        self.assertEqual(len(activities), 2)
        self.assertTrue(all('초안을 취소했습니다' in summary for summary in activities.mapped('summary')))
        self.assertTrue(all(expired.mapped('expiry_notified_at')))
        self.reconcile(due + timedelta(minutes=3))
        self.assertEqual((expired.activity_ids, self.mail_count(), self.expirations), (activities, before, 7))

    def test_one_broken_request_is_retried_without_blocking_another(self):
        self.cards['test-other'] = replace(self.card, source_ref='test-other')
        original = type(self.notices)._reconcile_request

        def fail_first(model, source, ref, card, stamp):
            if ref == self.card.source_ref:
                raise RuntimeError('test notice failure')
            return original(model, source, ref, card, stamp)

        with patch.object(type(self.notices), '_reconcile_request', fail_first), self.assertLogs(level='ERROR') as evidence:
            self.reconcile()
        self.assertFalse(self.lookup())
        self.assertEqual(len(self.lookup('test-other').activity_ids), 1)
        self.assertTrue(any('test notice failure' in line for line in evidence.output))
        self.reconcile()
        self.assertEqual(len(self.lookup().activity_ids), 1)

    def test_cron_records_two_distinct_future_instants_and_does_not_duplicate_them(self):
        cron = self.env.ref(CRON)
        self.assertEqual((cron.interval_number, cron.interval_type, cron.user_id, cron.code),
                         (15, 'minutes', self.env.ref('base.user_root'), 'model._reconcile()'))
        trigger = self.env['ir.cron.trigger'].sudo()
        domain = [('cron_id', '=', cron.id)]
        before = set(trigger.search(domain).ids)
        self.reconcile()
        expected = {when.replace(tzinfo=None) for when in (self.card.expires_at, self.card.expires_at - timedelta(hours=1))}
        created = trigger.search(domain).filtered(lambda item: item.id not in before)
        self.assertEqual(set(created.mapped('call_at')), expected)
        self.reconcile()
        self.assertEqual(trigger.search(domain).filtered(lambda item: item.id not in before), created)

    def test_only_the_recipient_can_read_and_only_while_the_source_is_accessible(self):
        self.reconcile()
        notice = self.lookup()
        owner_notice = notice.with_user(self.owner)
        self.assertTrue(owner_notice.read(['source_kind']))
        self.assertEqual(owner_notice.action_open_source()['res_id'], self.original.id)
        for user in (self.member, self.outsider):
            with self.assertRaises(AccessError):
                notice.with_user(user).read(['source_kind'])
            with self.assertRaises(AccessError):
                notice.with_user(user).action_open_source()
        for operation in ('create', 'write', 'unlink'):
            self.assertFalse(owner_notice.has_access(operation), operation)
        elsewhere = self.env['smb.store'].with_user(self.member).create({'name': '다른 사업장'})
        connection = self.env['smb.provider.connection'].with_user(self.member)._new(
            elsewhere, '다른 연결', '420000000004', 'mock_contract', 'local:mock-contract', str(uuid4()))
        hidden = connection._incident('data_stale', '다른 사업장 경보')
        notice.source_res_id = hidden.id
        self.assertTrue(owner_notice.has_access('read'))
        with self.assertRaises(AccessError):
            owner_notice.action_open_source()
        self.store.sudo().member_ids = [Command.unlink(self.owner.id)]
        with self.assertRaises(AccessError):
            owner_notice.action_open_source()
