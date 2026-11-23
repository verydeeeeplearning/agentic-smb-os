from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
import unittest

ADDON = Path(__file__).resolve().parents[2] / 'custom_addons' / 'agentic_smb'
sys.path.insert(0, str(ADDON))

from decision_card_contract import DecisionCard, local_date, notice_change  # noqa: E402

NOW = datetime(2026, 11, 20, 15, tzinfo=timezone.utc)


def card(kind='replenishment.purchase', **values):
    approval = kind in ('core.pack_effect', 'replenishment.purchase')
    fields = dict(kind=kind, source_ref='unit-request', record_id=8, store_id=2, timezone='Asia/Seoul',
                  question='발주를 승인하시겠습니까?', reason='재고가 부족합니다.', impact='공급자에게 발주합니다.',
                  amount_minor='10000' if approval else None, lines=(), evidence=('unit-evidence',),
                  opened_at=NOW - timedelta(hours=4), expires_at=NOW + timedelta(hours=1) if approval else None,
                  expiry_text='발주하지 않았습니다.' if approval else '', actions=('open', 'approve') if approval else ('open', 'acknowledge'),
                  status='pending' if approval else 'open')
    return DecisionCard(**dict(fields, **values))


class DecisionCardContractTest(unittest.TestCase):
    def test_invalid_card_values_are_rejected(self):
        for values in ({'kind': 'unknown'}, {'source_ref': ''}, {'store_id': True}, {'question': ' '}, {'amount_minor': 10},
                       {'amount_minor': '001'}, {'amount_minor': '-1'}, {'amount_minor': '1.1'}, {'amount_minor': None},
                       {'expires_at': None}, {'expires_at': NOW.replace(tzinfo=None)}, {'actions': ('delegate',)},
                       {'evidence': ({'payload': 'should be a reference'},)}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                card(**values)

    def test_alerts_only_offer_open_and_acknowledge_without_amount_or_deadline(self):
        alert = card('pos.unmapped_product')
        for values in ({'actions': ('open', 'approve')}, {'amount_minor': '0'}, {'expires_at': NOW}):
            with self.subTest(values=values), self.assertRaises(ValueError):
                replace(alert, **values)

    def test_business_date_turns_at_local_midnight(self):
        self.assertEqual(str(local_date(NOW - timedelta(minutes=1), 'Asia/Seoul')), '2026-11-20')
        self.assertEqual(str(local_date(NOW, 'Asia/Seoul')), '2026-11-21')

    def test_purchase_notice_changes_once_per_transition(self):
        request = card()
        self.assertEqual(notice_change(request, NOW), 'create')
        self.assertIsNone(notice_change(request, NOW - timedelta(minutes=1), exists=True))
        self.assertEqual(notice_change(request, NOW + timedelta(minutes=1), exists=True), 'remind')
        self.assertIsNone(notice_change(request, NOW + timedelta(minutes=1), exists=True, reminded=True))
        self.assertIsNone(notice_change(request, NOW + timedelta(hours=2), exists=True))
        self.assertEqual(notice_change(replace(request, status='expired'), NOW, exists=True), 'expire')
        self.assertIsNone(notice_change(replace(request, status='expired'), NOW, exists=True, expiry_notified=True))
        self.assertEqual(notice_change(replace(request, status='confirmed'), NOW, exists=True), 'close')
        self.assertIsNone(notice_change(replace(request, status='confirmed'), NOW))

    def test_pack_and_alerts_create_once_without_deadline_notifications(self):
        request = card('core.pack_effect')
        alert = card('operations.incident')
        self.assertEqual(notice_change(request, NOW), 'create')
        self.assertIsNone(notice_change(request, NOW, exists=True))
        self.assertEqual(notice_change(replace(request, status='expired'), NOW, exists=True), 'close')
        self.assertEqual(notice_change(alert, NOW), 'create')
        self.assertIsNone(notice_change(alert, NOW, exists=True))
        self.assertEqual(notice_change(replace(alert, status='closed'), NOW, exists=True), 'close')
        self.assertEqual(notice_change(None, NOW, exists=True), 'close')
