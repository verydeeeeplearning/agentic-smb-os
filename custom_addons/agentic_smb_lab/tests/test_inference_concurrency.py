"""Real overlapping transactions must not reserve two simultaneous model calls."""

from uuid import uuid4

from odoo import Command, SUPERUSER_ID, api
from odoo.http.retrying import retrying
from odoo.modules.registry import Registry
from odoo.tests import new_test_user, tagged
from odoo.tests.common import BaseCase, get_db_name
from odoo.tools import SQL, mute_logger

from odoo.addons.agentic_smb.tests.test_operations import envelope, toss_fixture
from odoo.addons.agentic_smb.models.control_record import ControlError


@tagged('-at_install', 'post_install')
class TestInferenceConcurrency(BaseCase):
    @mute_logger('odoo.sql_db')
    def test_overlapping_different_keys_preserve_one_held_call(self):
        registry = Registry(get_db_name())
        suffix = uuid4().hex
        with registry.cursor() as cr:
            root = api.Environment(cr, SUPERUSER_ID, {})
            self.enterContext(toss_fixture(root))
            owner = new_test_user(root, login='inference_owner_' + suffix, groups='agentic_smb.group_smb_manager')
            worker = new_test_user(root, login='inference_worker_' + suffix, groups='agentic_smb.group_smb_operations_worker')
            user_ids, partner_ids = [owner.id, worker.id], [owner.partner_id.id, worker.partner_id.id]
            store = root['smb.store'].with_user(owner).create({'name': suffix, 'member_ids': [Command.link(worker.id)]})
            store_id, company_id, worker_id = store.id, store.company_id.id, worker.id
            connection = root['smb.provider.connection'].with_user(owner)._new(
                store, 'Inference race unit fixture', '420000000001', 'mock_contract', 'local:mock-contract', str(uuid4()))
            connection = connection.with_user(worker)
            connection._ingest(envelope(), str(uuid4()))
            run = connection._start_run({'fixture': 'Concurrency only; no model called'}, str(uuid4()), execution_kind='stub')
            run_id = run.id

        def cleanup():
            with registry.cursor() as cr:
                for table in ('smb_control_request', 'smb_control_event', 'smb_operations_call', 'smb_operations_run',
                              'smb_operations_incident', 'smb_provider_payment'):
                    cr.execute(SQL('DELETE FROM %s WHERE store_id=%s', SQL.identifier(table), store_id))
                cr.execute('UPDATE smb_provider_connection SET latest_sync_id=NULL WHERE store_id=%s', [store_id])
                for table in ('smb_provider_sync', 'smb_provider_connection'):
                    cr.execute(SQL('DELETE FROM %s WHERE store_id=%s', SQL.identifier(table), store_id))
                cr.execute('DELETE FROM smb_store_user_rel WHERE store_id=%s', [store_id])
                cr.execute('DELETE FROM smb_store WHERE id=%s', [store_id])
                root = api.Environment(cr, SUPERUSER_ID, {})
                root['res.users'].browse(user_ids).unlink()
                root['res.partner'].browse(partner_ids).unlink()
        self.addCleanup(cleanup)
        context = {'allowed_company_ids': [company_id]}
        first_key, second_key = str(uuid4()), str(uuid4())
        with registry.cursor() as first_cr, registry.cursor() as second_cr:
            first_env = api.Environment(first_cr, worker_id, context)
            second_env = api.Environment(second_cr, worker_id, context)
            first = first_env['smb.operations.run'].browse(run_id)
            second = second_env['smb.operations.run'].browse(run_id)
            # Populate both snapshots before the first reservation commits.
            self.assertEqual(first._budget()['calls'], 0)
            self.assertEqual(second._budget()['calls'], 0)
            call = first._reserve(first_key)
            first_reference = call.public_id
            self.assertEqual(first._reserve(first_key), call)
            self.assertEqual(first.inference_epoch, 1)
            first_cr.commit()
            attempts = []

            def overlapping_reserve():
                attempts.append(1)
                return second._reserve(second_key)

            with self.assertRaises(ControlError) as caught:
                retrying(overlapping_reserve, second_env, close_on_commit=False)
            self.assertEqual(caught.exception.code, 'model_usage_unresolved')
            self.assertEqual(len(attempts), 2)
        with registry.cursor() as cr:
            env = api.Environment(cr, worker_id, context)
            run = env['smb.operations.run'].browse(run_id)
            self.assertEqual(len(run.call_ids), 1)
            self.assertEqual(run.call_ids.public_id, first_reference)
            self.assertEqual(run.call_ids.status, 'held')
            self.assertEqual(run.inference_epoch, 1)
            run.call_ids._settle(100, 10, 'resp_unit_' + suffix)
            second_call = run._reserve(second_key)
            self.assertEqual(run.inference_epoch, 2)
            self.assertEqual(run._reserve(first_key).public_id, first_reference)
            self.assertEqual(run.inference_epoch, 2)
            self.assertEqual(len(run.call_ids), 2)
            self.assertEqual(second_call.status, 'held')
