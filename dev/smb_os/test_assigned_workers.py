"""The workers in assigned mode: they take everything about the tenant from the control plane and never from the local files.

The control plane is the saas in-memory fakes. Legacy mode is covered by the existing worker tests, which are unchanged."""

import json
import re
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import i3_worker
import i4a_worker
import i7_worker
import monitor_worker
import replenishment_worker
import tenant_runtime

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from saas.application.dtos import AcquireLeaseRequest, ProvisionTenantRequest, TenantRequest  # noqa: E402
from saas.application.errors import LeaseUnavailableError  # noqa: E402
from saas.domain.errors import InvalidTenantStateError  # noqa: E402
from saas.domain.service_role import ServiceRole  # noqa: E402
from saas.tests.fakes import ROLES, World  # noqa: E402
from saas.tests.wiring import (GATEWAY_URL, acquire_lease, assign_worker, provision_tenant, release_lease,  # noqa: E402
                               renew_lease, suspend_tenant)

MONITOR = '12345678-1234-5678-1234-567812345678'
ASSIGNED = {'assignment': {'tenant_id': 'cafe1'}}
REPLENISHMENT_ROLE = ServiceRole('replenishment_worker', ('agentic_smb_replenishment.group_replenishment_worker',), 'smb_replenishment')
OPERATIONS_ROLE = ServiceRole('operations_worker', ('agentic_smb.group_smb_operations_worker',), 'smb_operations')


def tenant_world():
    """A starter tenant that, like one with the replenishment module, has a replenishment_worker service account."""
    w = World()
    provision_tenant(w, roles=ROLES + (REPLENISHMENT_ROLE, OPERATIONS_ROLE)).execute(ProvisionTenantRequest('req-1', 'cafe1', 'starter'))
    return w


def plane_for(world):
    return types.SimpleNamespace(assign_worker=assign_worker(world), renew_lease=renew_lease(world), release_lease=release_lease(world))


class AssignedMonitorTest(unittest.TestCase):
    def setUp(self):
        self.w = tenant_world()
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.config = Path(self.directory.name, 'monitor.json')
        self.config.write_text(json.dumps(ASSIGNED), encoding='utf-8')

    def run_main(self, run_monitor=None):
        with patch.object(tenant_runtime, '_control_plane', return_value=plane_for(self.w)), \
                patch.object(monitor_worker, 'DIRECTORY', Path(self.directory.name)), \
                patch.object(monitor_worker, 'run_monitor', side_effect=run_monitor) as run, \
                patch.object(monitor_worker, 'prepare_runtime') as self.prepare, \
                patch.object(monitor_worker, 'RotatingFileHandler'), patch.object(monitor_worker.logging, 'getLogger'), \
                patch('sys.argv', ['monitor_worker.py', '--monitor', MONITOR, '--config', str(self.config)]), \
                patch('builtins.print') as printed:
            monitor_worker.main()
        return run, printed

    def test_the_monitor_serves_the_tenant_it_was_assigned_with_that_tenants_address_and_keys(self):
        seen = {}

        def during(client, reference, lock, **options):
            seen.update(settings=client.settings, portfolio=options['portfolio_client'].settings, lock=lock, reference=reference)
            try:
                acquire_lease(self.w).execute(AcquireLeaseRequest('cafe1', 'monitor:' + MONITOR, 'another-worker', 60))
            except LeaseUnavailableError:
                seen['exclusive'] = True

        self.run_main(during)
        self.assertEqual(seen['reference'], MONITOR)
        self.assertEqual(seen['settings']['url'], 'http://cafe1.localhost:8069')
        self.assertEqual(seen['settings']['replenishment_worker_key'], self.w.secrets.get('cafe1', 'service/replenishment_worker').reveal())
        self.assertEqual(seen['portfolio'], seen['settings'])
        self.assertIsInstance(seen['lock'], tenant_runtime.LeaseSession)
        self.assertTrue(seen['exclusive'], 'no other worker may serve the same monitor while this one runs')
        # The checkpoint tables are made in the private store of this tenant, with the address its assignment carries.
        self.assertEqual(self.prepare.call_args.args[0]['runtime_dsn'], self.w.secrets.get('cafe1', 'runtime_dsn').reveal())

    def test_the_worker_has_no_key_for_a_role_it_did_not_ask_for(self):
        seen = {}
        self.run_main(lambda client, *args, **options: seen.update(settings=client.settings))
        self.assertNotIn('worker_key', seen['settings'])  # control_worker belongs to other workers
        self.assertNotIn('executor_key', seen['settings'])

    def test_the_lease_is_given_back_when_the_monitor_stops(self):
        self.run_main()
        self.assertEqual(acquire_lease(self.w).execute(AcquireLeaseRequest('cafe1', 'monitor:' + MONITOR, 'next-worker', 60)).epoch, 2)

    def test_a_second_monitor_for_the_same_workload_exits_without_scanning(self):
        acquire_lease(self.w).execute(AcquireLeaseRequest('cafe1', 'monitor:' + MONITOR, 'first-worker', 60))
        run, printed = self.run_main()
        run.assert_not_called()
        self.prepare.assert_not_called()
        self.assertIn('already_running', printed.call_args.args[0])

    def test_a_suspended_tenant_cannot_be_served(self):
        suspend_tenant(self.w).execute(TenantRequest('cafe1'))
        with self.assertRaises(InvalidTenantStateError):
            self.run_main()

    def test_a_tenant_suspended_while_the_monitor_runs_stops_it_at_the_next_ownership_check(self):
        outcome = {}

        def during(client, reference, lock, **options):
            lock.execute('SELECT 1')
            suspend_tenant(self.w).execute(TenantRequest('cafe1'))
            lock.beat()
            try:
                lock.execute('SELECT 1')
            except Exception as error:  # the real loop lets this propagate and the worker exits
                outcome['error'] = type(error).__name__

        self.run_main(during)
        self.assertEqual(outcome['error'], 'LeaseLostError')


class AssignedModelAndStoreTest(unittest.TestCase):
    def setUp(self):
        self.w = tenant_world()
        plane = plane_for(self.w)
        with patch.object(tenant_runtime, '_control_plane', return_value=plane):
            context = tenant_runtime.serving(ASSIGNED, address_message='refused', workload='monitor:m1', roles=('replenishment_worker',),
                                             heartbeat=False)
            self.served = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)
        self.settings = self.served.settings
        self.profile = {'model': 'gpt-6-luna', 'max_output_tokens': 300}

    def test_the_replenishment_model_talks_to_the_gateway_with_the_tenants_token(self):
        with patch.object(replenishment_worker, 'ChatOpenAI') as chat, \
                patch.object(replenishment_worker, 'load_model_key', side_effect=AssertionError('the provider key file must not be read')):
            replenishment_worker.configured_model(self.profile, self.settings)
        options = chat.call_args.kwargs
        self.assertEqual((options['api_key'], options['base_url'], options['model']),
                         (self.w.secrets.get('cafe1', 'gateway_token').reveal(), GATEWAY_URL + '/v1', 'gpt-6-luna'))

    def test_the_authoring_model_talks_to_the_gateway_with_the_tenants_token(self):
        with patch.object(i4a_worker, 'ChatOpenAI') as chat, \
                patch.object(i4a_worker, 'load_model_key', side_effect=AssertionError('the provider key file must not be read')):
            i4a_worker.authoring_model({'execution_kind': 'real', 'profile': self.profile}, self.settings)
        self.assertEqual(chat.call_args.kwargs['base_url'], GATEWAY_URL + '/v1')

    def test_without_an_assignment_the_model_still_uses_the_local_key_file_and_no_gateway(self):
        with patch.object(replenishment_worker, 'ChatOpenAI') as chat, patch.object(replenishment_worker, 'load_model_key', return_value='file-key'):
            replenishment_worker.configured_model(self.profile)
        self.assertEqual(chat.call_args.kwargs['api_key'], 'file-key')
        self.assertNotIn('base_url', chat.call_args.kwargs)

    def test_recovery_reads_the_checkpoints_of_the_assigned_tenant_only(self):
        run = {'run_ref': 'r', 'task_ref': 't', 'thread_ref': 'thread', 'effect_receipt': None, 'budget': {'unresolved_calls': 0}, 'result': None}
        client = Mock()
        client.settings = self.settings
        with patch.object(replenishment_worker.psycopg, 'connect') as connect, patch.object(replenishment_worker, 'PostgresSaver') as saver:
            saver.return_value.get_tuple.return_value = None
            self.assertFalse(replenishment_worker.recover(client, run))
        self.assertEqual(connect.call_args.args[0], self.w.secrets.get('cafe1', 'runtime_dsn').reveal())
        self.assertNotIn('smb_os_runtime_dev', connect.call_args.args[0].split('@')[0])  # not the shared local login

    def test_the_address_check_of_authoring_accepts_an_assignment_and_still_refuses_other_local_servers(self):
        self.assertTrue(tenant_runtime.address_allowed(self.settings))
        self.assertTrue(tenant_runtime.address_allowed({'url': 'http://127.0.0.1:8069'}))
        self.assertFalse(tenant_runtime.address_allowed({'url': 'https://erp.example.com'}))


class AssignedEntryPointsTest(unittest.TestCase):
    """The one-shot workers: each one's main() takes its lease first and hands the resolved settings to its real work."""

    # (module, inner function, argv, workload the lease is taken for, settings key of the role it asked for)
    CASES = (
        (i3_worker, 'run_goal', ['--goal', 'aaaa1111-0000-0000-0000-000000000001'], 'goal:aaaa1111-0000-0000-0000-000000000001', 'worker_key'),
        (i7_worker, 'run_connection', ['--connection', 'bbbb2222-0000-0000-0000-000000000002', '--key', 'k'],
         'operations:bbbb2222-0000-0000-0000-000000000002', 'operations_worker_key'),
        (i4a_worker, 'run_request', ['--request', 'cccc3333-0000-0000-0000-000000000003', '--native'],
         'authoring:cccc3333-0000-0000-0000-000000000003', 'replenishment_worker_key'),
        (replenishment_worker, 'run_task', ['--task', 'dddd4444-0000-0000-0000-000000000004'],
         'replenishment:dddd4444-0000-0000-0000-000000000004', 'replenishment_worker_key'),
    )

    def setUp(self):
        self.w = tenant_world()
        self.prepare = patch.object(replenishment_worker, 'prepare_runtime').start()  # no worker here reaches for a real store
        self.addCleanup(patch.stopall)

    def main_of(self, module, function, argv):
        with patch.object(tenant_runtime, '_control_plane', return_value=plane_for(self.w)),                 patch.object(module.Path, 'read_text', return_value=json.dumps(ASSIGNED)),                 patch.object(module, function) as inner, patch('sys.argv', [module.__name__ + '.py', *argv]),                 patch('builtins.print') as printed:
            module.main()
        return inner, printed

    def test_each_worker_does_its_work_with_the_settings_of_the_tenant_it_was_assigned(self):
        for module, function, argv, workload, key in self.CASES:
            with self.subTest(worker=module.__name__):
                seen = {}
                with patch.object(module, function, side_effect=lambda args, settings: seen.update(
                        settings=settings, held=next(item for item in self.w.leases.list_all() if item.workload == workload))):
                    with patch.object(tenant_runtime, '_control_plane', return_value=plane_for(self.w)),                             patch.object(module.Path, 'read_text', return_value=json.dumps(ASSIGNED)),                             patch('sys.argv', [module.__name__ + '.py', *argv]), patch('builtins.print'):
                        module.main()
                self.assertEqual(seen['settings']['url'], 'http://cafe1.localhost:8069')
                self.assertIn(key, seen['settings'])
                self.assertEqual(seen['held'].workload, workload)
                self.assertTrue(seen['held'].is_active(self.w.clock.now()))

    def test_the_task_worker_makes_the_checkpoint_tables_in_the_private_store_of_its_tenant_before_it_runs(self):
        module, function, argv, _workload, _key = next(case for case in self.CASES if case[0] is replenishment_worker)
        steps = []
        self.prepare.side_effect = lambda settings: steps.append(('prepare', settings['runtime_dsn']))
        with patch.object(replenishment_worker, function, side_effect=lambda args, settings: steps.append(('run', settings['runtime_dsn']))):
            with patch.object(tenant_runtime, '_control_plane', return_value=plane_for(self.w)),                     patch.object(module.Path, 'read_text', return_value=json.dumps(ASSIGNED)), patch('sys.argv', ['worker'] + argv):
                module.main()
        dsn = self.w.secrets.get('cafe1', 'runtime_dsn').reveal()
        self.assertEqual(steps, [('prepare', dsn), ('run', dsn)])

    def test_each_worker_gives_its_lease_back_when_its_work_ends(self):
        for module, function, argv, workload, _key in self.CASES:
            with self.subTest(worker=module.__name__):
                self.main_of(module, function, argv)
                lease = next(item for item in self.w.leases.list_all() if item.workload == workload)
                self.assertFalse(lease.is_active(self.w.clock.now()))

    def test_a_second_worker_for_the_same_run_does_nothing(self):
        for module, function, argv, workload, _key in self.CASES:
            with self.subTest(worker=module.__name__):
                acquire_lease(self.w).execute(AcquireLeaseRequest('cafe1', workload, 'first-worker', 60))
                inner, printed = self.main_of(module, function, argv)
                inner.assert_not_called()
                self.assertIn('already_running', printed.call_args.args[0])

    def test_a_suspended_tenant_gets_no_worker(self):
        suspend_tenant(self.w).execute(TenantRequest('cafe1'))
        for module, function, argv, _workload, _key in self.CASES:
            with self.subTest(worker=module.__name__):
                with self.assertRaises(InvalidTenantStateError):
                    self.main_of(module, function, argv)


class NoWorkerBypassesTheAssignmentTest(unittest.TestCase):
    """A static guard: every worker reaches the runtime store and the model only through tenant_runtime."""

    WORKERS = ('i3_worker', 'i4a_worker', 'i7_worker', 'replenishment_worker', 'portfolio_worker', 'inventory_graph_worker',
               'monitor_worker', 'studio_worker')

    def source(self, name):
        return (Path(__file__).parent / (name + '.py')).read_text(encoding='utf-8')

    def test_no_worker_connects_to_the_shared_runtime_database_directly(self):
        for name in self.WORKERS:
            with self.subTest(worker=name):
                for line in self.source(name).splitlines():
                    if re.search(r'\b(connect|from_conn_string)\(\s*RUNTIME_DSN', line):
                        self.fail(f'{name} connects with the shared RUNTIME_DSN: {line.strip()}')

    def test_no_worker_hands_the_local_provider_key_to_a_model(self):
        for name in self.WORKERS:
            with self.subTest(worker=name):
                self.assertNotIn('api_key=load_model_key()', self.source(name))

    def test_no_worker_checks_the_address_against_the_local_server_on_its_own(self):
        for name in self.WORKERS:
            with self.subTest(worker=name):
                self.assertNotRegex(self.source(name), r"\['url'\]\s*!=\s*'http://127\.0\.0\.1:8069'")


if __name__ == '__main__':
    unittest.main()
