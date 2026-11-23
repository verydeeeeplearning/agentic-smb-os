from datetime import timedelta
from uuid import uuid4

from odoo import Command, SUPERUSER_ID, api
from odoo.http.retrying import retrying
from odoo.modules.registry import Registry
from odoo.tests import new_test_user, tagged
from odoo.tests.common import BaseCase, get_db_name
from odoo.tools import SQL, mute_logger

from odoo.addons.agentic_smb.models.control_record import ControlError, now


@tagged('-at_install', 'post_install')
class TestControlConcurrency(BaseCase):
    @mute_logger('odoo.sql_db')
    def test_real_overlapping_prepares_and_shared_budget_retry(self):
        registry = Registry(get_db_name())
        suffix = uuid4().hex
        with registry.cursor() as cr:
            env = api.Environment(cr, SUPERUSER_ID, {})
            manager = new_test_user(env, login='race_owner_' + suffix, groups='agentic_smb.group_smb_manager')
            worker = new_test_user(env, login='race_worker_' + suffix, groups='agentic_smb.group_smb_worker')
            users, partners = [manager.id, worker.id], [manager.partner_id.id, worker.partner_id.id]
            store = env['smb.store'].with_user(manager).create({'name': suffix, 'member_ids': [Command.link(worker.id)]})
            store_id, company_id, worker_id = store.id, store.company_id.id, worker.id
            manager_env = env['smb.goal'].with_user(manager).env
            setup = manager_env['smb.agent.deployment']._setup(store, suffix, '50000', str(uuid4()))
            deployment = manager_env['smb.agent.deployment'].search([('public_id', '=', setup['deployment_ref'])])
            delegation = manager_env['smb.delegation'].search([('public_id', '=', setup['delegation_ref'])])
            goals = [manager_env['smb.goal']._start(deployment, delegation, suffix + str(i), amount,
                                                  now(manager_env) + timedelta(hours=1), str(uuid4()))
                     for i, amount in enumerate(('10000', '30000', '30000'))]
            goal_ids = [goal.id for goal in goals]
            leases = [goal.with_user(worker)._claim(str(uuid4()), 120) for goal in goals]
            budget_id = goals[0].budget_id.id

        def cleanup():
            with registry.cursor() as cr:
                for table in ('smb_control_request', 'smb_control_event', 'smb_operation_evidence',
                              'smb_operation_reservation', 'smb_operation', 'smb_goal'):
                    cr.execute(SQL('DELETE FROM %s WHERE store_id=%s', SQL.identifier(table), store_id))
                cr.execute('UPDATE smb_agent_deployment SET active_snapshot_id=NULL WHERE store_id=%s', [store_id])
                for table in ('smb_agent_deployment_snapshot', 'smb_agent_deployment', 'smb_delegation', 'smb_budget_account', 'smb_agent_version'):
                    cr.execute(SQL('DELETE FROM %s WHERE store_id=%s', SQL.identifier(table), store_id))
                cr.execute('DELETE FROM smb_store_user_rel WHERE store_id=%s', [store_id])
                cr.execute('DELETE FROM smb_store WHERE id=%s', [store_id])
                env = api.Environment(cr, SUPERUSER_ID, {})
                env['res.users'].browse(users).unlink()
                env['res.partner'].browse(partners).unlink()
        self.addCleanup(cleanup)
        context = {'allowed_company_ids': [company_id]}
        with registry.cursor() as first_cr, registry.cursor() as second_cr:
            first_env = api.Environment(first_cr, worker_id, context)
            second_env = api.Environment(second_cr, worker_id, context)
            first, second = first_env['smb.goal'].browse(goal_ids[0]), second_env['smb.goal'].browse(goal_ids[0])
            first._as_payload()
            second._as_payload()
            op = first._prepare(leases[0]['lease_epoch'], leases[0]['lease_token'], 1, str(uuid4()))
            first_reference = op.public_id
            first_cr.commit()
            attempts = []

            def duplicate_attempt():
                attempts.append(1)
                return second._prepare(leases[0]['lease_epoch'], leases[0]['lease_token'], 1, str(uuid4())).public_id
            reference = retrying(duplicate_attempt, second_env, close_on_commit=False)
            self.assertEqual(reference, first_reference)
            self.assertEqual(len(attempts), 2)
        with registry.cursor() as first_cr, registry.cursor() as second_cr:
            first_env = api.Environment(first_cr, worker_id, context)
            second_env = api.Environment(second_cr, worker_id, context)
            first, second = first_env['smb.goal'].browse(goal_ids[1]), second_env['smb.goal'].browse(goal_ids[2])
            first._as_payload()
            second._as_payload()
            first._prepare(leases[1]['lease_epoch'], leases[1]['lease_token'], 1, str(uuid4()))
            first_cr.commit()
            attempts = []

            def budget_attempt():
                attempts.append(1)
                return second._prepare(leases[2]['lease_epoch'], leases[2]['lease_token'], 1, str(uuid4()))
            with self.assertRaises(ControlError) as captured:
                retrying(budget_attempt, second_env, close_on_commit=False)
            self.assertEqual(captured.exception.code, 'budget_exhausted')
            self.assertEqual(len(attempts), 2)
        with registry.cursor() as cr:
            env = api.Environment(cr, worker_id, context)
            self.assertEqual(env['smb.budget.account'].browse(budget_id).reserved_minor, '40000')
            self.assertEqual(env['smb.operation'].search_count([('store_id', '=', store_id)]), 2)
            self.assertEqual(env['smb.operation.reservation'].search_count([('store_id', '=', store_id)]), 2)
