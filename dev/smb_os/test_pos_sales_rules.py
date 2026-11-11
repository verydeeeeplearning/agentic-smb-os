"""Server-side rules for provider orders. No Odoo is needed; the snapshots come from the real client code."""

import copy
from datetime import date, datetime, timedelta
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'custom_addons/agentic_smb_pos_sales'))

from mock_toss_place import catalog_for, rows_for  # noqa: E402
from pos_sales_rules import (FULFILMENT, NOTE_FIELDS, READINESS, RuleError, blocking_lines, check_close_note, check_item,  # noqa: E402
                             check_collect_minutes, check_order, clean_code, close_note, collection_due, collection_window, covered,
                             lines_total, moment, parse_day, reached, readiness, reconcile,
                             review_reason, sale_plan, sample, unit_minor)
from toss_place import item_snapshot, order_snapshot  # noqa: E402

ALL_CODES = {'SKU-WATER-500', 'SKU-RAMEN-01', 'SKU-UMBRELLA'}


def order(index, **changes):
    snapshot = order_snapshot(copy.deepcopy(rows_for('retail')[index]))
    snapshot.update(changes)
    return snapshot


class TestMoment(unittest.TestCase):
    def test_a_time_with_no_utc_time_is_a_rule_error_and_not_an_overflow(self):
        for value in ('9999-12-31T23:59:59-01:00', '0001-01-01T00:00:00+01:00'):
            with self.subTest(value=value), self.assertRaises(RuleError) as caught:
                moment(value)
            self.assertEqual(caught.exception.code, 'invalid_provider_time')
        self.assertEqual(moment('2026-11-10T09:00:00+09:00'), datetime(2026, 11, 10, 0, 0))


class TestOrderCheck(unittest.TestCase):
    def test_every_client_snapshot_is_accepted_by_the_server_rules(self):
        for row in rows_for('retail'):
            check_order(order_snapshot(row))
        for item in catalog_for('retail'):
            check_item(item_snapshot(item))

    def test_an_extra_or_missing_field_is_refused(self):
        with self.assertRaises(RuleError):
            check_order(order(0, orderer={'name': 'MOCK PRIVATE CUSTOMER'}))
        snapshot = order(0)
        del snapshot['charge']
        with self.assertRaises(RuleError):
            check_order(snapshot)
        snapshot = order(0)
        snapshot['lines'][0]['memo'] = 'MOCK PRIVATE MEMO'
        with self.assertRaises(RuleError):
            check_order(snapshot)

    def test_a_lines_total_that_the_lines_do_not_add_up_to_is_refused(self):
        with self.assertRaises(RuleError) as caught:
            check_order(order(0, lines_total_minor='3400'))
        self.assertEqual(caught.exception.code, 'provider_lines_total_mismatch')

    def test_malformed_values_are_refused(self):
        def changed(mutate):
            snapshot = order(0)
            mutate(snapshot)
            return snapshot
        cases = {
            'integer amount': lambda o: o['charge'].update(total_minor=3500),
            'negative amount': lambda o: o['charge'].update(total_minor='-1'),
            'leading zero': lambda o: o['lines'][0].update(unit_price_minor='01000'),
            'zero quantity': lambda o: o['lines'][0].update(quantity='0'),
            'unknown state': lambda o: o.update(state='UNDEFINED'),
            'unknown price type': lambda o: o['lines'][0].update(price_type='UNDEFINED'),
            'padded code': lambda o: o['lines'][0].update(item_code=' SKU-WATER-500'),
            'empty code': lambda o: o['lines'][0].update(item_code=''),
            'wrong ordinal': lambda o: o['lines'][0].update(ordinal=2),
            'repeated payment': lambda o: o['payments'].append(dict(o['payments'][0])),
            'bad hash': lambda o: o.update(raw_hash='not-a-hash'),
            'boolean tax flag as text': lambda o: o['lines'][0].update(tax_free='false'),
        }
        for name, mutate in cases.items():
            with self.subTest(case=name), self.assertRaises(RuleError):
                check_order(changed(mutate))

    def test_item_check_refuses_unknown_state_and_extra_fields(self):
        item = item_snapshot(catalog_for('retail')[0])
        with self.assertRaises(RuleError):
            check_item(dict(item, state='UNDEFINED'))
        with self.assertRaises(RuleError):
            check_item(dict(item, image_url='http://127.0.0.1/x.png'))

    def test_clean_code_is_strict(self):
        self.assertEqual(clean_code('SKU-WATER-500'), 'SKU-WATER-500')
        for value in ('', ' A', 'A ', None, 5, 'X' * 65):
            with self.subTest(value=value), self.assertRaises(RuleError):
                clean_code(value)


class TestReadiness(unittest.TestCase):
    def test_the_four_mock_orders(self):
        self.assertEqual(readiness(order(0), ALL_CODES), 'ready')
        self.assertEqual(readiness(order(1), ALL_CODES), 'ready')      # order discount 700 on 7000
        self.assertEqual(readiness(order(2), ALL_CODES), 'cancelled')
        self.assertEqual(readiness(order(3), ALL_CODES), 'code_missing')

    def test_a_code_without_a_mapping_waits(self):
        self.assertEqual(readiness(order(0), {'SKU-WATER-500'}), 'mapping_required')
        self.assertEqual(readiness(order(0), set()), 'mapping_required')

    def test_open_orders_wait(self):
        for state in ('REQUESTED', 'OPENED'):
            self.assertEqual(readiness(order(0, state=state), ALL_CODES), 'open')

    def test_order_without_lines(self):
        snapshot = order(0, lines=[], lines_total_minor='0')
        self.assertEqual(readiness(snapshot, ALL_CODES), 'no_lines')

    def test_only_fixed_prices_are_supported(self):
        snapshot = order(0)
        snapshot['lines'][1]['price_type'] = 'UNIT'
        self.assertEqual(readiness(snapshot, ALL_CODES), 'unsupported_price')

    def test_amounts_that_do_not_add_up_need_review(self):
        def changed(**charge):
            snapshot = order(0)
            snapshot['charge'].update(charge)
            return snapshot
        for name, snapshot in {
            'list differs from lines': changed(list_minor='3600', total_minor='3600'),
            'total differs from list minus discount': changed(total_minor='3400'),
            'tip': changed(tip_minor='100', total_minor='3600'),
            'service charge': changed(service_minor='100', total_minor='3600'),
            'discount above list': changed(discount_minor='4000', total_minor='0'),
        }.items():
            with self.subTest(case=name):
                self.assertEqual(readiness(snapshot, ALL_CODES), 'amount_review')
        snapshot = order(0)
        snapshot['lines'][0]['line_discount_minor'] = '100'   # a line discount the order discount does not cover
        self.assertEqual(readiness(snapshot, ALL_CODES), 'amount_review')

    def test_option_amounts_count_toward_the_list_price(self):
        snapshot = order(0)
        snapshot['lines'][0]['options_minor'] = '300'
        snapshot['lines_total_minor'] = str(lines_total(snapshot))
        self.assertEqual(readiness(snapshot, ALL_CODES), 'amount_review')   # the charge still says 3500
        snapshot['charge'].update(list_minor='4100', total_minor='4100')
        snapshot['payments'][0]['amount_minor'] = '4100'
        self.assertEqual(readiness(snapshot, ALL_CODES), 'ready')

    def test_approved_payments_must_cover_the_total_exactly(self):
        snapshot = order(0)
        snapshot['payments'][0]['amount_minor'] = '3000'
        self.assertEqual(readiness(snapshot, ALL_CODES), 'payment_review')
        snapshot = order(0)
        snapshot['payments'][0]['status'] = 'CANCELLED'
        self.assertEqual(readiness(snapshot, ALL_CODES), 'payment_review')
        snapshot = order(0)
        snapshot['payments'] = [{'payment_id': 'A', 'status': 'APPROVED', 'amount_minor': '2000'},
                                {'payment_id': 'B', 'status': 'APPROVED', 'amount_minor': '1500'}]
        self.assertEqual(readiness(snapshot, ALL_CODES), 'ready')

    def test_blocking_lines_name_each_code_or_codeless_title_once(self):
        self.assertEqual(blocking_lines(order(0), {'SKU-WATER-500'}), [('SKU-RAMEN-01', '컵라면')])
        self.assertEqual(blocking_lines(order(0), ALL_CODES), [])
        self.assertEqual(blocking_lines(order(3), ALL_CODES), [(None, '코드 없는 상품')])
        snapshot = order(0)
        snapshot['lines'].append(dict(snapshot['lines'][1], ordinal=3))
        self.assertEqual(blocking_lines(snapshot, set()), [('SKU-WATER-500', '생수 500ml'), ('SKU-RAMEN-01', '컵라면')])

    def test_every_answer_is_a_declared_reason(self):
        for index in range(4):
            self.assertIn(readiness(order(index), set()), READINESS)


PRODUCTS = {'SKU-WATER-500': 'water', 'SKU-RAMEN-01': 'ramen', 'SKU-UMBRELLA': 'umbrella'}


class TestSalePlan(unittest.TestCase):
    def test_one_unit_of_a_line_costs_its_unit_price_plus_its_options(self):
        self.assertEqual(unit_minor({'unit_price_minor': '1000', 'options_minor': '250', 'quantity': '3'}), 1250)
        self.assertEqual([unit_minor(line) for line in order(0)['lines']], [1000, 1500])

    def test_lines_carry_the_mapped_product_and_the_provider_amounts(self):
        plan = sale_plan(order(0), PRODUCTS)
        self.assertEqual([(line['product'], line['quantity'], line['unit_minor']) for line in plan['lines']],
                         [('water', 2, 1000), ('ramen', 1, 1500)])
        self.assertEqual((plan['discount_minor'], plan['total_minor']), (0, 3500))
        self.assertEqual((plan['tax_minor'], plan['supply_minor']), (319, 3181))

    def test_the_order_discount_is_one_amount_and_the_plan_adds_up(self):
        plan = sale_plan(order(1), PRODUCTS)
        self.assertEqual((plan['lines'][0]['unit_minor'], plan['discount_minor'], plan['total_minor']), (7000, 700, 6300))
        self.assertEqual(sum(line['unit_minor'] * line['quantity'] for line in plan['lines']) - plan['discount_minor'], plan['total_minor'])

    def test_option_amounts_are_part_of_the_unit_amount(self):
        snapshot = order(0)
        snapshot['lines'][0]['options_minor'] = '300'
        snapshot['lines_total_minor'] = '4100'
        snapshot['charge'].update(list_minor='4100', total_minor='4100')
        snapshot['payments'][0]['amount_minor'] = '4100'
        self.assertEqual(sale_plan(snapshot, PRODUCTS)['lines'][0]['unit_minor'], 1300)

    def test_an_immediate_connection_delivers_at_once_and_a_deferred_one_leaves_the_delivery_waiting(self):
        self.assertEqual(FULFILMENT, ('immediate', 'deferred'))
        self.assertTrue(sale_plan(order(0), PRODUCTS)['deliver_now'])  # a POS sale is handed over at the counter
        self.assertTrue(sale_plan(order(0), PRODUCTS, 'immediate')['deliver_now'])
        deferred = sale_plan(order(0), PRODUCTS, 'deferred')
        self.assertFalse(deferred['deliver_now'])
        self.assertEqual({key: value for key, value in deferred.items() if key != 'deliver_now'},
                         {key: value for key, value in sale_plan(order(0), PRODUCTS).items() if key != 'deliver_now'})

    def test_a_policy_the_rules_do_not_know_has_no_plan(self):
        for policy in ('later', '', None, True):
            with self.subTest(policy=policy), self.assertRaises(RuleError) as caught:
                sale_plan(order(0), PRODUCTS, policy)
            self.assertEqual(caught.exception.code, 'invalid_fulfilment')

    def test_an_order_that_is_not_ready_has_no_plan(self):
        for name, snapshot, products in (
                ('cancelled', order(2), PRODUCTS), ('code missing', order(3), PRODUCTS),
                ('mapping removed', order(0), {'SKU-WATER-500': 'water'}), ('no mappings', order(0), {}),
                ('amount review', order(0, charge=dict(order(0)['charge'], total_minor='3400')), PRODUCTS)):
            with self.subTest(case=name), self.assertRaises(RuleError) as caught:
                sale_plan(snapshot, products)
            self.assertEqual(caught.exception.code, 'order_not_ready')

    def test_review_reason_after_projection(self):
        projected = order(0)
        self.assertIsNone(review_reason(projected['raw_hash'], projected))
        self.assertEqual(review_reason(projected['raw_hash'], order(0, state='CANCELLED')), 'cancelled_after_projection')
        self.assertEqual(review_reason(projected['raw_hash'], order(0, raw_hash='0' * 64)), 'changed_after_projection')
        self.assertEqual(review_reason('0' * 64, order(0, state='CANCELLED')), 'cancelled_after_projection')


def entry(order_id, state='COMPLETED', total='3500', readiness_='ready', **receipt):
    """One order as the reconciliation sees it. Keyword arguments describe its receipt and sales order, if any."""
    info = None
    if receipt:
        info = {'status': 'projected', 'sale_state': 'sale', 'sale_total_minor': total, 'delivery_done': True, 'fulfilment': 'immediate'}
        info.update(receipt)
    return {'order_id': order_id, 'state': state, 'total_minor': total, 'readiness': readiness_, 'receipt': info}


def projected(order_id, total='3500', **changes):
    return entry(order_id, total=total, status=changes.pop('status', 'projected'), **changes)


class TestReconcile(unittest.TestCase):
    def test_projected_orders_that_agree_match(self):
        result = reconcile([projected('A', '3500'), projected('B', '6300'), entry('C', state='CANCELLED', total='3000')])
        self.assertTrue(result['is_match'])
        self.assertEqual(result['provider'], {'completed_count': 2, 'completed_minor': '9800', 'cancelled_count': 1,
                                              'cancelled_minor': '3000', 'open_count': 0})
        self.assertEqual(result['odoo'], {'sale_order_count': 2, 'sale_minor': '9800'})
        self.assertEqual((result['unprojected_minor'], result['differences'], result['difference_codes'], result['difference_count']),
                         ('0', [], [], 0))

    def test_a_day_without_orders_matches_with_zero_amounts(self):
        result = reconcile([])
        self.assertTrue(result['is_match'])
        self.assertEqual((result['provider']['completed_minor'], result['odoo']['sale_minor']), ('0', '0'))

    def test_a_completed_order_without_a_sales_order_is_a_difference_and_its_amount_is_reported(self):
        result = reconcile([projected('A'), entry('B', total='2000', readiness_='code_missing'), entry('C', total='6300', readiness_='mapping_required')])
        self.assertFalse(result['is_match'])
        self.assertEqual(result['differences'], [{'order_id': 'B', 'code': 'not_projected', 'readiness': 'code_missing'},
                                                 {'order_id': 'C', 'code': 'not_projected', 'readiness': 'mapping_required'}])
        self.assertEqual((result['unprojected_minor'], result['provider']['completed_minor'], result['odoo']['sale_minor']), ('8300', '11800', '3500'))
        self.assertEqual(result['difference_codes'], ['not_projected'])

    def test_open_orders_are_counted_but_are_not_differences(self):
        result = reconcile([entry('A', state='OPENED', readiness_='open'), entry('B', state='REQUESTED', readiness_='open')])
        self.assertTrue(result['is_match'])
        self.assertEqual(result['provider']['open_count'], 2)

    def test_a_sales_order_that_was_changed_or_cancelled_in_odoo_is_a_difference(self):
        cases = {
            'amount_mismatch': projected('A', sale_total_minor='3400'),
            'sale_order_not_confirmed': projected('A', sale_state='cancel'),
            'delivery_not_done': projected('A', delivery_done=False),
            'review_pending': projected('A', status='review'),
        }
        for code, row in cases.items():
            with self.subTest(code=code):
                result = reconcile([row])
                self.assertFalse(result['is_match'])
                self.assertEqual(result['difference_codes'], [code])
        self.assertEqual(reconcile([projected('A', sale_total_minor=None)])['difference_codes'], ['amount_mismatch'])
        # A cancelled sales order is not counted as Odoo sales.
        self.assertEqual(reconcile([projected('A', sale_state='cancel')])['odoo'], {'sale_order_count': 0, 'sale_minor': '0'})

    def test_a_delivery_that_waits_is_a_difference_for_an_immediate_connection_only(self):
        waiting = projected('A', delivery_done=False, fulfilment='deferred')
        self.assertTrue(reconcile([waiting])['is_match'])
        self.assertEqual(reconcile([waiting])['odoo'], {'sale_order_count': 1, 'sale_minor': '3500'})
        self.assertEqual(reconcile([projected('A', delivery_done=False, fulfilment='immediate')])['difference_codes'], ['delivery_not_done'])
        self.assertTrue(reconcile([projected('A', delivery_done=True, fulfilment='deferred')])['is_match'])  # shipped since

    def test_a_deferred_connection_is_still_compared_on_everything_else(self):
        cases = {
            'amount_mismatch': projected('A', sale_total_minor='3400', delivery_done=False, fulfilment='deferred'),
            'sale_order_not_confirmed': projected('A', sale_state='cancel', delivery_done=False, fulfilment='deferred'),
            'review_pending': projected('A', status='review', delivery_done=False, fulfilment='deferred'),
        }
        for code, row in cases.items():
            with self.subTest(code=code):
                self.assertIn(code, reconcile([row])['difference_codes'])
        cancelled = entry('A', state='CANCELLED', status='reviewed', sale_state='sale', sale_total_minor='3500', delivery_done=False,
                          fulfilment='deferred')
        self.assertEqual(reconcile([cancelled])['difference_codes'], ['cancelled_after_projection'])

    def test_a_receipt_that_does_not_say_how_it_was_fulfilled_is_refused(self):
        row = projected('A')
        del row['receipt']['fulfilment']
        with self.assertRaises(KeyError):
            reconcile([row])

    def test_a_provider_cancellation_of_a_projected_order_stays_a_difference_until_odoo_is_cancelled_too(self):
        still_sold = entry('A', state='CANCELLED', status='reviewed', sale_state='sale', sale_total_minor='3500', delivery_done=True)
        result = reconcile([still_sold])
        self.assertEqual(result['difference_codes'], ['cancelled_after_projection'])
        self.assertEqual((result['provider']['completed_minor'], result['odoo']['sale_minor']), ('0', '3500'))
        both_cancelled = entry('A', state='CANCELLED', status='reviewed', sale_state='cancel', sale_total_minor='3500', delivery_done=True)
        self.assertTrue(reconcile([both_cancelled])['is_match'])
        waiting = entry('A', state='CANCELLED', status='review', sale_state='sale', sale_total_minor='3500', delivery_done=True)
        self.assertEqual(reconcile([waiting])['difference_codes'], ['cancelled_after_projection', 'review_pending'])

    def test_an_incomplete_source_is_never_a_match(self):
        result = reconcile([projected('A')], source_complete=False)
        self.assertFalse(result['is_match'])
        self.assertEqual(result['differences'], [{'order_id': None, 'code': 'source_incomplete'}])

    def test_the_result_does_not_depend_on_the_order_of_the_entries(self):
        rows = [projected('B', '6300'), entry('C', total='2000', readiness_='code_missing'), projected('A', sale_total_minor='1')]
        self.assertEqual(reconcile(rows), reconcile(list(reversed(rows))))

    def test_equal_totals_do_not_hide_differences_that_cancel_out(self):
        # A is 100 too low and B is 100 too high: the sums agree, the documents do not.
        result = reconcile([projected('A', '3500', sale_total_minor='3400'), projected('B', '6300', sale_total_minor='6400')])
        self.assertEqual((result['provider']['completed_minor'], result['odoo']['sale_minor']), ('9800', '9800'))
        self.assertFalse(result['is_match'])
        self.assertEqual(result['difference_count'], 2)


class TestDayCoverage(unittest.TestCase):
    START = datetime(2026, 11, 8, 15)          # 2026-11-09 00:00 in Seoul, as UTC
    END = START + timedelta(hours=24)

    def at(self, hour):
        return self.START + timedelta(hours=hour)

    def covers(self, *windows):
        return covered([(self.at(a), self.at(b)) for a, b in windows], self.START, self.END)

    def test_one_window_that_contains_the_day_covers_it(self):
        self.assertTrue(self.covers((0, 24)))
        self.assertTrue(self.covers((-3, 30)))

    def test_windows_that_touch_or_overlap_cover_the_day_in_any_order(self):
        self.assertTrue(self.covers((12, 24), (0, 12)))
        self.assertTrue(self.covers((10, 26), (-1, 11), (5, 6)))

    def test_a_gap_a_late_start_or_an_early_end_does_not_cover(self):
        for windows in ([], [(0, 11), (12, 24)], [(1, 24)], [(0, 23)], [(-5, 0)], [(24, 30)], [(0, 6), (18, 24)]):
            with self.subTest(windows=windows):
                self.assertFalse(self.covers(*windows))

    def test_the_business_day_is_a_plain_calendar_date_text(self):
        self.assertEqual(parse_day('2026-11-09'), date(2026, 11, 9))
        for bad in ('2026-13-01', '2026-02-30', '2026-2-3', '20261109', '2026-11-09 ', ' 2026-11-09', '', 5, None, date(2026, 11, 9)):
            with self.subTest(bad=bad), self.assertRaises(RuleError) as caught:
                parse_day(bad)
            self.assertEqual(caught.exception.code, 'invalid_business_date')


class TestIntradayCollection(unittest.TestCase):
    """The collection of the running business day: one attempt per slot, and a window that starts where the complete
    collections of the day end, so a slot that failed is read again by the next one."""

    DAY = datetime(2026, 11, 9, 15)            # 2026-11-10 00:00 in Seoul, as UTC
    ON = datetime(2026, 11, 10, 0, 3)          # the manager started the collection at 09:03 in Seoul

    def at(self, hour, minute=0):
        return self.DAY + timedelta(hours=hour, minutes=minute)

    def test_the_interval_is_between_five_minutes_and_one_day(self):
        for minutes in (5, 10, 60, 1440):
            self.assertEqual(check_collect_minutes(minutes), minutes)
        for bad in (0, 4, 1441, -10, 10.0, '10', True, None):
            with self.subTest(bad=bad), self.assertRaises(RuleError) as caught:
                check_collect_minutes(bad)
            self.assertEqual(caught.exception.code, 'invalid_collect_interval')

    def test_a_slot_is_due_once_and_slots_are_aligned_to_the_clock(self):
        self.assertEqual(collection_due(datetime(2026, 11, 10, 0, 7), 10, self.ON, None), '2026-11-10T00:00Z')
        self.assertEqual(collection_due(datetime(2026, 11, 10, 0, 19, 59), 10, self.ON, None), '2026-11-10T00:10Z')
        self.assertIsNone(collection_due(datetime(2026, 11, 10, 0, 19, 59), 10, self.ON, '2026-11-10T00:10Z'))
        self.assertEqual(collection_due(datetime(2026, 11, 10, 0, 20), 10, self.ON, '2026-11-10T00:10Z'), '2026-11-10T00:20Z')
        self.assertEqual(collection_due(datetime(2026, 11, 10, 7, 59), 60, self.ON, '2026-11-10T00:00Z'), '2026-11-10T07:00Z')

    def test_nothing_is_due_while_the_collection_is_off(self):
        moment = datetime(2026, 11, 10, 0, 7)
        self.assertIsNone(collection_due(moment, 0, self.ON, None))
        self.assertIsNone(collection_due(moment, 10, None, None))
        self.assertIsNone(collection_due(moment, None, self.ON, None))

    def test_the_first_window_of_a_day_starts_at_the_start_of_the_business_day(self):
        self.assertEqual(collection_window(self.at(9, 7), self.DAY, []), (self.DAY, self.at(9, 7)))

    def test_the_next_window_starts_where_the_complete_collections_end(self):
        windows = [(self.DAY, self.at(9, 7)), (self.at(9, 7), self.at(9, 12))]
        self.assertEqual(collection_window(self.at(9, 21), self.DAY, windows), (self.at(9, 12), self.at(9, 21)))

    def test_a_slot_that_left_no_complete_collection_is_read_again_by_the_next_one(self):
        # 09:10 failed: nothing was recorded for it, so 09:20 reads from 09:07 again.
        self.assertEqual(collection_window(self.at(9, 21), self.DAY, [(self.DAY, self.at(9, 7))]), (self.at(9, 7), self.at(9, 21)))

    def test_a_collection_after_a_gap_does_not_hide_the_gap(self):
        windows = [(self.DAY, self.at(9, 7)), (self.at(9, 30), self.at(9, 40))]
        self.assertEqual(collection_window(self.at(9, 51), self.DAY, windows), (self.at(9, 7), self.at(9, 51)))

    def test_a_window_of_the_day_before_that_runs_past_midnight_counts_and_an_earlier_one_does_not(self):
        yesterday = [(self.at(-24), self.at(-1)), (self.at(-1), self.at(0, 5))]
        self.assertEqual(collection_window(self.at(0, 15), self.DAY, yesterday), (self.at(0, 5), self.at(0, 15)))
        self.assertEqual(collection_window(self.at(0, 15), self.DAY, yesterday[:1]), (self.DAY, self.at(0, 15)))

    def test_there_is_no_window_when_the_collections_already_reach_the_present(self):
        self.assertIsNone(collection_window(self.at(9, 7), self.DAY, [(self.DAY, self.at(9, 7))]))
        self.assertIsNone(collection_window(self.at(9, 7), self.DAY, [(self.DAY, self.at(9, 30))]))

    def test_reached_is_how_far_windows_go_without_a_gap(self):
        self.assertEqual(reached([], self.DAY), self.DAY)
        self.assertEqual(reached([(self.at(2), self.at(3)), (self.DAY, self.at(2))], self.DAY), self.at(3))
        self.assertEqual(reached([(self.at(1), self.at(3))], self.DAY), self.DAY)
        self.assertTrue(covered([(self.DAY, self.at(24))], self.DAY, self.at(24)))


class TestCloseNote(unittest.TestCase):
    POLICY = {'evidence_ref': 'pos-sales-policy@1', 'summary_max_chars': 600}

    def facts(self, rows=None):
        result = reconcile([projected('A', '3500'), entry('B', total='2000', readiness_='code_missing')] if rows is None else rows)
        return dict(result, evidence_ref='job-1')

    def note(self, facts, **changes):
        value = dict(close_note(self.POLICY, facts), summary='하루 매출 대조 결과를 요약했습니다.')
        value.update(changes)
        return value

    def test_the_note_is_computed_from_the_reconciliation_alone(self):
        self.assertEqual(close_note(self.POLICY, self.facts()), {
            'verdict': 'needs_review', 'difference_codes': ['not_projected'], 'completed_minor': '5500', 'sale_minor': '3500',
            'unprojected_minor': '2000', 'evidence_refs': ['pos-sales-policy@1', 'job-1']})
        matched = close_note(self.POLICY, self.facts([projected('A', '3500')]))
        self.assertEqual((matched['verdict'], matched['difference_codes'], matched['unprojected_minor']), ('matched', [], '0'))

    def test_a_note_that_repeats_the_facts_is_accepted_and_its_summary_is_trimmed(self):
        facts = self.facts()
        accepted = check_close_note(self.note(facts, summary='  요약입니다.  '), self.POLICY, facts)
        self.assertEqual(accepted['summary'], '요약입니다.')
        self.assertEqual(set(accepted), NOTE_FIELDS)

    def test_a_note_that_disagrees_with_the_facts_is_refused(self):
        facts = self.facts()
        wrong = {'verdict': {'verdict': 'matched'}, 'completed': {'completed_minor': '5501'}, 'sale': {'sale_minor': '5500'},
                 'unprojected': {'unprojected_minor': '0'}, 'codes': {'difference_codes': []},
                 'made up code': {'difference_codes': ['not_projected', 'made_up']},
                 'refs order': {'evidence_refs': ['job-1', 'pos-sales-policy@1']}, 'one ref': {'evidence_refs': ['job-1']},
                 'number': {'sale_minor': 3500}}
        for label, changes in wrong.items():
            with self.subTest(label), self.assertRaises(RuleError) as caught:
                check_close_note(self.note(facts, **changes), self.POLICY, facts)
            self.assertEqual(caught.exception.code, 'draft_disagrees_with_facts')

    def test_a_note_of_the_wrong_shape_is_refused(self):
        facts = self.facts()
        missing = self.note(facts)
        del missing['summary']
        for label, payload in (('extra', self.note(facts, extra='x')), ('missing', missing), ('not a dict', [self.note(facts)]),
                               ('empty summary', self.note(facts, summary='  ')), ('long summary', self.note(facts, summary='x' * 601)),
                               ('summary not text', self.note(facts, summary=5))):
            with self.subTest(label), self.assertRaises(RuleError) as caught:
                check_close_note(payload, self.POLICY, facts)
            self.assertEqual(caught.exception.code, 'draft_payload_invalid')


class TestSample(unittest.TestCase):
    ROWS = [{'order_id': 'ORDER-%03d' % index, 'code': 'not_projected', 'readiness': 'mapping_required'} for index in range(40)]

    def test_a_short_list_is_kept_whole_and_in_order(self):
        self.assertEqual(sample(self.ROWS[:5], 20, 2000), self.ROWS[:5])
        self.assertEqual(sample([], 20, 2000), [])

    def test_a_long_list_is_cut_at_the_item_limit(self):
        self.assertEqual(sample(self.ROWS, 20, 100000), self.ROWS[:20])

    def test_a_list_of_large_rows_is_cut_at_the_size_limit(self):
        import json
        long_rows = [{'order_id': 'X' * 120 + str(index), 'code': 'not_projected', 'readiness': 'mapping_required'} for index in range(20)]
        taken = sample(long_rows, 20, 2000)
        self.assertEqual(taken, long_rows[:len(taken)])
        self.assertTrue(0 < len(taken) < 20)
        self.assertLessEqual(sum(len(json.dumps(row, ensure_ascii=False).encode()) for row in taken), 2000)


if __name__ == '__main__':
    unittest.main()
