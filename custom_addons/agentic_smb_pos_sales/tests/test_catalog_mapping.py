"""The provider catalog is a read-only list; a store manager decides which Odoo product a provider code means."""

import copy
from uuid import uuid4

from odoo.addons.agentic_smb.api.records import ControlError
from odoo.exceptions import AccessError, UserError
from odoo.tests import tagged
from odoo.tools import mute_logger

from .common import PosSalesCommon, catalog_envelope, item, pages


def code_of(test, callback):
    with test.assertRaises(ControlError) as caught:
        callback()
    return caught.exception.code


@tagged('-at_install', 'post_install')
class TestCatalog(PosSalesCommon):
    def items(self):
        return self.env['smb.pos.sales.item'].sudo().search([('connection_id', '=', self.connection.id)], order='item_ref')

    def test_catalog_items_are_stored_once(self):
        data, key = catalog_envelope(), str(uuid4())
        sync = self.ingest_catalog(data, key=key)
        self.assertEqual((sync.kind, sync.status, sync.received_count, sync.applied_count), ('catalog', 'complete', 4, 4))
        self.assertEqual(self.ingest_catalog(data, key=key), sync)
        self.assertEqual(self.ingest_catalog(data), sync)
        self.assertEqual(self.items().mapped('code'), ['SKU-WATER-500', 'SKU-RAMEN-01', 'SKU-UMBRELLA', False])
        self.assertEqual(self.items()[0].price_minor, '1000')
        self.assertTrue(all(self.items().mapped('listed')))

    def test_a_later_catalog_updates_prices_and_marks_removed_items(self):
        self.ingest_catalog()
        later = [item(0, price_minor='1200'), item(1), item(2)]
        sync = self.ingest_catalog(catalog_envelope(later))
        self.assertEqual((sync.status, sync.applied_count), ('complete', 2))      # one changed, one no longer listed
        records = self.items()
        self.assertEqual(records[0].price_minor, '1200')
        self.assertEqual(records.mapped('listed'), [True, True, True, False])
        self.assertEqual(len(records), 4)                                          # history is kept, not deleted

    def test_incomplete_or_malformed_catalogs_change_nothing(self):
        data = catalog_envelope()
        data['complete'] = False
        self.assertEqual(self.ingest_catalog(data).status, 'quarantined')
        self.assertFalse(self.items())
        for name, mutate, expected in (
                ('unknown state', lambda d: d['items'][0].update(state='UNDEFINED'), 'invalid_provider_item'),
                ('repeated item', lambda d: d['items'].append(copy.deepcopy(d['items'][0])), 'provider_item_scope'),
                ('orders contract', lambda d: d.update(contract_version='pos-orders@1'), 'provider_envelope_mismatch'),
                ('old provider-named contract', lambda d: d.update(contract_version='toss-place-catalog@1'), 'provider_envelope_mismatch'),
                ('no provider', lambda d: d.pop('provider'), 'provider_envelope_mismatch'),
                ('another provider', lambda d: d.update(provider='sample_pos'), 'provider_envelope_mismatch'),
                ('other merchant', lambda d: d.update(merchant_ref='1'), 'provider_envelope_mismatch')):
            data = catalog_envelope()
            mutate(data)
            with self.subTest(case=name):
                self.assertEqual(code_of(self, lambda: self.ingest_catalog(data)), expected)
        self.assertFalse(self.items())

    def test_a_catalog_reference_cannot_be_reused_for_other_content(self):
        data = catalog_envelope()
        self.ingest_catalog(data)
        changed = copy.deepcopy(data)
        changed['items'].pop()
        changed['pages'] = pages((3, 0))
        self.assertEqual(code_of(self, lambda: self.ingest_catalog(changed)), 'provider_sync_conflict')

    def test_only_the_worker_of_the_store_can_ingest(self):
        self.assertEqual(code_of(self, lambda: self.as_owner()._ingest_catalog(catalog_envelope(), str(uuid4()))), 'role_forbidden')


@tagged('-at_install', 'post_install')
class TestMapping(PosSalesCommon):
    def mappings(self, code=None):
        domain = [('source_kind', '=', 'pos_item_code'), ('source_ref', '=', self.connection.sudo().public_id)]
        if code:
            domain.append(('raw_term', '=', code))
        return self.env['smb.rule.alias'].sudo().search(domain, order='revision')

    def test_mapping_the_codes_of_an_order_makes_it_ready(self):
        self.ingest_orders()
        self.map_code('SKU-WATER-500')
        self.assertEqual(self.readiness()['MOCK-RETAIL-001'], 'mapping_required')   # the ramen line still waits
        self.map_code('SKU-RAMEN-01')
        self.map_code('SKU-UMBRELLA')
        self.assertEqual(self.readiness(), {'MOCK-RETAIL-001': 'ready', 'MOCK-RETAIL-002': 'ready',
                                            'MOCK-RETAIL-003': 'cancelled', 'MOCK-RETAIL-004': 'code_missing'})

    def test_orders_received_after_the_mapping_are_ready_at_once(self):
        for code in self.products:
            self.map_code(code)
        self.ingest_orders()
        self.assertEqual(self.readiness()['MOCK-RETAIL-001'], 'ready')

    def test_mapping_is_idempotent_and_remapping_keeps_the_history(self):
        key = str(uuid4())
        first = self.map_code('SKU-WATER-500', key=key)
        self.assertEqual(self.map_code('SKU-WATER-500', key=key), first)
        self.assertEqual(self.map_code('SKU-WATER-500'), first)                      # the same product again changes nothing
        self.assertEqual((first.revision, first.status, first.product_id), (1, 'confirmed', self.products['SKU-WATER-500']))
        second = self.map_code('SKU-WATER-500', self.products['SKU-RAMEN-01'])
        self.assertEqual((second.revision, second.status), (2, 'confirmed'))
        self.assertEqual((first.status, bool(first.retired_at)), ('retired', True))
        self.assertEqual(len(self.mappings('SKU-WATER-500')), 2)
        self.assertEqual(second.proposed_by_id, self.owner)

    def test_removing_a_mapping_makes_its_orders_wait_again(self):
        self.ingest_orders()
        for code in self.products:
            self.map_code(code)
        retired = self.as_owner()._unmap_product('SKU-UMBRELLA', str(uuid4()))
        self.assertEqual(retired.status, 'retired')
        self.assertEqual(self.readiness()['MOCK-RETAIL-002'], 'mapping_required')
        self.assertEqual(code_of(self, lambda: self.as_owner()._unmap_product('SKU-UMBRELLA', str(uuid4()))), 'mapping_not_found')

    def test_only_a_manager_who_is_a_member_can_map(self):
        water = self.products['SKU-WATER-500']
        self.assertEqual(code_of(self, lambda: self.as_worker()._map_product('SKU-WATER-500', water.with_user(self.worker), str(uuid4()))), 'role_forbidden')
        with self.assertRaises((ControlError, AccessError)):
            self.connection.with_user(self.outsider)._map_product('SKU-WATER-500', water.with_user(self.outsider), str(uuid4()))
        self.assertFalse(self.mappings())

    def test_products_that_cannot_be_sold_from_this_store_are_refused(self):
        other_company = self.env['res.company'].sudo().create({'name': 'POS sales other company'})
        cases = {
            'service': self.env['product.product'].sudo().create({'name': 'Service', 'type': 'service'}),
            'not for sale': self.env['product.product'].sudo().create({'name': 'Internal', 'type': 'consu', 'sale_ok': False}),
            'other company': self.env['product.product'].sudo().create({'name': 'Other', 'type': 'consu', 'company_id': other_company.id}),
            'archived': self.env['product.product'].sudo().create({'name': 'Old', 'type': 'consu', 'active': False}),
        }
        for name, product in cases.items():
            with self.subTest(case=name), self.assertRaises((ControlError, AccessError)) as caught:
                self.map_code('SKU-WATER-500', product)
            if isinstance(caught.exception, ControlError):
                self.assertEqual(caught.exception.code, 'product_not_mappable')
        for value in ('', ' SKU', 'X' * 65):
            with self.subTest(code=value):
                self.assertEqual(code_of(self, lambda: self.map_code(value, self.products['SKU-WATER-500'])), 'invalid_item_code')
        self.assertFalse(self.mappings())

    def test_mapping_records_cannot_be_written_directly(self):
        mapping = self.map_code('SKU-WATER-500')
        with self.assertRaises(AccessError):
            mapping.with_user(self.owner).write({'product_id': self.products['SKU-RAMEN-01'].id})
        with self.assertRaises(AccessError):
            self.env['smb.rule.alias'].with_user(self.owner).create({'raw_term': 'X'})

    def test_two_active_mappings_of_one_code_cannot_exist(self):
        first = self.map_code('SKU-WATER-500')
        with self.assertRaises(Exception), mute_logger('odoo.sql_db'), self.env.cr.savepoint():
            self.env['smb.rule.alias']._make(self.store, {
                'rule_key': first.rule_key, 'source_kind': 'pos_item_code', 'source_ref': self.connection.public_id,
                'raw_term': first.raw_term, 'normalized_term': first.normalized_term, 'match_kind': 'code',
                'product_id': first.product_id.id, 'status': 'confirmed', 'revision': 9,
                'proposed_by_id': self.owner.id, 'proposed_via': 'owner'})

    def test_the_item_shows_its_current_product_and_the_dialog_maps_it(self):
        self.ingest_catalog()
        water = self.env['smb.pos.sales.item'].with_user(self.owner).search([('connection_id', '=', self.connection.id), ('code', '=', 'SKU-WATER-500')])
        self.assertFalse(water.product_id)
        self.assertEqual(water.mapping_state, 'unmapped')
        action = water.action_map()
        self.assertEqual(action['res_model'], 'smb.pos.sales.mapping.intake')
        dialog = self.env['smb.pos.sales.mapping.intake'].with_user(self.owner).with_context(action['context']).create(
            {'product_id': self.products['SKU-WATER-500'].id})
        self.assertEqual((dialog.connection_id, dialog.item_code), (self.connection, 'SKU-WATER-500'))
        dialog.action_apply()
        water.invalidate_recordset()
        self.assertEqual(water.product_id, self.products['SKU-WATER-500'])
        self.assertEqual(water.mapping_state, 'mapped')
        nameless = self.env['smb.pos.sales.item'].with_user(self.owner).search([('connection_id', '=', self.connection.id), ('code', '=', False)])
        self.assertEqual(nameless.mapping_state, 'no_code')
        with self.assertRaises(UserError):
            nameless.action_map()
        service = self.env['product.product'].sudo().create({'name': 'Service', 'type': 'service'})
        bad = self.env['smb.pos.sales.mapping.intake'].with_user(self.owner).with_context(action['context']).create({'product_id': service.id})
        with self.assertRaises(UserError) as caught:
            bad.action_apply()
        self.assertNotIsInstance(caught.exception, ControlError)
        self.assertIn('product_not_mappable', str(caught.exception))
