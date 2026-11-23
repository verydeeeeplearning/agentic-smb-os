"""Overlapping real database snapshots must discover one durable stock task and never over-reserve a shared budget."""

from uuid import uuid4

from odoo import Command, SUPERUSER_ID, api
from odoo.http.retrying import retrying
from odoo.modules.registry import Registry
from odoo.tests import tagged
from odoo.tests.common import BaseCase, get_db_name
from odoo.tools import SQL, mute_logger

from .common import ReplenishmentFixture


class EmptyNativeFixture(ReplenishmentFixture):
    @classmethod
    def set_native_quantity(cls, count):
        # Zero native stock is a real shortage and leaves no committed inventory movement to clean up.
        pass


@tagged('-at_install', 'post_install')
class TestInventoryMonitorConcurrency(BaseCase):
    def committed_fixture(self, registry, *, shared_budget=None, second_product=False):
        """Commit a virtual store, its monitor and an owner-enabled policy; remove everything afterwards."""
        with registry.cursor() as cr:
            root = api.Environment(cr, SUPERUSER_ID, {})
            fixture = EmptyNativeFixture
            fixture.env = root
            fixture.make_virtual_fixture()
            store_id, company_id, worker_id = fixture.store.id, fixture.virtual_company.id, fixture.worker.id
            user_ids = [fixture.owner.id, fixture.worker.id, fixture.outsider.id]
            partner_ids = [fixture.owner.partner_id.id, fixture.worker.partner_id.id, fixture.outsider.partner_id.id]
            product_ids, supplier_id, warehouse_id = [fixture.product.id], fixture.supplier.id, fixture.warehouse.id
            category_id = fixture.product.categ_id.id
            environments = [fixture.environment]
            if second_product:
                product = fixture.native['product.product'].create({
                    'name': 'Committed shared budget second product', 'type': 'consu', 'is_storable': True,
                    'tracking': False, 'company_id': company_id, 'categ_id': category_id,
                    'uom_id': fixture.product.uom_id.id, 'standard_price': 1000,
                    'taxes_id': [Command.clear()], 'supplier_taxes_id': [Command.clear()]})
                product_ids.append(product.id)
                environments.append(fixture.native['smb.replenishment.environment']._make(fixture.store, {
                    'name': product.name, 'warehouse_id': warehouse_id, 'product_id': product.id,
                    'supplier_id': supplier_id, 'owner_id': fixture.owner.id, 'unit_price_minor': '1000'}))
            owner_env = fixture.native['smb.replenishment.monitor'].with_user(fixture.owner).env
            lines = [{'environment_ref': environment.public_id, 'reorder_point': '3', 'target_qty': '12',
                      'budget_minor': '10000' if shared_budget else '20000'} for environment in environments]
            extra = {'shared_budget_minor': shared_budget} if shared_budget else {}
            monitor = owner_env['smb.replenishment.monitor']._create_monitor(
                'Committed scan race fixture', lines, 300, 10, fixture.worker, str(uuid4()), **extra)
            monitor._enable()
            monitor_id = monitor.id

        def cleanup():
            with registry.cursor() as cr:
                for table in ('smb_control_request', 'smb_control_event'):
                    cr.execute(SQL('DELETE FROM %s WHERE store_id=%s', SQL.identifier(table), store_id))
                cr.execute('UPDATE smb_config_item SET current_revision_id=NULL WHERE store_id=%s', [store_id])
                for table in ('smb_config_revision', 'smb_config_item'):
                    cr.execute(SQL('DELETE FROM %s WHERE store_id=%s', SQL.identifier(table), store_id))
                cr.execute('UPDATE smb_replenishment_monitor_line SET current_task_id=NULL WHERE store_id=%s', [store_id])
                cr.execute('UPDATE smb_replenishment_task SET monitor_line_id=NULL, budget_hold_id=NULL WHERE store_id=%s', [store_id])
                for table in ('smb_replenishment_budget_hold', 'smb_replenishment_task', 'smb_replenishment_monitor_line',
                              'smb_replenishment_monitor', 'smb_replenishment_environment'):
                    cr.execute(SQL('DELETE FROM %s WHERE store_id=%s', SQL.identifier(table), store_id))
                cr.execute('DELETE FROM smb_store_user_rel WHERE store_id=%s', [store_id])
                cr.execute('DELETE FROM smb_store WHERE id=%s', [store_id])
                cr.execute('DELETE FROM smb_role_assignment WHERE user_id = ANY(%s)', [user_ids])
                cr.execute('DELETE FROM smb_role_template WHERE company_id=%s', [company_id])
                env = api.Environment(cr, SUPERUSER_ID, {})
                env['product.product'].browse(product_ids).unlink()
                env['product.category'].browse(category_id).unlink()
                env['res.partner'].browse(supplier_id).unlink()
                env['res.users'].browse(user_ids).unlink()
                env['res.partner'].browse(partner_ids).unlink()
                env['stock.rule'].with_context(active_test=False).search([('company_id', '=', company_id)]).unlink()
                env['stock.warehouse'].browse(warehouse_id).unlink()
                if 'payment.provider' in env:
                    # Creating a company copies the installed payment providers into it, and they block its deletion.
                    env['payment.provider'].with_context(active_test=False).search([('company_id', '=', company_id)]).unlink()
                env['res.company'].browse(company_id).unlink()
        self.addCleanup(cleanup)
        return store_id, monitor_id, worker_id, {'allowed_company_ids': [company_id]}

    @mute_logger('odoo.sql_db')
    def test_overlapping_scans_retry_to_one_created_task(self):
        registry = Registry(get_db_name())
        store_id, monitor_id, worker_id, context = self.committed_fixture(registry)
        with registry.cursor() as first_cr, registry.cursor() as second_cr:
            first_env = api.Environment(first_cr, worker_id, context)
            second_env = api.Environment(second_cr, worker_id, context)
            first = first_env['smb.replenishment.monitor'].browse(monitor_id)
            second = second_env['smb.replenishment.monitor'].browse(monitor_id)
            self.assertEqual(first._as_payload()['created_tasks'], 0)
            self.assertEqual(second._as_payload()['created_tasks'], 0)
            created = first._scan()
            reference = created['task_refs'][0]
            first_cr.commit()
            attempts = []

            def overlapping_scan():
                attempts.append(1)
                return second._scan()

            result = retrying(overlapping_scan, second_env, close_on_commit=False)
            self.assertEqual(len(attempts), 2)
            self.assertEqual(result['task_refs'], [reference])
            self.assertEqual(result['created_tasks'], 1)
        with registry.cursor() as cr:
            env = api.Environment(cr, worker_id, context)
            monitor = env['smb.replenishment.monitor'].browse(monitor_id)
            tasks = env['smb.replenishment.task'].search([('store_id', '=', store_id)])
            self.assertEqual(len(tasks), 1)
            self.assertEqual(tasks.public_id, reference)
            self.assertEqual(monitor.created_tasks, 1)
            self.assertEqual(monitor.line_ids.generation, 1)
            self.assertFalse(tasks.purchase_id)
            self.assertFalse(tasks.run_ids)

    @mute_logger('odoo.sql_db')
    def test_overlapping_scans_cannot_reserve_more_than_the_shared_budget(self):
        registry = Registry(get_db_name())
        store_id, monitor_id, worker_id, context = self.committed_fixture(registry, shared_budget='10000', second_product=True)
        with registry.cursor() as first_cr, registry.cursor() as second_cr:
            first_env = api.Environment(first_cr, worker_id, context)
            second_env = api.Environment(second_cr, worker_id, context)
            first = first_env['smb.replenishment.monitor'].browse(monitor_id)
            second = second_env['smb.replenishment.monitor'].browse(monitor_id)
            # Both sessions see an unspent budget when they start; only one reservation of 10000 fits.
            self.assertEqual(first._as_payload()['shared_budget']['remaining_minor'], '10000')
            self.assertEqual(second._as_payload()['shared_budget']['remaining_minor'], '10000')
            first._scan()
            first_cr.commit()
            attempts = []

            def overlapping_scan():
                attempts.append(1)
                return second._scan()

            result = retrying(overlapping_scan, second_env, close_on_commit=False)
            self.assertEqual(len(attempts), 2)
            self.assertEqual(result['shared_budget'], {'total_minor': '10000', 'reserved_minor': '10000',
                                                       'committed_minor': '0', 'remaining_minor': '0'})
            self.assertEqual(len(result['task_refs']), 1)
        with registry.cursor() as cr:
            env = api.Environment(cr, worker_id, context)
            monitor = env['smb.replenishment.monitor'].browse(monitor_id)
            holds = env['smb.replenishment.budget.hold'].search([('store_id', '=', store_id)])
            tasks = env['smb.replenishment.task'].search([('store_id', '=', store_id)])
            self.assertEqual((len(tasks), len(holds)), (1, 1))
            self.assertEqual((holds.state, holds.amount_minor, holds.task_id), ('reserved', '10000', tasks))
            self.assertEqual(sorted(line.observed['state'] for line in monitor.line_ids), ['active', 'shared_budget_blocked'])
            self.assertEqual(monitor.created_tasks, 1)
