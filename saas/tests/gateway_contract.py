"""Behaviour every GatewayAccountPort and UsageLedgerPort must have. The in-memory fakes and the PostgreSQL stores run the same tests."""

import threading
from datetime import datetime, timedelta, timezone

from saas.application.errors import CallNotFoundError, GatewayAccountExistsError, GatewayAccountNotFoundError
from saas.domain.errors import InvalidCallTransitionError
from saas.domain.model_usage import CallStatus, PeriodUsage, Purpose, fail_call, open_call, settle_call
from saas.domain.secret import Secret

NOW = datetime(2026, 11, 8, 9, 0, tzinfo=timezone.utc)
PERIOD = '2026-11'


class AccountContract:
    """A subclass supplies make_accounts()."""

    def setUp(self):
        self.accounts = self.make_accounts()

    def test_an_opened_account_is_found_by_its_token_with_its_limit(self):
        self.accounts.open('cafe1', Secret('tok-1'), 5000)
        account = self.accounts.find_by_token(Secret('tok-1'))
        self.assertEqual((account.tenant_id, account.active, account.monthly_limit_micro_usd), ('cafe1', True, 5000))

    def test_an_unknown_token_finds_nothing_even_when_it_differs_only_slightly(self):
        self.accounts.open('cafe1', Secret('tok-1'), 5000)
        for token in ('tok-2', 'tok-1 ', 'TOK-1', ' tok-1', 'tok-'):
            with self.subTest(token=token):
                self.assertIsNone(self.accounts.find_by_token(Secret(token)))

    def test_an_account_is_found_by_its_tenant_too(self):
        self.accounts.open('cafe1', Secret('tok-1'), 5000)
        self.assertEqual(self.accounts.find_by_tenant('cafe1'), self.accounts.find_by_token(Secret('tok-1')))
        self.assertIsNone(self.accounts.find_by_tenant('ghost'))

    def test_each_tenant_is_found_by_its_own_token(self):
        self.accounts.open('cafe1', Secret('tok-1'), 1)
        self.accounts.open('shop2', Secret('tok-2'), 2)
        self.assertEqual(self.accounts.find_by_token(Secret('tok-2')).tenant_id, 'shop2')

    def test_build_token_is_idempotent_and_unique_across_purposes(self):
        self.accounts.open('cafe1', Secret('ops-1'), 200)
        self.assertTrue(self.accounts.issue_build_token('cafe1', lambda: Secret('build-1')))
        self.assertFalse(self.accounts.issue_build_token('cafe1', lambda: self.fail('already issued')))
        self.assertEqual(self.accounts.find_by_token(Secret('build-1')).purpose, Purpose.BUILD)
        self.assertEqual(self.accounts.find_by_token(Secret('ops-1')).purpose, Purpose.OPERATIONS)
        with self.assertRaises(GatewayAccountExistsError):
            self.accounts.open('shop2', Secret('build-1'), 200)
        with self.assertRaises(GatewayAccountExistsError):
            self.accounts.open('shop2', Secret('ops-2'), 200, build_token=Secret('ops-1'))

    def test_a_second_account_for_the_same_tenant_is_refused_and_the_first_token_still_works(self):
        self.accounts.open('cafe1', Secret('tok-1'), 5000)
        with self.assertRaises(GatewayAccountExistsError):
            self.accounts.open('cafe1', Secret('tok-9'), 9000)
        self.assertEqual(self.accounts.find_by_token(Secret('tok-1')).monthly_limit_micro_usd, 5000)
        self.assertIsNone(self.accounts.find_by_token(Secret('tok-9')))

    def test_deactivating_and_activating_changes_only_that_tenant(self):
        self.accounts.open('cafe1', Secret('tok-1'), 1)
        self.accounts.open('shop2', Secret('tok-2'), 2)
        self.accounts.set_active('cafe1', False)
        self.assertFalse(self.accounts.find_by_token(Secret('tok-1')).active)
        self.assertTrue(self.accounts.find_by_token(Secret('tok-2')).active)
        self.accounts.set_active('cafe1', True)
        self.assertTrue(self.accounts.find_by_token(Secret('tok-1')).active)

    def test_the_limit_can_be_changed(self):
        self.accounts.open('cafe1', Secret('tok-1'), 1)
        self.accounts.set_limit('cafe1', 777)
        self.assertEqual(self.accounts.find_by_token(Secret('tok-1')).monthly_limit_micro_usd, 777)

    def test_changing_an_unknown_tenant_is_reported(self):
        with self.assertRaises(GatewayAccountNotFoundError):
            self.accounts.set_active('ghost', False)
        with self.assertRaises(GatewayAccountNotFoundError):
            self.accounts.set_limit('ghost', 1)

    def test_a_closed_account_no_longer_authenticates_and_closing_again_is_harmless(self):
        self.accounts.open('cafe1', Secret('tok-1'), 1)
        self.accounts.close('cafe1')
        self.accounts.close('cafe1')
        self.accounts.close('never-existed')
        self.assertIsNone(self.accounts.find_by_token(Secret('tok-1')))

    def test_a_tenant_can_get_a_new_account_after_closing_the_old_one(self):
        self.accounts.open('cafe1', Secret('tok-1'), 1)
        self.accounts.close('cafe1')
        self.accounts.open('cafe1', Secret('tok-2'), 2)
        self.assertIsNone(self.accounts.find_by_token(Secret('tok-1')))
        self.assertEqual(self.accounts.find_by_token(Secret('tok-2')).tenant_id, 'cafe1')


def opened(usage, *, call_id='call-1', tenant_id='cafe1', reserve=100, limit=1000, now=NOW):
    return open_call(usage, limit=limit, call_id=call_id, tenant_id=tenant_id, model='gpt-6-luna', reserve=reserve, now=now)


class LedgerContract:
    """A subclass supplies make_ledger()."""

    def setUp(self):
        self.ledger = self.make_ledger()

    def record(self, call_id='call-1', tenant_id='cafe1', period=PERIOD, **options):
        return self.ledger.record_call(tenant_id, period, lambda usage: opened(usage, call_id=call_id, tenant_id=tenant_id, **options))

    def test_the_first_decision_sees_an_empty_period(self):
        seen = []
        self.ledger.record_call('cafe1', PERIOD, lambda usage: seen.append(usage) or opened(usage))
        self.assertEqual(seen, [PeriodUsage(0, 0, 0, 0)])

    def test_the_stored_record_comes_back_unchanged(self):
        stored = self.record()
        self.assertEqual(self.ledger.get('call-1'), stored)
        self.assertEqual((stored.status, stored.reserved_micro_usd, stored.created_at), (CallStatus.HELD, 100, NOW))

    def test_an_unknown_call_is_none(self):
        self.assertIsNone(self.ledger.get('nope'))

    def test_only_settled_responses_of_the_same_tenant_and_purpose_confirm(self):
        from saas.application.confirm_model_responses import ConfirmModelResponses
        from saas.domain.model_usage import Purpose

        self.record('mine')
        self.record('other', tenant_id='cafe2')
        for key in ('mine', 'other'):
            self.ledger.change_call(key, lambda held: settle_call(
                held, actual_micro_usd=1, input_tokens=1, output_tokens=1, response_id='resp_' + key))
        confirm = ConfirmModelResponses(self.ledger)
        refs = ('resp_mine', 'resp_other', 'resp_missing')
        self.assertEqual(confirm.execute('cafe1', refs, purpose=Purpose.OPERATIONS), refs[1:])
        self.assertEqual(confirm.execute('cafe1', refs, purpose=Purpose.BUILD), refs)

    def test_the_usage_of_every_tenant_is_listed_for_a_period_and_equals_the_usage_of_each(self):
        self.record('call-1', tenant_id='cafe1', reserve=100)
        self.record('call-2', tenant_id='cafe1', reserve=200)
        self.record('call-3', tenant_id='cafe2', reserve=5000)  # rejected
        self.record('call-4', tenant_id='cafe3', period='2026-10', reserve=100, now=NOW - timedelta(days=30))  # another month
        self.ledger.change_call('call-1', lambda held: settle_call(held, actual_micro_usd=40, input_tokens=1, output_tokens=1, response_id=None))
        listed = self.ledger.usage_by_tenant(PERIOD)
        self.assertEqual(list(listed), ['cafe1', 'cafe2'])
        for tenant_id in ('cafe1', 'cafe2'):
            self.assertEqual(listed[tenant_id], self.ledger.usage(tenant_id, PERIOD))
        self.assertEqual(listed['cafe1'], PeriodUsage(settled_micro_usd=40, held_micro_usd=200, rejected_calls=0, calls=2))
        self.assertEqual(listed['cafe2'], PeriodUsage(settled_micro_usd=0, held_micro_usd=0, rejected_calls=1, calls=1))

    def test_a_period_without_calls_lists_nobody(self):
        self.assertEqual(dict(self.ledger.usage_by_tenant('2026-01')), {})

    def test_held_calls_count_as_held_and_a_rejected_call_counts_only_as_rejected(self):
        self.record('call-1', reserve=100)
        self.record('call-2', reserve=200)
        self.record('call-3', reserve=5000)  # over the limit of 1000
        self.assertEqual(self.ledger.usage('cafe1', PERIOD), PeriodUsage(settled_micro_usd=0, held_micro_usd=300, rejected_calls=1, calls=3))

    def test_settling_moves_the_reservation_to_the_real_cost(self):
        self.record('call-1', reserve=100)
        changed = self.ledger.change_call('call-1', lambda held: settle_call(held, actual_micro_usd=40, input_tokens=100, output_tokens=20,
                                                                              response_id='resp_1'))
        self.assertEqual((changed.status, changed.actual_micro_usd, changed.input_tokens, changed.output_tokens, changed.response_id),
                         (CallStatus.SETTLED, 40, 100, 20, 'resp_1'))
        self.assertEqual(self.ledger.get('call-1'), changed)
        self.assertEqual(self.ledger.usage('cafe1', PERIOD), PeriodUsage(40, 0, 0, 1))

    def test_an_unknown_call_keeps_its_reservation_held(self):
        self.record('call-1', reserve=100)
        self.ledger.change_call('call-1', fail_call)
        self.assertEqual(self.ledger.usage('cafe1', PERIOD), PeriodUsage(0, 100, 0, 1))

    def test_a_response_id_can_be_missing(self):
        self.record('call-1')
        changed = self.ledger.change_call('call-1', lambda held: settle_call(held, actual_micro_usd=0, input_tokens=0, output_tokens=0,
                                                                              response_id=None))
        self.assertIsNone(changed.response_id)

    def test_changing_an_unknown_call_is_reported(self):
        with self.assertRaises(CallNotFoundError):
            self.ledger.change_call('nope', fail_call)

    def test_a_call_that_was_already_settled_cannot_change_again(self):
        self.record('call-1')
        self.ledger.change_call('call-1', lambda held: settle_call(held, actual_micro_usd=1, input_tokens=1, output_tokens=1, response_id=None))
        with self.assertRaises(InvalidCallTransitionError):
            self.ledger.change_call('call-1', fail_call)
        self.assertEqual(self.ledger.get('call-1').status, CallStatus.SETTLED)

    def test_periods_and_tenants_are_counted_apart(self):
        self.record('call-1', period='2026-10', reserve=100, now=NOW - timedelta(days=30))
        self.record('call-2', tenant_id='shop2', reserve=300)
        self.record('call-3', reserve=50)
        self.assertEqual(self.ledger.usage('cafe1', PERIOD).held_micro_usd, 50)
        self.assertEqual(self.ledger.usage('cafe1', '2026-10').held_micro_usd, 100)
        self.assertEqual(self.ledger.usage('shop2', PERIOD).held_micro_usd, 300)
        self.assertEqual(self.ledger.usage('ghost', PERIOD), PeriodUsage(0, 0, 0, 0))

    def test_an_error_while_deciding_stores_nothing(self):
        def failing(_usage):
            raise RuntimeError('boom')

        with self.assertRaises(RuntimeError):
            self.ledger.record_call('cafe1', PERIOD, failing)
        self.assertEqual(self.ledger.usage('cafe1', PERIOD), PeriodUsage(0, 0, 0, 0))

    def test_a_call_id_is_used_once(self):
        self.record('call-1')
        with self.assertRaises(Exception):
            self.record('call-1')

    def test_calls_at_the_same_moment_cannot_take_more_than_the_limit(self):
        records, guard = [], threading.Lock()

        def run(index):
            record = self.record(f'call-{index}', reserve=100, limit=300)
            with guard:
                records.append(record)

        threads = [threading.Thread(target=run, args=(n,)) for n in range(10)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
        self.assertEqual(sorted(record.status.value for record in records), ['held'] * 3 + ['rejected'] * 7)
        self.assertEqual(self.ledger.usage('cafe1', PERIOD), PeriodUsage(0, 300, 7, 10))

    def test_times_come_back_in_utc(self):
        self.record()
        self.assertEqual(self.ledger.get('call-1').created_at.utcoffset(), timedelta(0))

