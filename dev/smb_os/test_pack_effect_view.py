"""How an effect request is written for the store owner: the amount and the content of the message. No Odoo is needed."""

from datetime import datetime
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'custom_addons/agentic_smb'))

import pack_effect_view as view  # noqa: E402

NOTE = {'tool_key': 'send_settlement_note', 'draft_ref': 'd-1', 'draft_hash': 'h', 'counterparty_ref': 'settlement-mailbox',
        'amount_minor': '0', 'currency': 'KRW',
        'message': {'kind': 'settlement_note', 'connection_ref': 'c-1', 'verdict': 'needs_review', 'summary': '합성 POS 대조 결과를 요약했습니다.',
                    'difference_codes': ['payment_missing', 'refund_extra'], 'captured_minor': '12000', 'refunded_minor': '2000',
                    'net_minor': '10000', 'evidence_refs': ['e-1', 'e-2']}}


class AmountTest(unittest.TestCase):
    def test_won_is_written_with_thousands_separators(self):
        self.assertEqual([view.format_amount(value, 'KRW') for value in ('0', '5', '1000', '1234567', '9223372036854775807')],
                         ['0원', '5원', '1,000원', '1,234,567원', '9,223,372,036,854,775,807원'])

    def test_another_currency_keeps_its_code(self):
        self.assertEqual(view.format_amount('1500', 'USD'), '1,500 USD')

    def test_a_value_that_is_not_a_whole_number_is_shown_as_it_is(self):
        self.assertEqual([view.format_amount(value, 'KRW') for value in ('', 'abc', None, '-5', '1.5')], ['', 'abc', '', '-5', '1.5'])


class MessageTest(unittest.TestCase):
    def test_known_fields_get_a_korean_label_and_amounts_are_written_as_won(self):
        lines = view.describe_message(NOTE).splitlines()
        self.assertIn('요약: 합성 POS 대조 결과를 요약했습니다.', lines)
        self.assertIn('대조 판정: needs_review', lines)
        self.assertIn('결제 합계: 12,000원', lines)
        self.assertIn('환불 합계: 2,000원', lines)
        self.assertIn('순 합계: 10,000원', lines)

    def test_lists_are_joined_and_the_order_is_fixed(self):
        text = view.describe_message(NOTE)
        self.assertIn('차이 코드: payment_missing, refund_extra', text)
        self.assertIn('근거: e-1, e-2', text)
        self.assertEqual(text, view.describe_message(dict(reversed(list(NOTE.items())))))  # the same text whatever the order of the keys

    def test_a_field_without_a_label_is_shown_with_its_own_name(self):
        text = view.describe_message({'message': {'kind': 'x', 'shipping_note': '빠른 배송', 'count': 3}})
        self.assertIn('shipping_note: 빠른 배송', text)
        self.assertIn('count: 3', text)

    def test_a_request_without_a_message_says_so(self):
        for payload in ({}, {'message': None}, {'message': 'text'}, None, []):
            with self.subTest(payload=payload):
                self.assertEqual(view.describe_message(payload), view.NO_MESSAGE)

    def test_nested_values_are_written_as_compact_text(self):
        text = view.describe_message({'message': {'extra': {'b': 1, 'a': [1, 2]}}})
        self.assertIn('extra: {"a": [1, 2], "b": 1}', text)


class HeadlineTest(unittest.TestCase):
    """The list shows one line per request, so requests that look alike in the other columns can still be told apart."""

    def test_the_verdict_the_net_amount_and_the_summary_make_the_line(self):
        self.assertEqual(view.headline(NOTE), '대조 판정: needs_review · 순 합계: 10,000원 · 요약: 합성 POS 대조 결과를 요약했습니다.')

    def test_a_missing_part_is_left_out_and_a_request_without_a_message_has_no_line(self):
        self.assertEqual(view.headline({'currency': 'KRW', 'message': {'verdict': 'matched', 'net_minor': '8000'}}), '대조 판정: matched · 순 합계: 8,000원')
        for payload in ({}, {'message': None}, {'message': {'kind': 'x'}}, None, []):
            with self.subTest(payload=payload):
                self.assertEqual(view.headline(payload), '')

    def test_two_requests_that_differ_only_in_the_verdict_have_different_lines(self):
        other = {**NOTE, 'message': {**NOTE['message'], 'verdict': 'matched'}}
        self.assertNotEqual(view.headline(NOTE), view.headline(other))


class DelegationLabelTest(unittest.TestCase):
    """A delegation is chosen by what it allows, not by its number."""

    def test_the_label_names_the_budget_the_limit_and_the_end_of_the_period(self):
        until = datetime(2026, 11, 10, 13, 40)
        self.assertEqual(view.describe_delegation('점포 예산', '5000', until), '점포 예산 · 한 건당 5,000원 · 11/10 13:40까지')

    def test_a_label_is_still_written_when_a_part_is_missing(self):
        self.assertEqual(view.describe_delegation(False, '0', None), '예산 없음 · 한 건당 0원')
        self.assertEqual(view.describe_delegation('예산', None, datetime(2026, 1, 2, 3, 4)), '예산 · 01/02 03:04까지')


if __name__ == '__main__':
    unittest.main()
