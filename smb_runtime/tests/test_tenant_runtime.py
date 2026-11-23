"""Where a worker gets its tenant from: the legacy local files, or an assignment from the SaaS control plane.

The control plane is replaced by the saas in-memory fakes, so these tests need no database and no Odoo."""

import json
import time
import types
import unittest
from datetime import timedelta
from pathlib import Path
import sys
from unittest.mock import patch

import requests

from smb_runtime import tenant_runtime

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from saas.application.dtos import AcquireLeaseRequest, ProvisionTenantRequest, TenantRequest  # noqa: E402
from saas.domain.errors import LeaseLostError  # noqa: E402
from saas.domain.secret import Secret  # noqa: E402
from saas.domain.service_role import ServiceRole  # noqa: E402
from saas.tests.fakes import ROLES, World  # noqa: E402
from saas.tests.wiring import (acquire_lease, assign_worker, provision_tenant, release_lease, renew_lease,  # noqa: E402
                               suspend_tenant)

LEGACY = {'url': 'http://127.0.0.1:8069', 'worker_key': 'legacy-worker-key', 'replenishment_worker_key': 'legacy-rep-key'}
ASSIGNED = {'assignment': {'tenant_id': 'cafe1'}, 'unrelated': 'kept'}


def plane_for(world):
    return types.SimpleNamespace(assign_worker=assign_worker(world), renew_lease=renew_lease(world), release_lease=release_lease(world))


def active_world():
    w = World()
    provision_tenant(w).execute(ProvisionTenantRequest('req-1', 'cafe1', 'starter'))
    return w


class FakeMonotonic:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


class LegacyModeTest(unittest.TestCase):
    def test_a_settings_file_without_an_assignment_is_the_legacy_local_setup(self):
        self.assertFalse(tenant_runtime.is_assigned(LEGACY))
        self.assertTrue(tenant_runtime.is_assigned(ASSIGNED))

    def test_the_legacy_address_check_is_unchanged(self):
        tenant_runtime.require_address(LEGACY, 'refused')
        for url in ('http://127.0.0.1:8070', 'http://example.com', 'https://127.0.0.1:8069', 'http://localhost:8069'):
            with self.subTest(url=url):
                with self.assertRaisesRegex(SystemExit, 'refused'):
                    tenant_runtime.require_address(dict(LEGACY, url=url), 'refused')

    def test_the_legacy_runtime_store_and_model_key_are_the_ones_the_workers_always_used(self):
        self.assertEqual(tenant_runtime.runtime_dsn(LEGACY), 'postgresql://smb_os@127.0.0.1:54329/smb_os_runtime_dev')
        self.assertEqual(tenant_runtime.model_connection(LEGACY, lambda: 'file-key'), {'api_key': 'file-key'})

    def test_serving_without_a_lock_key_hands_the_same_settings_back_and_takes_no_lock(self):
        with tenant_runtime.serving(LEGACY, address_message='refused') as served:
            self.assertEqual((served.settings, served.lock), (LEGACY, None))

    def test_the_settings_keys_follow_the_service_role_names(self):
        self.assertEqual(tenant_runtime.SETTINGS_KEYS, {
            'control_worker': 'worker_key', 'effect_executor': 'executor_key', 'operations_worker': 'operations_worker_key',
            'release_executor': 'release_executor_key', 'replenishment_worker': 'replenishment_worker_key'})


class LocalhostNamesTest(unittest.TestCase):
    """RFC 6761 lets an application resolve *.localhost itself; Windows does not, and a tenant address is <tenant>.localhost."""

    def setUp(self):
        import socket
        self.socket = socket
        original = socket.getaddrinfo
        self.addCleanup(setattr, socket, 'getaddrinfo', original)
        self.calls = []
        socket.getaddrinfo = lambda host, *args, **kwargs: self.calls.append(host) or [(2, 1, 6, '', ('203.0.113.9', 80))]

    def test_any_localhost_name_resolves_to_this_machine_and_other_names_are_untouched(self):
        tenant_runtime.resolve_localhost_names()
        self.socket.getaddrinfo('cafe1.localhost', 8071)
        self.socket.getaddrinfo('CAFE1.LOCALHOST.', 8071)
        self.socket.getaddrinfo('example.com', 443)
        self.socket.getaddrinfo('notlocalhost', 443)
        self.assertEqual(self.calls, ['127.0.0.1', '127.0.0.1', 'example.com', 'notlocalhost'])

    def test_installing_twice_does_not_stack_wrappers(self):
        tenant_runtime.resolve_localhost_names()
        first = self.socket.getaddrinfo
        tenant_runtime.resolve_localhost_names()
        self.assertIs(self.socket.getaddrinfo, first)


class ControlPlaneChoiceTest(unittest.TestCase):
    def test_the_assignment_may_name_the_control_database_and_the_addresses_but_nothing_else(self):
        settings = tenant_runtime.control_plane_settings({'tenant_id': 'cafe1', 'control_plane': {
            'control_database': 'smb_os_ctl_x', 'gateway_url': 'http://127.0.0.1:8191', 'odoo_url_template': 'http://{tenant_id}.localhost:8071'}})
        self.assertEqual((settings.control_database, settings.gateway_url, settings.odoo_url_template),
                         ('smb_os_ctl_x', 'http://127.0.0.1:8191', 'http://{tenant_id}.localhost:8071'))

    def test_the_assignment_may_name_the_cell_the_tenant_is_in(self):
        settings = tenant_runtime.control_plane_settings({'tenant_id': 'cafe1', 'control_plane': {'cell': 'cafe1cell'}})
        self.assertEqual((settings.cell, settings.odoo_url_template), ('cafe1cell', None))  # the address then comes from the cell

    def test_without_a_choice_the_defaults_apply(self):
        from saas.infrastructure.composition import ControlPlaneSettings
        self.assertEqual(tenant_runtime.control_plane_settings({'tenant_id': 'cafe1'}), ControlPlaneSettings())

    def test_a_setting_that_could_redirect_secrets_or_data_is_refused(self):
        for key in ('secrets_dir', 'model_provider_url', 'model_key_file', 'odoo_python', 'data_dir', 'unknown'):
            with self.subTest(key=key):
                with self.assertRaises(SystemExit):
                    tenant_runtime.control_plane_settings({'tenant_id': 'cafe1', 'control_plane': {key: 'x'}})


class ErrorCodeTest(unittest.TestCase):
    """The code a worker logs for a failed call to the server of a tenant."""

    def test_a_code_the_server_gave_is_kept_up_to_100_characters_and_any_other_error_is_only_the_fallback_so_that_no_host_name_is_logged(self):
        self.assertEqual(tenant_runtime.error_code(RuntimeError('role_forbidden')), 'role_forbidden')
        self.assertEqual(tenant_runtime.error_code(RuntimeError('x' * 300)), 'x' * 100)
        self.assertEqual(tenant_runtime.error_code(requests.ConnectionError('http://secret-host.test/refused')), 'transport_error')
        self.assertEqual(tenant_runtime.error_code(ValueError('http://secret-host.test/refused'), 'execution_error'), 'execution_error')


class CellTenantSettingsTest(unittest.TestCase):
    """A settings file that names a whole cell serves every tenant of the cell with the same shared settings."""

    def test_a_tenant_of_a_cell_gets_the_shared_settings_and_the_control_plane_choices_of_the_cell_but_not_the_cell_itself(self):
        cell = {'cell': {'control_plane': {'pg_port': 54329}}, 'mock_providers': {'toss_place': {'port': 18877}}}
        settings = tenant_runtime.cell_tenant_settings(cell, 'cafe1')
        self.assertEqual(settings, {'mock_providers': {'toss_place': {'port': 18877}},
                                    'assignment': {'tenant_id': 'cafe1', 'control_plane': {'pg_port': 54329}}})
        self.assertIn('cell', cell)  # the settings of the cell stay as they were
        self.assertEqual(tenant_runtime.cell_tenant_settings({'cell': {}}, 'shop2'), {'assignment': {'tenant_id': 'shop2', 'control_plane': {}}})
        self.assertEqual(tenant_runtime.cell_tenant_settings({'cell': {'control_plane': None}}, 'shop2')['assignment']['control_plane'], {})


class RunPassesTest(unittest.TestCase):
    """The loop around the passes of a service. Nothing here reads a settings file, opens a log or sleeps."""

    def loop(self, *, stop_after=None, **options):
        printed, slept, passes = [], [], []

        def one_pass(settings):
            passes.append(settings)
            return {'status': 'served', 'tenants': []}

        def sleep(seconds):
            slept.append(seconds)
            if stop_after is not None and len(slept) >= stop_after:
                raise KeyboardInterrupt
        with patch.object(tenant_runtime.time, 'sleep', sleep), patch('builtins.print', lambda *args, **kwargs: printed.append(args[0])):
            try:
                tenant_runtime.run_passes(one_pass, {'cell': {}}, **options)
            except KeyboardInterrupt:
                pass
        return printed, slept, passes

    def test_once_makes_one_pass_prints_its_outcome_as_one_json_line_and_stops_without_waiting(self):
        printed, slept, passes = self.loop(once=True, interval=60)
        self.assertEqual((passes, slept), ([{'cell': {}}], []))
        self.assertEqual([json.loads(line) for line in printed], [{'status': 'served', 'tenants': []}])
        self.assertNotIn('\n', printed[0])

    def test_the_passes_follow_each_other_after_the_interval_and_never_closer_than_the_minimum(self):
        self.assertEqual(tenant_runtime.MIN_INTERVAL_SECONDS, 5)
        printed, slept, passes = self.loop(once=False, interval=20, stop_after=3)
        self.assertEqual((len(printed), len(passes), slept), (3, 3, [20, 20, 20]))
        self.assertEqual(self.loop(once=False, interval=1, stop_after=2)[1], [5, 5])


class StopSignalTest(unittest.TestCase):
    def test_a_stop_signal_ends_the_process_the_way_an_interrupt_does_so_that_the_lease_is_given_back(self):
        handlers = {}
        with patch.object(tenant_runtime.signal, 'signal', lambda number, handler: handlers.update({number: handler})):
            tenant_runtime.stop_on_terminate()
        with self.assertRaises(SystemExit) as stopped:
            handlers[tenant_runtime.signal.SIGTERM](tenant_runtime.signal.SIGTERM, None)
        self.assertEqual(stopped.exception.code, 0)


class AssignedModeTest(unittest.TestCase):
    def setUp(self):
        self.w = active_world()
        self.plane = plane_for(self.w)

    def serve(self, holder='worker-a', roles=('control_worker',), settings=ASSIGNED, **options):
        return tenant_runtime.serving(settings, address_message='refused', lock_key='unused-in-assigned-mode', workload='monitor:m1',
                                      roles=roles, plane=self.plane, holder=holder, heartbeat=False, **options)

    def test_the_settings_are_completed_from_the_assignment_and_nothing_else_is_taken_from_the_file(self):
        with self.serve() as served:
            settings = served.settings
            self.assertEqual(settings['url'], 'http://cafe1.localhost:8069')
            self.assertEqual(settings['worker_key'], self.w.secrets.get('cafe1', 'service/control_worker').reveal())
            self.assertEqual(settings['runtime_dsn'], self.w.secrets.get('cafe1', 'runtime_dsn').reveal())
            self.assertEqual(settings['model_api_key'], self.w.secrets.get('cafe1', 'gateway_token').reveal())
            self.assertEqual(settings['model_base_url'], 'http://127.0.0.1:8090/v1')
            self.assertEqual(settings['unrelated'], 'kept')
            self.assertEqual(settings['assignment'], {'tenant_id': 'cafe1', 'workload': 'monitor:m1', 'epoch': 1})

    def test_a_worker_gets_only_the_keys_of_the_roles_it_asked_for(self):
        w = World()
        provision_tenant(w).execute(ProvisionTenantRequest('req-9', 'cafe2', 'growth'))
        self.plane = plane_for(w)
        self.w = w
        with tenant_runtime.serving({'assignment': {'tenant_id': 'cafe2'}}, address_message='refused', workload='monitor:m1',
                                    roles=('control_worker',), plane=self.plane, holder='worker-a', heartbeat=False) as served:
            self.assertIn('worker_key', served.settings)
            self.assertNotIn('crm_worker_key', served.settings)  # the tenant has that role too; this worker did not ask for it
            self.assertEqual(served.settings['worker_key'], w.secrets.get('cafe2', 'service/control_worker').reveal())

    def collecting_world(self):
        w = World()
        collect = ServiceRole('operations_worker', ('agentic_smb.group_smb_operations_worker',), 'smb_operations')
        provision_tenant(w, roles=ROLES + (collect,)).execute(ProvisionTenantRequest('req-1', 'cafe1', 'starter'))
        w.secrets.put('cafe1', 'connector/toss_place/r_420000000001', Secret(json.dumps({'access_key': 'ACCESS-VALUE', 'secret_key': 'SECRET-VALUE'})))
        self.w, self.plane = w, plane_for(w)

    def test_a_worker_that_collects_gets_the_provider_credentials_of_its_tenant_by_name(self):
        self.collecting_world()
        with self.serve(roles=('control_worker', 'operations_worker')) as served:
            self.assertEqual(served.settings['connector_credentials'],
                             {'connector/toss_place/r_420000000001': {'access_key': 'ACCESS-VALUE', 'secret_key': 'SECRET-VALUE'}})
            self.assertEqual(served.settings['operations_worker_key'], self.w.secrets.get('cafe1', 'service/operations_worker').reveal())

    def test_a_worker_that_does_not_collect_gets_no_provider_credentials(self):
        self.collecting_world()
        with self.serve(roles=('control_worker',)) as served:
            self.assertEqual(served.settings['connector_credentials'], {})

    def test_a_settings_file_cannot_hand_in_provider_credentials_of_its_own(self):
        self.collecting_world()
        settings = dict(ASSIGNED, connector_credentials={'connector/toss_place/r_420000000001': {'access_key': 'FROM-THE-FILE', 'secret_key': 'X'}})
        with self.serve(roles=('control_worker',), settings=settings) as served:
            self.assertEqual(served.settings['connector_credentials'], {})

    def test_the_runtime_store_and_the_model_connection_come_from_the_assignment(self):
        with self.serve() as served:
            self.assertTrue(tenant_runtime.runtime_dsn(served.settings).startswith('postgresql://rt_cafe1:'))
            self.assertEqual(tenant_runtime.model_connection(served.settings, lambda: self.fail('the provider key file must not be read')),
                             {'api_key': served.settings['model_api_key'], 'base_url': 'http://127.0.0.1:8090/v1'})

    def test_the_lease_is_held_while_serving_and_given_back_afterwards(self):
        acquire = acquire_lease(self.w)
        with self.serve():
            with self.assertRaises(Exception):
                acquire.execute(AcquireLeaseRequest('cafe1', 'monitor:m1', 'worker-b', 60))
        self.assertEqual(acquire.execute(AcquireLeaseRequest('cafe1', 'monitor:m1', 'worker-b', 60)).epoch, 2)

    def test_a_second_worker_for_the_same_workload_is_told_it_is_already_running(self):
        with self.serve('worker-a'):
            with self.serve('worker-b') as second:
                self.assertIsNone(second)

    def test_the_lock_answers_select_1_while_the_lease_is_held(self):
        with self.serve() as served:
            self.assertEqual(served.lock.execute('SELECT 1').fetchone(), (1,))

    def test_after_the_tenant_is_suspended_the_worker_finds_out_at_its_next_ownership_check(self):
        with self.serve() as served:
            served.lock.execute('SELECT 1')
            suspend_tenant(self.w).execute(TenantRequest('cafe1'))
            served.lock.beat()  # what the heartbeat does every few seconds
            with self.assertRaises(LeaseLostError):
                served.lock.execute('SELECT 1')

    def test_a_lease_nobody_renewed_is_lost_when_its_time_is_up(self):
        clock = FakeMonotonic()
        with tenant_runtime.serving(ASSIGNED, address_message='refused', workload='monitor:m1', roles=(), plane=self.plane,
                                    holder='worker-a', ttl_seconds=60, heartbeat=False, monotonic=clock) as served:
            clock.now += 59
            served.lock.execute('SELECT 1')
            clock.now += 2
            with self.assertRaises(LeaseLostError):
                served.lock.execute('SELECT 1')

    def test_only_select_1_is_understood(self):
        with self.serve() as served:
            with self.assertRaises(ValueError):
                served.lock.execute('DELETE FROM anything')

    def test_giving_the_lease_back_does_not_fail_when_the_tenant_is_already_gone(self):
        with self.serve() as served:
            suspend_tenant(self.w).execute(TenantRequest('cafe1'))
            served.lock.beat()
        # leaving the block released nothing it still owned and raised nothing

    def test_a_failure_in_the_body_still_gives_the_lease_back(self):
        with self.assertRaises(RuntimeError):
            with self.serve():
                raise RuntimeError('worker crashed')
        self.assertEqual(acquire_lease(self.w).execute(AcquireLeaseRequest('cafe1', 'monitor:m1', 'worker-b', 60)).epoch, 2)

    def test_the_heartbeat_keeps_extending_the_lease_while_the_worker_is_busy(self):
        with tenant_runtime.serving(ASSIGNED, address_message='refused', workload='monitor:m1', roles=(), plane=self.plane,
                                    holder='worker-a', ttl_seconds=5) as served:
            first = self.w.leases.list_all()[0].expires_at
            self.w.clock.advance(seconds=3)
            deadline = time.monotonic() + 6
            while self.w.leases.list_all()[0].expires_at == first and time.monotonic() < deadline:
                time.sleep(0.1)
            self.assertGreater(self.w.leases.list_all()[0].expires_at, first)
            served.lock.execute('SELECT 1')

    def test_a_heartbeat_that_loses_the_lease_makes_the_next_check_fail(self):
        with tenant_runtime.serving(ASSIGNED, address_message='refused', workload='monitor:m1', roles=(), plane=self.plane,
                                    holder='worker-a', ttl_seconds=5) as served:
            suspend_tenant(self.w).execute(TenantRequest('cafe1'))
            deadline = time.monotonic() + 6
            while time.monotonic() < deadline:
                try:
                    served.lock.execute('SELECT 1')
                except LeaseLostError:
                    return
                time.sleep(0.1)
            self.fail('the worker never noticed that its tenant was suspended')

    def test_the_holder_name_is_made_safe_for_a_lease(self):
        self.assertRegex(tenant_runtime.default_holder(), r'^[A-Za-z0-9_:.@-]{1,100}$')

    def test_ttl_constants_stay_within_what_a_lease_allows(self):
        self.assertGreaterEqual(tenant_runtime.DEFAULT_TTL_SECONDS, 5)
        self.assertLessEqual(tenant_runtime.DEFAULT_TTL_SECONDS, 600)
        self.assertEqual(timedelta(seconds=tenant_runtime.DEFAULT_TTL_SECONDS).total_seconds(), tenant_runtime.DEFAULT_TTL_SECONDS)


if __name__ == '__main__':
    unittest.main()
