"""What every SecretStorePort must do. A test class sets ``self.store`` in setUp and inherits these tests."""

from saas.domain.secret import Secret


class SecretStoreContract:
    def test_a_stored_secret_is_read_back_and_other_names_are_kept_on_overwrite(self):
        self.store.put('cafe1', 'admin_password', Secret('one'))
        self.store.put('cafe1', 'service/control_worker', Secret('two'))
        self.store.put('cafe1', 'admin_password', Secret('three'))
        self.assertEqual(self.store.get('cafe1', 'admin_password'), Secret('three'))
        self.assertEqual(self.store.get('cafe1', 'service/control_worker'), Secret('two'))

    def test_missing_values_are_none(self):
        self.assertIsNone(self.store.get('cafe1', 'admin_password'))
        self.store.put('cafe1', 'a', Secret('x'))
        self.assertIsNone(self.store.get('cafe1', 'b'))
        self.assertIsNone(self.store.get('cafe2', 'a'))

    def test_the_names_of_a_tenant_are_listed_in_order_and_without_values(self):
        self.assertEqual(tuple(self.store.names('cafe1')), ())
        self.store.put('cafe1', 'service/control_worker', Secret('VALUE-ONE'))
        self.store.put('cafe1', 'connector/toss_place/r_42', Secret('VALUE-TWO'))
        self.store.put('cafe2', 'admin_password', Secret('VALUE-THREE'))
        self.assertEqual(tuple(self.store.names('cafe1')), ('connector/toss_place/r_42', 'service/control_worker'))
        self.assertNotIn('VALUE', repr(self.store.names('cafe1')))

    def test_delete_all_removes_only_that_tenant_and_can_be_repeated(self):
        self.store.put('cafe1', 'a', Secret('one'))
        self.store.put('cafe2', 'a', Secret('two'))
        self.store.delete_all('cafe1')
        self.store.delete_all('cafe1')
        self.assertIsNone(self.store.get('cafe1', 'a'))
        self.assertEqual(tuple(self.store.names('cafe1')), ())
        self.assertEqual(self.store.get('cafe2', 'a'), Secret('two'))

    def test_a_value_survives_any_text(self):
        for value in ('한글 비밀값', '{"access_key": "A", "secret_key": "B"}', 'line one\nline two', ' spaces ', 'x' * 5000):
            with self.subTest(value=value[:20]):
                self.store.put('cafe1', 'a', Secret(value))
                self.assertEqual(self.store.get('cafe1', 'a').reveal(), value)

    def test_unsafe_tenant_ids_and_names_are_refused(self):
        for tenant_id in ('../x', 'Cafe1', 'ab', 'cafe/1', ''):
            with self.subTest(tenant_id=tenant_id):
                with self.assertRaises(ValueError):
                    self.store.put(tenant_id, 'a', Secret('x'))
                with self.assertRaises(ValueError):
                    self.store.get(tenant_id, 'a')
                with self.assertRaises(ValueError):
                    self.store.names(tenant_id)
        for name in ('', '../x', 'Upper', 'a b'):
            with self.subTest(name=name):
                with self.assertRaises(ValueError):
                    self.store.put('cafe1', name, Secret('x'))
