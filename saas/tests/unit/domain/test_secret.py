"""A Secret must not reach a log line, a repr, a JSON document or a pickle by accident."""

import json
import pickle
import unittest
from dataclasses import dataclass

from saas.domain.secret import Secret

VALUE = 'k3y-VALUE-do-not-print'


class SecretTest(unittest.TestCase):
    def test_reveal_returns_the_value(self):
        self.assertEqual(Secret(VALUE).reveal(), VALUE)

    def test_every_text_form_hides_the_value(self):
        secret = Secret(VALUE)
        forms = [repr(secret), str(secret), f'{secret}', '%s' % secret, '{}'.format(secret), f'{secret!r}']
        for form in forms:
            with self.subTest(form=form):
                self.assertNotIn(VALUE, form)

    def test_a_dataclass_holding_a_secret_hides_it_in_its_repr(self):
        @dataclass
        class Holder:
            password: Secret

        self.assertNotIn(VALUE, repr(Holder(Secret(VALUE))))

    def test_json_and_pickle_refuse_a_secret(self):
        with self.assertRaises(TypeError):
            json.dumps({'key': Secret(VALUE)})
        with self.assertRaises(TypeError):
            pickle.dumps(Secret(VALUE))

    def test_equal_values_are_equal_and_a_secret_never_equals_plain_text(self):
        self.assertEqual(Secret(VALUE), Secret(VALUE))
        self.assertNotEqual(Secret(VALUE), Secret('other'))
        self.assertNotEqual(Secret(VALUE), VALUE)

    def test_a_secret_is_not_hashable_so_it_cannot_become_a_dictionary_key_or_set_member(self):
        with self.assertRaises(TypeError):
            hash(Secret(VALUE))

    def test_an_empty_value_is_refused(self):
        for bad in ('', None, 5):
            with self.subTest(value=bad):
                with self.assertRaises((ValueError, TypeError)):
                    Secret(bad)


if __name__ == '__main__':
    unittest.main()
