"""When a scheduled workflow is due: business days in the time zone of the store, intervals, catching up. No Odoo is needed."""

from datetime import datetime
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'custom_addons/agentic_smb'))

import schedule_rules as rules  # noqa: E402

SEOUL, NEW_YORK = 'Asia/Seoul', 'America/New_York'
CLOSE, INTERVAL = 'business_day_close', 'interval'


def utc(text):
    return datetime.strptime(text, '%Y-%m-%d %H:%M')


ACTIVATED = utc('2026-11-09 03:00')  # noon of 9 November in Seoul


class BusinessDayTest(unittest.TestCase):
    def due(self, now, done=(), activated=ACTIVATED, zone=SEOUL, delay=30):
        return rules.due_targets(CLOSE, delay, utc(now), zone, activated, set(done))

    def test_a_day_is_due_when_it_ended_in_the_time_zone_of_the_store_and_the_delay_passed(self):
        self.assertEqual(rules.business_day_due_at('2026-11-09', SEOUL, 30), utc('2026-11-09 15:30'))  # 00:30 on the 10th in Seoul
        self.assertEqual(self.due('2026-11-09 15:29'), [])
        self.assertEqual(self.due('2026-11-09 15:30'), ['2026-11-09'])

    def test_without_a_delay_the_day_is_due_at_its_last_midnight(self):
        self.assertEqual(self.due('2026-11-09 14:59', delay=0), [])
        self.assertEqual(self.due('2026-11-09 15:00', delay=0), ['2026-11-09'])

    def test_days_that_ended_before_the_schedule_was_switched_on_are_never_due(self):
        self.assertEqual(self.due('2026-11-09 10:00'), [])  # the 8th ended before noon of the 9th
        self.assertEqual(self.due('2026-11-11 00:00'), ['2026-11-09', '2026-11-10'])
        just_after_midnight = utc('2026-11-09 15:10')  # 00:10 on the 10th in Seoul: the 10th is the first day
        self.assertEqual(self.due('2026-11-10 16:00', activated=just_after_midnight), ['2026-11-10'])

    def test_days_already_run_are_left_out_and_the_oldest_comes_first(self):
        self.assertEqual(self.due('2026-11-12 00:00', done=['2026-11-10']), ['2026-11-09', '2026-11-11'])
        self.assertEqual(self.due('2026-11-12 00:00', done=['2026-11-09', '2026-11-10', '2026-11-11']), [])

    def test_after_a_long_stop_only_the_last_days_are_caught_up(self):
        days = self.due('2026-11-30 00:00')
        self.assertEqual(len(days), rules.MAX_CATCH_UP_DAYS)
        self.assertEqual((days[0], days[-1]), ('2026-11-23', '2026-11-29'))

    def test_another_time_zone_moves_the_end_of_the_day(self):
        activated = utc('2026-10-30 12:00')
        self.assertEqual(rules.business_day_due_at('2026-10-31', NEW_YORK, 30), utc('2026-11-01 04:30'))  # still daylight time
        self.assertEqual(rules.business_day_due_at('2026-11-01', NEW_YORK, 30), utc('2026-11-02 05:30'))  # the 25 hour day
        self.assertEqual(self.due('2026-11-02 05:29', activated=activated, zone=NEW_YORK), ['2026-10-30', '2026-10-31'])
        self.assertEqual(self.due('2026-11-02 05:30', activated=activated, zone=NEW_YORK), ['2026-10-30', '2026-10-31', '2026-11-01'])

    def test_a_time_zone_nobody_knows_is_refused(self):
        for bad in ('Mars/Olympus', '', None):
            with self.subTest(zone=bad), self.assertRaises(rules.ScheduleError) as caught:
                self.due('2026-11-10 00:00', zone=bad)
            self.assertEqual(caught.exception.code, 'schedule_timezone_invalid')

    def test_the_next_due_time_is_now_when_a_day_waits_and_otherwise_the_end_of_the_running_day(self):
        nothing_due = utc('2026-11-09 10:00')
        self.assertEqual(rules.next_due_at(CLOSE, 30, nothing_due, SEOUL, ACTIVATED, set()), utc('2026-11-09 15:30'))
        waiting = utc('2026-11-09 16:00')
        self.assertEqual(rules.next_due_at(CLOSE, 30, waiting, SEOUL, ACTIVATED, set()), waiting)
        self.assertEqual(rules.next_due_at(CLOSE, 30, waiting, SEOUL, ACTIVATED, {'2026-11-09'}), utc('2026-11-10 15:30'))


class IntervalTest(unittest.TestCase):
    def test_a_slot_is_named_by_its_start_and_is_due_once(self):
        now = utc('2026-11-10 08:17')
        self.assertEqual(rules.due_targets(INTERVAL, 10, now, SEOUL, ACTIVATED, set()), ['2026-11-10T08:10Z'])
        self.assertEqual(rules.due_targets(INTERVAL, 10, now, SEOUL, ACTIVATED, {'2026-11-10T08:10Z'}), [])
        self.assertEqual(rules.due_targets(INTERVAL, 10, utc('2026-11-10 08:20'), SEOUL, ACTIVATED, {'2026-11-10T08:10Z'}), ['2026-11-10T08:20Z'])

    def test_slots_missed_while_nothing_ran_are_not_caught_up(self):
        self.assertEqual(rules.due_targets(INTERVAL, 60, utc('2026-11-10 08:17'), SEOUL, ACTIVATED, {'2026-11-10T03:00Z'}), ['2026-11-10T08:00Z'])

    def test_the_next_due_time_is_now_or_the_start_of_the_next_slot(self):
        now = utc('2026-11-10 08:17')
        self.assertEqual(rules.next_due_at(INTERVAL, 10, now, SEOUL, ACTIVATED, set()), now)
        self.assertEqual(rules.next_due_at(INTERVAL, 10, now, SEOUL, ACTIVATED, {'2026-11-10T08:10Z'}), utc('2026-11-10 08:20'))

    def test_a_day_long_interval_starts_at_midnight_utc(self):
        self.assertEqual(rules.due_targets(INTERVAL, 1440, utc('2026-11-10 23:59'), SEOUL, ACTIVATED, set()), ['2026-11-10T00:00Z'])


class RuleTest(unittest.TestCase):
    def test_a_schedule_that_was_never_switched_on_has_nothing_due(self):
        self.assertEqual(rules.due_targets(CLOSE, 30, utc('2026-11-12 00:00'), SEOUL, None, set()), [])
        self.assertIsNone(rules.next_due_at(CLOSE, 30, utc('2026-11-12 00:00'), SEOUL, None, set()))

    def test_only_the_two_kinds_and_their_ranges_are_rules(self):
        self.assertEqual([rules.check_rule(CLOSE, 0), rules.check_rule(CLOSE, 720), rules.check_rule(INTERVAL, 5), rules.check_rule(INTERVAL, 1440)],
                         [None] * 4)
        for kind, minutes in ((CLOSE, -1), (CLOSE, 721), (INTERVAL, 4), (INTERVAL, 1441), ('cron', 5), (CLOSE, '30'), (CLOSE, True), (None, 5)):
            with self.subTest(kind=kind, minutes=minutes), self.assertRaises(rules.ScheduleError) as caught:
                rules.check_rule(kind, minutes)
            self.assertEqual(caught.exception.code, 'schedule_rule_invalid')

    def test_a_target_has_the_form_of_its_kind(self):
        self.assertEqual([rules.check_target(CLOSE, '2026-11-09'), rules.check_target(INTERVAL, '2026-11-10T08:10Z')], [None, None])
        for kind, target in ((CLOSE, '2026-11-31'), (CLOSE, '2026-1-9'), (CLOSE, '2026-11-10T08:10Z'), (INTERVAL, '2026-11-09'),
                             (INTERVAL, '2026-11-10T08:70Z'), (CLOSE, None), (CLOSE, 20261109)):
            with self.subTest(kind=kind, target=target), self.assertRaises(rules.ScheduleError) as caught:
                rules.check_target(kind, target)
            self.assertEqual(caught.exception.code, 'schedule_target_invalid')

    def test_the_subject_of_a_run_is_the_fixed_part_plus_the_business_day(self):
        fixed = {'connection_ref': 'conn-1'}
        self.assertEqual(rules.subject_for(CLOSE, fixed, '2026-11-09'), {'connection_ref': 'conn-1', 'business_date': '2026-11-09'})
        self.assertEqual(rules.subject_for(INTERVAL, fixed, '2026-11-10T08:10Z'), fixed)
        self.assertEqual(fixed, {'connection_ref': 'conn-1'})
        self.assertEqual((rules.fixed_fields(CLOSE, ('connection_ref', 'business_date')), rules.fixed_fields(INTERVAL, ('connection_ref',))),
                         (('connection_ref',), ('connection_ref',)))

    def test_a_business_day_schedule_needs_a_workflow_that_takes_a_business_day(self):
        with self.assertRaises(rules.ScheduleError) as caught:
            rules.fixed_fields(CLOSE, ('connection_ref',))
        self.assertEqual(caught.exception.code, 'schedule_subject_invalid')

    def test_the_rule_is_written_as_a_sentence(self):
        self.assertEqual([rules.describe_rule(CLOSE, 30), rules.describe_rule(CLOSE, 0), rules.describe_rule(CLOSE, 90), rules.describe_rule(CLOSE, 120)],
                         ['영업일이 끝나고 30분 뒤', '영업일이 끝난 직후', '영업일이 끝나고 1시간 30분 뒤', '영업일이 끝나고 2시간 뒤'])
        self.assertEqual([rules.describe_rule(INTERVAL, 10), rules.describe_rule(INTERVAL, 60), rules.describe_rule(INTERVAL, 1440)],
                         ['10분마다', '1시간마다', '24시간마다'])

    def test_a_failed_run_is_tried_again_up_to_a_limit(self):
        self.assertEqual([rules.may_retry(attempts) for attempts in (0, 1, 2, 3, 4)], [True, True, True, False, False])
        self.assertEqual(rules.MAX_ATTEMPTS, 3)


if __name__ == '__main__':
    unittest.main()
