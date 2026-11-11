"""The day a trial run is asked for: a calendar day written the one way a customer database reads it."""

import unittest

from saas.domain.trial_run import InvalidTrialRunError, valid_business_date


class BusinessDateTest(unittest.TestCase):
    def test_a_calendar_day_written_as_year_month_day_is_returned_as_it_was_written(self):
        for text in ('2026-11-10', '2024-02-29', '2026-12-31', '0001-01-01'):
            with self.subTest(text=text):
                self.assertEqual(valid_business_date(text), text)

    def test_anything_else_is_refused_and_no_other_spelling_of_a_day_is_guessed_at(self):
        for text in ('2026-02-30', '2025-02-29', '2026-13-01', '2026-00-10', '2026-11-1', '2026-1-10', '26-11-10', '20261110', '2026/11/10',
                     '2026-11-10T00:00', ' 2026-11-10', '2026-11-10 ', '2026-11-10\n', '２０２６-11-10', '', 'today', None, 20261110, b'2026-11-10'):
            with self.subTest(text=text), self.assertRaises(InvalidTrialRunError):
                valid_business_date(text)


if __name__ == '__main__':
    unittest.main()
