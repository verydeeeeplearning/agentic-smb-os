"""What the owner reads when the server refuses a decision. No Odoo is needed."""

from pathlib import Path
import re
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
ADDON = ROOT / 'custom_addons/agentic_smb'
sys.path.insert(0, str(ADDON))

import pack_effect_messages as messages  # noqa: E402

# The files whose refusals can reach the screens: the effect request, the delegation, the budget and the shared checks.
SOURCES = ('models/pack_effect.py', 'models/control_delegation.py', 'models/control_budget.py', 'models/control_record.py')
HANGUL = re.compile('[가-힣]')


def codes_in_source():
    found = set()
    for name in SOURCES:
        found |= set(re.findall(r"ControlError\('([a-z_0-9]+)'", (ADDON / name).read_text(encoding='utf-8')))
    return found


class TableTest(unittest.TestCase):
    def test_every_refusal_the_code_can_raise_is_explained_or_deliberately_not_shown(self):
        unknown = codes_in_source() - set(messages.ERROR_TEXT) - messages.NOT_SHOWN
        self.assertEqual(unknown, set(), 'add a Korean sentence for each of these codes, or list it in NOT_SHOWN')

    def test_a_code_is_either_explained_or_not_shown_never_both(self):
        self.assertEqual(set(messages.ERROR_TEXT) & messages.NOT_SHOWN, set())

    def test_every_sentence_is_korean_and_ends_with_a_period(self):
        for code, text in messages.ERROR_TEXT.items():
            with self.subTest(code=code):
                self.assertTrue(HANGUL.search(text) and text.endswith('.'), text)

    def test_no_code_in_the_table_is_dead(self):
        self.assertLessEqual(set(messages.ERROR_TEXT), codes_in_source())


class ExplainTest(unittest.TestCase):
    def test_the_sentence_is_followed_by_the_code_for_the_support_team(self):
        self.assertEqual(messages.explain('delegation_limit'), f"{messages.ERROR_TEXT['delegation_limit']} (delegation_limit)")

    def test_a_code_without_a_sentence_still_tells_the_code(self):
        text = messages.explain('something_new')
        self.assertIn('(something_new)', text)
        self.assertTrue(HANGUL.search(text))

    def test_a_value_that_is_not_a_code_does_not_break_the_message(self):
        for value in (None, '', 5, ['x']):
            with self.subTest(value=value):
                self.assertTrue(HANGUL.search(messages.explain(value)))

    def test_the_expired_notice_is_a_sentence_of_its_own(self):
        self.assertTrue(HANGUL.search(messages.EXPIRED) and '만료' in messages.EXPIRED)


if __name__ == '__main__':
    unittest.main()
