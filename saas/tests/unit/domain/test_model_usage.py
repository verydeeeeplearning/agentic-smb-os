"""Model prices, the reservation bound and the budget rule. The cost formula must stay equal to the one in Odoo."""

import json
import re
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from saas.domain.errors import InvalidCallTransitionError, InvalidModelBudgetError, InvalidModelPriceError, InvalidUsagePeriodError
from saas.domain.model_usage import (CallStatus, ModelPrice, PeriodUsage, fail_call, fits_budget, open_call,
                                     settle_call, usage_period, valid_budget, valid_period)

ROOT = Path(__file__).resolve().parents[4]
PRICE = ModelPrice('gpt-6-luna', input_micro_usd_per_10_tokens=1, output_micro_usd_per_10_tokens=5)


class ModelPriceTest(unittest.TestCase):
    def test_cost_rounds_up_to_a_whole_micro_usd_like_agent_profile(self):
        self.assertEqual(PRICE.cost(1000, 200), 200)  # (1000*1 + 200*5 + 9) // 10
        self.assertEqual(PRICE.cost(0, 0), 0)
        self.assertEqual(PRICE.cost(1, 0), 1)  # one token still costs one micro USD
        self.assertEqual(PRICE.cost(10, 0), 1)
        self.assertEqual(PRICE.cost(11, 0), 2)

    def test_the_reservation_assumes_every_input_byte_is_a_token_and_the_whole_output_cap_is_used(self):
        self.assertEqual(PRICE.reserve(input_bytes=8000, max_output_tokens=1000), PRICE.cost(8000, 1000))

    def test_prices_must_be_positive_whole_numbers(self):
        for args in (('', 1, 1), ('m', 0, 1), ('m', 1, 0), ('m', -1, 1), ('m', 1.5, 1), ('m', True, 1)):
            with self.subTest(args=args):
                with self.assertRaises(InvalidModelPriceError):
                    ModelPrice(*args)

    def test_negative_token_counts_are_refused(self):
        with self.assertRaises(ValueError):
            PRICE.cost(-1, 0)
        with self.assertRaises(ValueError):
            PRICE.reserve(-1, 10)

    def test_the_copy_in_the_gateway_config_equals_the_rates_in_agent_profile(self):
        profile = (ROOT / 'custom_addons' / 'agentic_smb' / 'models' / 'agent_profile.py').read_text(encoding='utf-8')
        model = re.search(r"'model': '([^']+)'", profile).group(1)
        rates = {key: int(value) for key, value in re.findall(r"'(input_micro_usd_per_10_tokens|output_micro_usd_per_10_tokens)': (\d+)", profile)}
        configured = json.loads((ROOT / 'saas' / 'config' / 'model_prices.json').read_text(encoding='utf-8'))['models'][model]
        self.assertEqual(configured, rates)


class BudgetRuleTest(unittest.TestCase):
    def test_a_reservation_that_exactly_reaches_the_limit_fits_and_one_more_does_not(self):
        self.assertTrue(fits_budget(limit=1000, used_or_held=900, reserve=100))
        self.assertFalse(fits_budget(limit=1000, used_or_held=900, reserve=101))
        self.assertTrue(fits_budget(limit=1000, used_or_held=0, reserve=0))

    def test_a_zero_limit_blocks_every_call_that_could_cost_something(self):
        self.assertFalse(fits_budget(limit=0, used_or_held=0, reserve=1))


class UsagePeriodTest(unittest.TestCase):
    def test_the_period_is_the_utc_calendar_month(self):
        self.assertEqual(usage_period(datetime(2026, 11, 30, 23, 59, 59, tzinfo=timezone.utc)), '2026-11')
        self.assertEqual(usage_period(datetime(2026, 12, 1, 0, 0, 0, tzinfo=timezone.utc)), '2026-12')

    def test_a_local_time_is_converted_to_utc_first(self):
        seoul = timezone(timedelta(hours=9))
        self.assertEqual(usage_period(datetime(2026, 12, 1, 8, 0, tzinfo=seoul)), '2026-11')  # 2026-11-30 23:00 UTC

    def test_a_naive_time_is_refused(self):
        with self.assertRaises(ValueError):
            usage_period(datetime(2026, 11, 1))


class CallStatusTest(unittest.TestCase):
    def test_statuses_are_stable_text(self):
        self.assertEqual([status.value for status in CallStatus], ['held', 'settled', 'unknown', 'rejected'])


NOW = datetime(2026, 11, 8, 9, 0, tzinfo=timezone.utc)
EMPTY = PeriodUsage(settled_micro_usd=0, held_micro_usd=0, rejected_calls=0, calls=0)


def opened(usage=EMPTY, *, limit=1000, reserve=100):
    return open_call(usage, limit=limit, call_id='call-1', tenant_id='cafe1', model='gpt-6-luna', reserve=reserve, now=NOW)


class OpenCallTest(unittest.TestCase):
    def test_a_call_that_fits_is_held_with_its_reservation(self):
        record = opened()
        self.assertEqual((record.status, record.reserved_micro_usd, record.period), (CallStatus.HELD, 100, '2026-11'))
        self.assertIsNone(record.actual_micro_usd)

    def test_a_call_over_the_budget_is_rejected_and_keeps_the_reservation_it_would_have_needed(self):
        record = opened(PeriodUsage(settled_micro_usd=500, held_micro_usd=450, rejected_calls=0, calls=3))
        self.assertEqual((record.status, record.reserved_micro_usd), (CallStatus.REJECTED, 100))

    def test_held_and_settled_money_both_count_against_the_budget(self):
        usage = PeriodUsage(settled_micro_usd=400, held_micro_usd=400, rejected_calls=0, calls=2)
        self.assertEqual(usage.used_or_held_micro_usd, 800)
        self.assertEqual(opened(usage, reserve=200).status, CallStatus.HELD)
        self.assertEqual(opened(usage, reserve=201).status, CallStatus.REJECTED)


class CallLifecycleTest(unittest.TestCase):
    def test_a_held_call_settles_with_the_real_cost_and_tokens(self):
        record = settle_call(opened(), actual_micro_usd=40, input_tokens=100, output_tokens=20, response_id='resp_1')
        self.assertEqual((record.status, record.actual_micro_usd, record.input_tokens, record.output_tokens, record.response_id),
                         (CallStatus.SETTLED, 40, 100, 20, 'resp_1'))

    def test_a_real_cost_above_the_reservation_is_recorded_as_it_is(self):
        record = settle_call(opened(), actual_micro_usd=101, input_tokens=1, output_tokens=1, response_id=None)
        self.assertEqual(record.actual_micro_usd, 101)
        self.assertEqual(opened(PeriodUsage(settled_micro_usd=101 + 900, held_micro_usd=0, rejected_calls=0, calls=1), reserve=1).status,
                         CallStatus.REJECTED)  # the next call sees the overrun

    def test_a_failed_call_keeps_its_reservation_as_unknown(self):
        record = fail_call(opened())
        self.assertEqual((record.status, record.reserved_micro_usd, record.actual_micro_usd), (CallStatus.UNKNOWN, 100, None))

    def test_only_a_held_call_can_change(self):
        for record in (settle_call(opened(), actual_micro_usd=0, input_tokens=0, output_tokens=0, response_id=None), fail_call(opened()),
                       opened(PeriodUsage(1000, 0, 0, 1))):
            with self.subTest(status=record.status):
                with self.assertRaises(InvalidCallTransitionError):
                    settle_call(record, actual_micro_usd=0, input_tokens=0, output_tokens=0, response_id=None)
                with self.assertRaises(InvalidCallTransitionError):
                    fail_call(record)


class ChosenValuesTest(unittest.TestCase):
    def test_a_budget_is_a_whole_number_of_zero_or_more(self):
        self.assertEqual((valid_budget(0), valid_budget(2_000_000)), (0, 2_000_000))
        for bad in (-1, 1.5, '5', True, None):
            with self.subTest(budget=bad):
                with self.assertRaises(InvalidModelBudgetError):
                    valid_budget(bad)

    def test_a_period_is_a_year_and_a_month(self):
        self.assertEqual(valid_period('2026-11'), '2026-11')
        for bad in ('2026-13', '2026-00', '202611', '2026-1', 'now', None, '2026-11 ', 2026):
            with self.subTest(period=bad):
                with self.assertRaises(InvalidUsagePeriodError):
                    valid_period(bad)


if __name__ == '__main__':
    unittest.main()
