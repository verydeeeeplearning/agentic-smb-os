"""The monitor service: one pass watches every enabled monitor of every tenant the control plane lists, under one lease per tenant."""

import json
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import monitor_service as service
import tenant_runtime


class LeaseGone(Exception):
    """Stands in for the error a lease raises when its owner lost it."""


def monitors(*refs):
    return {'monitors': [{'monitor_ref': ref, 'interval_seconds': 1} for ref in refs]}


class WatchTenantTest(unittest.TestCase):
    """What one pass does inside the lease of one tenant."""

    def setUp(self):
        # No test of this class may reach a real runtime store; the one test about the preparation replaces this patch.
        patch.object(service.monitor_worker, 'prepare_runtime').start()
        self.addCleanup(patch.stopall)

    def watch(self, api, *, lease=None, scan=3):
        client, portfolio, lease = Mock(), Mock(), lease or Mock()
        if isinstance(api, Exception):
            client.api.side_effect = api
        else:
            client.api.return_value = api
        with patch.object(service.monitor_worker, 'MonitorClient', return_value=client), \
                patch.object(service.monitor_worker, 'MonitorPortfolioClient', return_value=portfolio), \
                patch.object(service.monitor_worker, 'scan_once', side_effect=scan if isinstance(scan, Exception) else None,
                             return_value=scan) as scanned:
            result = service.watch_tenant({'url': 'http://tenant.test'}, lease)
        return result, client, portfolio, lease, scanned

    def test_every_enabled_monitor_is_looked_at_once_with_the_lease_as_its_ownership_check(self):
        result, client, portfolio, lease, scanned = self.watch(monitors('m1', 'm2'))
        self.assertEqual(client.api.call_args_list, [call('monitors', 'enabled', 'list')])
        self.assertEqual(scanned.call_args_list, [call(client, 'm1', lease, portfolio_client=portfolio),
                                                  call(client, 'm2', lease, portfolio_client=portfolio)])
        self.assertEqual(result, [{'monitor_ref': 'm1', 'status': 'watched'}, {'monitor_ref': 'm2', 'status': 'watched'}])

    def test_the_runtime_store_of_the_tenant_is_prepared_before_the_first_look_and_a_store_that_is_down_ends_the_pass(self):
        order = Mock()
        order.prepare.side_effect = None
        with patch.object(service.monitor_worker, 'prepare_runtime', order.prepare), patch.object(service.monitor_worker, 'MonitorClient') as make, \
                patch.object(service.monitor_worker, 'MonitorPortfolioClient'), patch.object(service.monitor_worker, 'scan_once', order.scan):
            make.return_value.api.return_value = monitors('m1')
            service.watch_tenant({'url': 'http://tenant.test'}, Mock())
        self.assertEqual([item[0] for item in order.mock_calls], ['prepare', 'scan'])
        self.assertEqual(order.prepare.call_args.args, ({'url': 'http://tenant.test'},))
        with patch.object(service.monitor_worker, 'prepare_runtime', side_effect=ZeroDivisionError('down')), \
                patch.object(service.monitor_worker, 'MonitorClient'), patch.object(service.monitor_worker, 'MonitorPortfolioClient'), \
                patch.object(service.monitor_worker, 'scan_once') as scanned:
            with self.assertRaises(ZeroDivisionError):
                service.watch_tenant({}, Mock())
        scanned.assert_not_called()

    def test_a_tenant_without_an_enabled_monitor_has_nothing_to_watch(self):
        result, _, _, lease, scanned = self.watch(monitors())
        self.assertEqual(result, [])
        scanned.assert_not_called()

    def test_the_clients_share_one_log_and_are_built_from_the_settings_of_the_lease(self):
        with patch.object(service.monitor_worker, 'MonitorClient') as make_task_client, \
                patch.object(service.monitor_worker, 'MonitorPortfolioClient') as make_portfolio_client, \
                patch.object(service.monitor_worker, 'scan_once'):
            make_task_client.return_value.api.return_value = monitors('m1')
            service.watch_tenant({'url': 'http://tenant.test'}, Mock())
        self.assertEqual(make_task_client.call_args.args[0], {'url': 'http://tenant.test'})
        self.assertEqual(make_portfolio_client.call_args.args[0], {'url': 'http://tenant.test'})
        self.assertIs(make_task_client.call_args.args[1], make_portfolio_client.call_args.args[1])

    def test_the_lease_is_checked_before_each_monitor_and_a_lost_lease_ends_the_pass(self):
        lease = Mock()
        lease.execute.side_effect = [None, LeaseGone('no longer served')]
        with self.assertRaises(LeaseGone):
            self.watch(monitors('m1', 'm2', 'm3'), lease=lease)
        self.assertEqual(lease.execute.call_args_list, [call('SELECT 1'), call('SELECT 1')])

    def test_a_lease_lost_before_the_first_monitor_scans_nothing(self):
        lease = Mock()
        lease.execute.side_effect = LeaseGone('no longer served')
        scanned = Mock()
        with patch.object(service.monitor_worker, 'scan_once', scanned), patch.object(service.monitor_worker, 'MonitorClient') as make, \
                patch.object(service.monitor_worker, 'MonitorPortfolioClient'):
            make.return_value.api.return_value = monitors('m1')
            with self.assertRaises(LeaseGone):
                service.watch_tenant({}, lease)
        scanned.assert_not_called()

    def test_a_list_the_customer_database_refuses_is_reported_by_its_code_and_scans_nothing(self):
        result, client, _, _, scanned = self.watch(RuntimeError('role_forbidden'))
        self.assertEqual(result, [{'status': 'list_unavailable', 'code': 'role_forbidden'}])
        scanned.assert_not_called()
        self.assertEqual(client.log.call_args.args[0], 'monitor.list_unavailable')
        self.assertEqual(client.log.call_args.kwargs, {'code': 'role_forbidden'})

    def test_a_list_that_cannot_be_delivered_is_reported_as_a_transport_error_without_the_error_text(self):
        result, client, _, _, scanned = self.watch(service.monitor_worker.requests.ConnectionError('http://secret-host.test/refused'))
        self.assertEqual(result, [{'status': 'list_unavailable', 'code': 'transport_error'}])
        scanned.assert_not_called()
        self.assertEqual(client.log.call_args.kwargs, {'code': 'transport_error'})

    def test_an_unexpected_error_of_a_scan_ends_the_pass_of_the_tenant_instead_of_hiding_it(self):
        with self.assertRaises(ZeroDivisionError):
            self.watch(monitors('m1', 'm2'), scan=ZeroDivisionError('bug'))


class EntryPointTest(unittest.TestCase):
    """One pass for one tenant takes the lease of the monitors workload with the role the monitor runs as."""

    def served(self, **options):
        @contextmanager
        def serving(given, **keywords):
            self.keywords = keywords
            yield None if options.get('taken') else tenant_runtime.Served(dict(given, url='http://tenant.test'), options.get('lease'))
        return serving

    def test_one_pass_serves_the_tenant_under_the_monitors_workload(self):
        seen = []
        with patch.object(tenant_runtime, 'serving', self.served(lease='the lease')), \
                patch.object(service, 'watch_tenant', lambda settings, lease: seen.append((settings['url'], lease)) or [{'monitor_ref': 'm1', 'status': 'watched'}]):
            result = service.serve({'assignment': {'tenant_id': 'cafe1'}})
        self.assertEqual((self.keywords['workload'], tuple(self.keywords['roles'])), ('monitors', ('replenishment_worker',)))
        self.assertEqual((self.keywords['lock_key'], self.keywords['interrupt_on_loss'], self.keywords['plane']), ('smb-os:monitors', True, None))
        self.assertEqual(seen, [('http://tenant.test', 'the lease')])
        self.assertEqual(result, {'status': 'served', 'monitors': [{'monitor_ref': 'm1', 'status': 'watched'}]})

    def test_a_tenant_another_service_already_serves_is_left_alone(self):
        with patch.object(tenant_runtime, 'serving', self.served(taken=True)), patch.object(service, 'watch_tenant') as watch:
            result = service.serve({'assignment': {'tenant_id': 'cafe1'}})
        watch.assert_not_called()
        self.assertEqual(result, {'status': 'already_served', 'monitors': []})

    def test_the_roles_and_the_plane_come_from_the_assignment_of_a_cell(self):
        plane = object()
        with patch.object(tenant_runtime, 'serving', self.served()), patch.object(service, 'watch_tenant', lambda settings, lease: []):
            service.serve({'assignment': {'tenant_id': 'cafe1'}}, roles=('replenishment_worker',), plane=plane, interrupt_on_loss=False)
        self.assertEqual((self.keywords['plane'] is plane, self.keywords['interrupt_on_loss']), (True, False))

    def test_the_outcome_of_a_pass_is_printed_as_one_json_line(self):
        line = service.report({'status': 'served', 'monitors': [{'monitor_ref': 'm1', 'status': 'watched'}]})
        self.assertEqual(json.loads(line), {'status': 'served', 'monitors': [{'monitor_ref': 'm1', 'status': 'watched'}]})
        self.assertNotIn('\n', line)


class CellTest(unittest.TestCase):
    """One service for a whole cell: every tenant the control plane lists gets one pass, under its own lease."""

    class Plane:
        def __init__(self, *assignments):
            self.monitor_assignments = SimpleNamespace(execute=lambda: assignments)

    def assignment(self, tenant_id):
        return SimpleNamespace(tenant_id=tenant_id, workload='monitors', roles=('replenishment_worker',))

    def test_every_listed_tenant_gets_one_pass_with_the_roles_it_was_listed_with(self):
        plane, seen = self.Plane(self.assignment('cafe1'), self.assignment('shop2')), []

        def serve(settings, **options):
            seen.append((settings['assignment'], options['roles'], options['plane'] is plane, options['interrupt_on_loss']))
            return {'status': 'served', 'monitors': [{'monitor_ref': 'm1', 'status': 'watched'}]}
        with patch.object(service, 'serve', serve):
            result = service.serve_cell({'cell': {'control_plane': {'pg_port': 54329}}}, plane=plane)
        self.assertEqual(seen, [({'tenant_id': 'cafe1', 'control_plane': {'pg_port': 54329}}, ('replenishment_worker',), True, False),
                                ({'tenant_id': 'shop2', 'control_plane': {'pg_port': 54329}}, ('replenishment_worker',), True, False)])
        self.assertEqual(result, {'status': 'served', 'tenants': [
            {'tenant_id': 'cafe1', 'status': 'served', 'monitors': [{'monitor_ref': 'm1', 'status': 'watched'}]},
            {'tenant_id': 'shop2', 'status': 'served', 'monitors': [{'monitor_ref': 'm1', 'status': 'watched'}]}]})

    def test_a_tenant_whose_pass_fails_is_reported_and_does_not_stop_the_next_tenant(self):
        plane = self.Plane(self.assignment('cafe1'), self.assignment('shop2'))

        def serve(settings, **options):
            if settings['assignment']['tenant_id'] == 'cafe1':
                raise RuntimeError('tenant database unreachable')
            return {'status': 'served', 'monitors': []}
        with patch.object(service, 'serve', serve):
            result = service.serve_cell({'cell': {}}, plane=plane)
        self.assertEqual(result['tenants'], [{'tenant_id': 'cafe1', 'status': 'error', 'error': 'tenant database unreachable', 'monitors': []},
                                             {'tenant_id': 'shop2', 'status': 'served', 'monitors': []}])

    def test_a_cell_without_replenishment_has_nothing_to_serve(self):
        self.assertEqual(service.serve_cell({'cell': {}}, plane=self.Plane()), {'status': 'served', 'tenants': []})

    def test_the_settings_of_the_cell_that_are_not_about_the_cell_reach_every_tenant(self):
        plane, seen = self.Plane(self.assignment('cafe1')), []
        with patch.object(service, 'serve', lambda settings, **options: seen.append(settings) or {'status': 'served', 'monitors': []}):
            service.serve_cell({'cell': {}, 'mock_providers': {'toss_place': {'port': 18877}}}, plane=plane)
        self.assertEqual(seen, [{'mock_providers': {'toss_place': {'port': 18877}}, 'assignment': {'tenant_id': 'cafe1', 'control_plane': {}}}])


class MainTest(unittest.TestCase):
    """The loop around the passes."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.config = Path(folder.name, 'worker-config.json')
        self.config.write_text(json.dumps({'cell': {'control_plane': {}}}), encoding='utf-8')

    def run_main(self, *argv, one_pass=None, stop_after=None):
        printed, slept = [], []

        def sleep(seconds):
            slept.append(seconds)
            if stop_after is not None and len(slept) >= stop_after:
                raise KeyboardInterrupt
        pass_result = {'status': 'served', 'tenants': []}
        with patch('sys.argv', ['monitor_service.py', '--config', str(self.config), *argv]), \
                patch.object(service, 'serve_cell', one_pass or (lambda settings: pass_result)),                 patch.object(service, 'serve', one_pass or (lambda settings: pass_result)), \
                patch.object(tenant_runtime.time, 'sleep', sleep), patch('builtins.print', lambda *args, **kwargs: printed.append(args[0])):
            try:
                service.main()
            except KeyboardInterrupt:
                pass
        return printed, slept

    def test_once_makes_one_pass_prints_it_and_stops(self):
        printed, slept = self.run_main('--once')
        self.assertEqual([json.loads(line) for line in printed], [{'status': 'served', 'tenants': []}])
        self.assertEqual(slept, [])

    def test_without_once_the_passes_follow_each_other_after_the_interval(self):
        printed, slept = self.run_main('--interval', '20', stop_after=3)
        self.assertEqual((len(printed), slept), (3, [20, 20, 20]))

    def test_the_default_interval_is_10_seconds_and_none_is_shorter_than_5(self):
        self.assertEqual(self.run_main(stop_after=1)[1], [10])
        self.assertEqual(self.run_main('--interval', '1', stop_after=1)[1], [5])

    def test_a_stop_signal_ends_the_service_the_way_an_interrupt_does_so_that_the_lease_is_given_back(self):
        handlers = {}
        with patch('sys.argv', ['monitor_service.py', '--config', str(self.config), '--once']), patch.object(service, 'serve_cell', lambda settings: {}),                 patch.object(service.signal, 'signal', lambda number, handler: handlers.update({number: handler})), patch('builtins.print'):
            service.main()
        with self.assertRaises(SystemExit) as stopped:
            handlers[service.signal.SIGTERM](service.signal.SIGTERM, None)
        self.assertEqual(stopped.exception.code, 0)

    def test_a_settings_file_that_names_one_tenant_is_served_as_that_tenant(self):
        self.config.write_text(json.dumps({'assignment': {'tenant_id': 'cafe1'}}), encoding='utf-8')
        seen = []
        printed, _ = self.run_main('--once', one_pass=lambda settings: seen.append(settings) or {'status': 'served', 'monitors': []})
        self.assertEqual(seen, [{'assignment': {'tenant_id': 'cafe1'}}])
        self.assertEqual(json.loads(printed[0]), {'status': 'served', 'monitors': []})


if __name__ == '__main__':
    unittest.main()
