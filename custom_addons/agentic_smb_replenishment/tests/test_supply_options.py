"""Alternative supplier candidates and virtual supply notices; no supplier is contacted."""

from uuid import uuid4

from odoo.exceptions import AccessError

from odoo.addons.agentic_smb.models.control_record import ControlError, digest

from .common import ReplenishmentCommon

OPTION = 'smb.replenishment.supplier.option'
NOTICE = 'smb.replenishment.supply.notice'


class SupplyFixture:
    def alt_supplier(self, name='Unit alternative supplier', **values):
        return self.native['res.partner'].create(dict({
            'name': name + ' ' + uuid4().hex[:6], 'supplier_rank': 1,
            'company_id': self.virtual_company.id, 'email': False}, **values))

    def option(self, supplier=None, *, price='1200', days=3, key=None, env=None):
        owner = env if env is not None else self.owner_env()
        return owner[OPTION]._add_candidate(self.environment, supplier or self.alt_supplier(), price, days, key or str(uuid4()))

    def notice(self, supplier, kind, days=None, *, reference=None, key=None, env=None):
        owner = env if env is not None else self.owner_env()
        return owner[NOTICE]._record(self.environment, supplier, kind, days,
            reference or 'virtual-supply-' + uuid4().hex, key or str(uuid4()))

    def candidates(self):
        return self.owner_env()['smb.replenishment.environment'].browse(self.environment.id)._supplier_candidates()

    def candidate(self, supplier):
        return next(item for item in self.candidates() if item['supplier_id'] == supplier.id)

    def events(self, kind):
        return self.native['smb.control.event'].search([('store_id', '=', self.store.id), ('kind', '=', kind)])


class TestSupplierOptions(SupplyFixture, ReplenishmentCommon):
    def test_environment_without_options_has_only_its_existing_supplier(self):
        rows = self.candidates()
        self.assertEqual(len(rows), 1)
        primary = rows[0]
        self.assertEqual((primary['supplier_id'], primary['primary'], primary['unit_price_minor']),
                         (self.supplier.id, True, self.environment.unit_price_minor))
        self.assertEqual((primary['lead_days'], primary['status'], primary['delay_days'], primary['selectable']),
                         (None, 'available', None, True))

    def test_registered_option_is_listed_after_the_primary_supplier(self):
        alternative = self.alt_supplier()
        option = self.option(alternative, price='1200', days=3)
        self.assertEqual((option.supplier_id, option.unit_price_minor, option.lead_days),
                         (alternative.sudo(), '1200', 3))
        rows = self.candidates()
        self.assertEqual([item['supplier_id'] for item in rows], [self.supplier.id, alternative.id])
        self.assertEqual((rows[1]['primary'], rows[1]['unit_price_minor'], rows[1]['lead_days']), (False, '1200', 3))
        self.assertEqual(len(self.events('replenishment.supplier_option_registered')), 1)

    def test_invalid_option_values_are_rejected(self):
        for price, days in (('0', 3), ('-1', 3), ('abc', 3), ('1000001', 3), (1200, 3), ('1200', 0), ('1200', 61),
                            ('1200', True), ('1200', None)):
            with self.assertRaises(ControlError):
                self.option(price=price, days=days)
        self.assertFalse(self.native[OPTION].search([('environment_id', '=', self.environment.id)]))

    def test_supplier_must_be_a_dedicated_virtual_partner(self):
        other_company = self.native['res.company'].sudo().create({'name': 'Unit other company ' + uuid4().hex[:6]})
        foreign = self.native['res.partner'].create({'name': 'Unit foreign supplier', 'company_id': other_company.id})
        for supplier in (foreign, self.alt_supplier(email='real-supplier@example.com')):
            with self.assertRaises(ControlError) as caught:
                self.option(supplier)
            self.assertEqual(caught.exception.code, 'supplier_option_scope')

    def test_duplicate_supplier_and_the_primary_supplier_are_rejected(self):
        alternative = self.alt_supplier()
        self.option(alternative)
        for supplier in (alternative, self.supplier):
            with self.assertRaises(ControlError) as caught:
                self.option(supplier)
            self.assertEqual(caught.exception.code, 'supplier_option_exists')

    def test_only_the_environment_owner_with_the_manager_role_can_register(self):
        with self.assertRaises(ControlError) as caught:
            self.option(env=self.native[OPTION].with_user(self.worker).env)
        self.assertEqual(caught.exception.code, 'role_forbidden')
        with self.assertRaises((ControlError, AccessError)):
            self.option(env=self.native[OPTION].with_user(self.outsider).env)

    def test_registration_is_idempotent_and_detects_a_changed_body(self):
        alternative, key = self.alt_supplier(), str(uuid4())
        first = self.option(alternative, key=key)
        self.assertEqual(self.option(alternative, key=key), first)
        self.assertEqual(self.native[OPTION].search_count([('environment_id', '=', self.environment.id)]), 1)
        with self.assertRaises(ControlError) as caught:
            self.option(alternative, price='1300', key=key)
        self.assertEqual(caught.exception.code, 'idempotency_conflict')

    def test_option_cannot_be_edited_or_deleted(self):
        option = self.option()
        with self.assertRaises(AccessError):
            option.write({'unit_price_minor': '1'})
        with self.assertRaises(AccessError):
            option.unlink()
        with self.assertRaises(ControlError) as caught:
            option._set({'unit_price_minor': '1'})
        self.assertEqual(caught.exception.code, 'supply_record_is_immutable')

    def test_unrelated_store_users_cannot_read_an_option(self):
        option = self.option()
        with self.assertRaises((ControlError, AccessError)):
            option.with_user(self.outsider)._scope()


class TestVirtualSupplyNotices(SupplyFixture, ReplenishmentCommon):
    def test_out_of_stock_makes_a_supplier_unselectable(self):
        alternative = self.alt_supplier()
        self.option(alternative)
        self.notice(alternative, 'out_of_stock')
        row = self.candidate(alternative)
        self.assertEqual((row['status'], row['delay_days'], row['selectable']), ('out_of_stock', None, False))
        self.assertTrue(self.candidate(self.supplier)['selectable'])

    def test_delay_is_reported_with_its_days_and_is_not_selectable_by_default(self):
        self.notice(self.supplier, 'delayed', 3)
        row = self.candidate(self.supplier)
        self.assertEqual((row['status'], row['delay_days'], row['selectable']), ('delayed', 3, False))

    def test_restored_notice_makes_the_supplier_available_again(self):
        self.notice(self.supplier, 'out_of_stock')
        self.notice(self.supplier, 'restored')
        row = self.candidate(self.supplier)
        self.assertEqual((row['status'], row['delay_days'], row['selectable']), ('available', None, True))

    def test_the_latest_notice_wins(self):
        self.notice(self.supplier, 'out_of_stock')
        self.notice(self.supplier, 'delayed', 5)
        self.assertEqual(self.candidate(self.supplier)['status'], 'delayed')
        self.notice(self.supplier, 'out_of_stock')
        self.assertEqual(self.candidate(self.supplier)['status'], 'out_of_stock')

    def test_a_notice_only_changes_the_named_supplier(self):
        alternative = self.alt_supplier()
        self.option(alternative)
        self.notice(alternative, 'out_of_stock')
        self.assertEqual(self.candidate(self.supplier)['status'], 'available')

    def test_notice_needs_a_registered_candidate_and_a_valid_shape(self):
        with self.assertRaises(ControlError) as caught:
            self.notice(self.alt_supplier(), 'out_of_stock')
        self.assertEqual(caught.exception.code, 'supply_notice_supplier_scope')
        for kind, days in (('delayed', None), ('delayed', 0), ('delayed', 91), ('out_of_stock', 3), ('arrived', None)):
            with self.assertRaises(ControlError):
                self.notice(self.supplier, kind, days)
        self.assertFalse(self.native[NOTICE].search([('environment_id', '=', self.environment.id)]))

    def test_same_external_reference_is_idempotent_and_a_changed_one_conflicts(self):
        reference = 'virtual-supply-fixed'
        first = self.notice(self.supplier, 'delayed', 2, reference=reference)
        self.assertEqual(self.notice(self.supplier, 'delayed', 2, reference=reference), first)
        self.assertEqual(self.native[NOTICE].search_count([('environment_id', '=', self.environment.id)]), 1)
        self.assertEqual(len(self.events('replenishment.virtual_supply_notice')), 1)
        with self.assertRaises(ControlError) as caught:
            self.notice(self.supplier, 'delayed', 4, reference=reference)
        self.assertEqual(caught.exception.code, 'supply_notice_conflict')

    def test_same_key_with_a_different_body_conflicts(self):
        key = str(uuid4())
        self.notice(self.supplier, 'out_of_stock', key=key, reference='virtual-supply-a')
        with self.assertRaises(ControlError) as caught:
            self.notice(self.supplier, 'out_of_stock', key=key, reference='virtual-supply-b')
        self.assertEqual(caught.exception.code, 'idempotency_conflict')

    def test_notice_is_marked_as_virtual_input_and_never_as_a_real_supplier_event(self):
        notice = self.notice(self.supplier, 'out_of_stock')
        self.assertEqual(notice.source, 'virtual_input')
        payload = notice._as_payload()
        self.assertIs(payload['real_supplier_event'], False)
        self.assertEqual(payload['boundary']['mode'], 'virtual_erp')
        self.assertIs(payload['boundary']['external_supplier_contacted'], False)
        event = self.events('replenishment.virtual_supply_notice')
        self.assertEqual(len(event), 1)
        self.assertIs(event.payload['real_supplier_event'], False)
        self.assertEqual(event.payload['boundary']['mode'], 'virtual_erp')

    def test_notice_cannot_be_edited_or_deleted(self):
        notice = self.notice(self.supplier, 'out_of_stock')
        with self.assertRaises(AccessError):
            notice.write({'kind': 'restored'})
        with self.assertRaises(AccessError):
            notice.unlink()
        with self.assertRaises(ControlError) as caught:
            notice._set({'kind': 'restored'})
        self.assertEqual(caught.exception.code, 'supply_record_is_immutable')

    def test_only_the_environment_owner_with_the_manager_role_can_record(self):
        with self.assertRaises(ControlError) as caught:
            self.notice(self.supplier, 'out_of_stock', env=self.native[NOTICE].with_user(self.worker).env)
        self.assertEqual(caught.exception.code, 'role_forbidden')

    def test_unrelated_store_users_cannot_read_a_notice(self):
        notice = self.notice(self.supplier, 'out_of_stock')
        with self.assertRaises((ControlError, AccessError)):
            notice.with_user(self.outsider)._scope()

    def test_notices_do_not_change_the_facts_a_running_goal_decides_on(self):
        task = self.task()
        before = digest(task._facts())
        self.notice(self.supplier, 'out_of_stock')
        self.notice(self.supplier, 'delayed', 4)
        self.assertEqual(digest(task._facts()), before)
        self.assertEqual(task._as_payload()['facts_hash'], before)


class TestSupplyIntakeWizards(SupplyFixture, ReplenishmentCommon):
    def test_option_wizard_registers_through_the_same_service(self):
        alternative = self.alt_supplier()
        wizard = self.owner_env()['smb.replenishment.supplier.option.intake'].create({
            'environment_id': self.environment.id, 'supplier_id': alternative.id,
            'unit_price_minor': '1100', 'lead_days': 2})
        self.assertEqual(wizard.action_register()['type'], 'ir.actions.act_window_close')
        option = self.native[OPTION].search([('environment_id', '=', self.environment.id)])
        self.assertEqual((option.supplier_id, option.unit_price_minor, option.lead_days), (alternative.sudo(), '1100', 2))
        wizard.action_register()
        self.assertEqual(self.native[OPTION].search_count([('environment_id', '=', self.environment.id)]), 1)

    def test_notice_wizard_records_a_virtual_notice(self):
        wizard = self.owner_env()['smb.replenishment.supply.notice.intake'].create({
            'environment_id': self.environment.id, 'supplier_id': self.supplier.id,
            'kind': 'delayed', 'delay_days': 4})
        self.assertEqual(wizard.action_register()['type'], 'ir.actions.act_window_close')
        notice = self.native[NOTICE].search([('environment_id', '=', self.environment.id)])
        self.assertEqual((notice.kind, notice.delay_days, notice.source), ('delayed', 4, 'virtual_input'))
        self.assertEqual(self.candidate(self.supplier)['delay_days'], 4)
