import logging
import unittest
from unittest.mock import Mock, patch

from smb_runtime import monitor_worker
from smb_runtime import replenishment_worker as runtime
from smb_runtime import tenant_runtime


class MonitorWorkerTests(unittest.TestCase):
    def test_existing_run_is_recovered_before_any_new_execution(self):
        client = Mock()
        client.api.return_value = {'active_run': {'run_ref': 'r', 'effect_receipt': {'action': 'receive'}}, 'status': 'succeeded'}
        with patch.object(runtime, 'recover', return_value=True) as recover, patch.object(runtime, 'execute') as execute:
            monitor_worker.process_task(client, 't')
            recover.assert_called_once_with(client, client.api.return_value['active_run'])
            execute.assert_not_called()

    def test_policy_stopped_after_scan_does_not_start_or_invalidate_pending_work(self):
        client = Mock()
        with patch.object(runtime, 'recover') as recover, patch.object(runtime, 'execute') as execute:
            client.api.return_value = {'active_run': None, 'status': 'waiting', 'ready_for_decision': True,
                                       'policy': {'authorized': False}}
            monitor_worker.process_task(client, 't')
            client.api.return_value['active_run'] = {'run_ref': 'r', 'effect_receipt': None}
            monitor_worker.process_task(client, 't')
            execute.assert_not_called()
            recover.assert_not_called()
            client.api.return_value['active_run']['effect_receipt'] = {'action': 'order'}
            monitor_worker.process_task(client, 't')
            recover.assert_called_once()

    def test_waiting_unchanged_and_healthy_tasks_do_not_call_model(self):
        client = Mock()
        with patch.object(runtime, 'execute') as execute:
            for status in ('waiting', 'succeeded', 'failed', 'cancelled'):
                client.api.return_value = {'active_run': None, 'status': status, 'ready_for_decision': False}
                monitor_worker.process_task(client, 't')
            execute.assert_not_called()
            client.api.return_value = {'active_run': None, 'status': 'active', 'ready_for_decision': True}
            monitor_worker.process_task(client, 't')
            execute.assert_called_once()

    def test_one_look_scans_the_monitor_once_and_returns_the_seconds_the_monitor_asks_for(self):
        client, lock = Mock(), Mock()
        client.api.return_value = {'enabled': True, 'authorized': True, 'interval_seconds': 7, 'task_refs': ['a', 'b']}
        with patch.object(monitor_worker, 'process_task') as process:
            self.assertEqual(monitor_worker.scan_once(client, 'm', lock), 7)
        self.assertEqual([call.args[1] for call in process.call_args_list], ['a', 'b'])
        self.assertEqual(client.api.call_args.args, ('monitors', 'm', 'scan'))
        self.assertEqual(lock.execute.call_count, 3)  # the ownership is checked before the scan and before each task

    def test_one_look_that_the_server_cannot_answer_is_logged_and_asks_for_5_seconds(self):
        for error, code in ((RuntimeError('monitor_worker_required'), 'monitor_worker_required'),
                            (monitor_worker.requests.ConnectionError('refused'), 'transport_error')):
            client = Mock()
            client.api.side_effect = error
            self.assertEqual(monitor_worker.scan_once(client, 'm', Mock()), 5)
            self.assertEqual((client.log.call_args.args[0], client.log.call_args.kwargs['code']), ('monitor.scan_unavailable', code))

    def test_the_loop_waits_for_the_seconds_the_look_returned_and_never_longer_than_the_time_that_is_left(self):
        for left, waited in ((10, 3), (2, 2)):
            with patch.object(monitor_worker, 'scan_once', return_value=3), patch.object(monitor_worker.time, 'sleep') as sleep,                     patch.object(monitor_worker.time, 'monotonic', side_effect=[0, 0, 0, 0, 20]):
                monitor_worker.run_monitor(Mock(), 'm', Mock(), max_seconds=left)
            sleep.assert_called_once_with(waited)

    def test_the_checkpoint_tables_of_a_tenant_are_made_once_per_process_before_the_first_model_run(self):
        monitor_worker.prepared.clear()
        saver, opened = Mock(), []

        class Source:
            def __enter__(self):
                return saver

            def __exit__(self, *arguments):
                return False
        with patch('langgraph.checkpoint.postgres.PostgresSaver.from_conn_string', lambda dsn: opened.append(dsn) or Source()):
            first = {'assignment': {'tenant_id': 'cafe1'}, 'runtime_dsn': 'postgresql://cafe1'}
            monitor_worker.prepare_runtime(first)
            monitor_worker.prepare_runtime(first)
            monitor_worker.prepare_runtime({'assignment': {'tenant_id': 'shop2'}, 'runtime_dsn': 'postgresql://shop2'})
            monitor_worker.prepare_runtime({'url': 'http://127.0.0.1:8069'})
        self.assertEqual(opened, ['postgresql://cafe1', 'postgresql://shop2', tenant_runtime.LEGACY_RUNTIME_DSN])
        self.assertEqual(saver.setup.call_count, 3)
        monitor_worker.prepared.clear()

    def test_a_runtime_store_that_cannot_be_prepared_is_tried_again_at_the_next_look(self):
        monitor_worker.prepared.clear()
        with patch('langgraph.checkpoint.postgres.PostgresSaver.from_conn_string', side_effect=monitor_worker.psycopg.OperationalError('down')):
            with self.assertRaises(monitor_worker.psycopg.OperationalError):
                monitor_worker.prepare_runtime({'assignment': {'tenant_id': 'cafe1'}, 'runtime_dsn': 'postgresql://cafe1'})
        self.assertEqual(monitor_worker.prepared, set())

    def test_one_look_lets_a_lost_ownership_connection_through(self):
        lock = Mock()
        lock.execute.side_effect = monitor_worker.psycopg.OperationalError('lost ownership connection')
        with self.assertRaises(monitor_worker.psycopg.OperationalError):
            monitor_worker.scan_once(Mock(), 'm', lock)

    def test_one_blocked_product_does_not_stop_the_other_product(self):
        client = Mock()
        client.api.return_value = {'enabled': True, 'authorized': True, 'interval_seconds': 1, 'task_refs': ['a', 'b']}
        with patch.object(monitor_worker, 'process_task', side_effect=[RuntimeError('model_usage_unresolved'), None]) as process, patch.object(monitor_worker.time, 'monotonic', side_effect=[0, 0, 2]):
            monitor_worker.run_monitor(client, 'm', Mock(), max_seconds=1)
            self.assertEqual([call.args[1] for call in process.call_args_list], ['a', 'b'])
            self.assertEqual(client.log.call_args.args[0], 'monitor.task_blocked')

    def test_paused_monitor_scans_without_starting_any_task(self):
        client = Mock()
        client.api.return_value = {'enabled': False, 'authorized': True, 'interval_seconds': 1, 'task_refs': ['a']}
        with patch.object(monitor_worker, 'process_task') as process, patch.object(monitor_worker.time, 'monotonic', side_effect=[0, 0, 2]):
            monitor_worker.run_monitor(client, 'm', Mock(), max_seconds=1)
            process.assert_not_called()

    def test_revoked_owner_does_not_enter_sdk_for_pending_tasks(self):
        client = Mock()
        client.api.return_value = {'enabled': True, 'authorized': False, 'interval_seconds': 1, 'task_refs': ['a']}
        with patch.object(monitor_worker, 'process_task') as process, patch.object(monitor_worker.time, 'monotonic', side_effect=[0, 0, 2]):
            monitor_worker.run_monitor(client, 'm', Mock(), max_seconds=1)
            process.assert_not_called()

    def test_lost_ownership_connection_stops_before_scan(self):
        client, connection = Mock(), Mock()
        connection.execute.side_effect = monitor_worker.psycopg.OperationalError('lost ownership connection')
        with self.assertRaises(monitor_worker.psycopg.OperationalError):
            monitor_worker.run_monitor(client, 'm', connection)
        client.api.assert_not_called()

    def monitor_payload(self, **portfolio):
        return {'enabled': True, 'authorized': True, 'interval_seconds': 1, 'task_refs': ['a'],
                'portfolio': dict({'enabled': True, 'pending_lines': 2, 'active_run_ref': None}, **portfolio)}

    def run_once(self, payload, **parts):
        client, portfolio_client = Mock(), Mock()
        client.api.return_value = payload
        with patch.object(monitor_worker, 'process_task', **parts.get('task', {})) as task, \
                patch.object(monitor_worker, 'process_portfolio', **parts.get('portfolio', {})) as portfolio, \
                patch.object(monitor_worker.time, 'monotonic', side_effect=[0, 0, 2]):
            monitor_worker.run_monitor(client, 'm', Mock(), portfolio_client=portfolio_client, max_seconds=1)
        return client, portfolio_client, task, portfolio

    def test_pending_portfolio_lines_get_one_decision_after_the_tasks_are_processed(self):
        order = Mock()
        client, portfolio_client, task, portfolio = self.run_once(self.monitor_payload(),
            task={'side_effect': order.task}, portfolio={'side_effect': order.portfolio})
        self.assertEqual([call[0] for call in order.mock_calls], ['task', 'portfolio'])
        portfolio.assert_called_once_with(portfolio_client, 'm', self.monitor_payload()['portfolio'])

    def test_portfolio_is_skipped_when_it_is_off_paused_or_unauthorized(self):
        for payload in (dict(self.monitor_payload(), portfolio={'enabled': False, 'pending_lines': 3, 'active_run_ref': None}),
                        dict(self.monitor_payload(), enabled=False), dict(self.monitor_payload(), authorized=False),
                        {key: value for key, value in self.monitor_payload().items() if key != 'portfolio'}):
            _, _, _, portfolio = self.run_once(payload)
            portfolio.assert_not_called()

    def test_a_blocked_portfolio_step_is_logged_and_does_not_stop_the_loop(self):
        client, _, task, portfolio = self.run_once(self.monitor_payload(),
            portfolio={'side_effect': RuntimeError('model_usage_unresolved')})
        task.assert_called_once()
        self.assertEqual(client.log.call_args.args[0], 'monitor.portfolio_blocked')
        self.assertEqual(client.log.call_args.kwargs['code'], 'model_usage_unresolved')

    def test_the_lock_connection_is_checked_before_the_portfolio_step(self):
        lock = Mock()
        lock.execute.side_effect = [None, None, monitor_worker.psycopg.OperationalError('lost ownership connection')]
        client, portfolio_client = Mock(), Mock()
        client.api.return_value = self.monitor_payload()
        with patch.object(monitor_worker, 'process_task'), patch.object(monitor_worker, 'process_portfolio') as portfolio:
            with self.assertRaises(monitor_worker.psycopg.OperationalError):
                monitor_worker.run_monitor(client, 'm', lock, portfolio_client=portfolio_client)
        portfolio.assert_not_called()

    def test_pending_lines_start_one_new_decision(self):
        client = Mock()
        with patch.object(monitor_worker.portfolio_worker, 'execute_portfolio') as execute:
            monitor_worker.process_portfolio(client, 'm', {'enabled': True, 'pending_lines': 2, 'active_run_ref': None})
            execute.assert_called_once_with(client, 'm')
            execute.reset_mock()
            monitor_worker.process_portfolio(client, 'm', {'enabled': True, 'pending_lines': 0, 'active_run_ref': None})
            monitor_worker.process_portfolio(client, 'm', {'enabled': False, 'pending_lines': 2, 'active_run_ref': None})
            execute.assert_not_called()

    def test_an_unfinished_decision_is_recovered_before_any_new_one(self):
        client = Mock()
        client.api.return_value = {'run_ref': 'r', 'status': 'running', 'effect_receipt': {'orders': []},
                                   'budget': {'unresolved_calls': 0, 'calls': 1, 'max_calls': 4}}
        portfolio = {'enabled': True, 'pending_lines': 2, 'active_run_ref': 'r'}
        with patch.object(monitor_worker.portfolio_worker, 'recover_portfolio', return_value={'orders': []}) as recover, \
                patch.object(monitor_worker.portfolio_worker, 'execute_portfolio') as execute:
            monitor_worker.process_portfolio(client, 'm', portfolio)
        client.api.assert_called_once_with('portfolio-runs', 'r', 'read')
        recover.assert_called_once_with(client, client.api.return_value)
        execute.assert_not_called()

    def test_a_decision_without_a_stored_choice_resumes_the_same_run_while_budget_remains(self):
        client = Mock()
        run = {'run_ref': 'r', 'status': 'running', 'effect_receipt': None,
               'budget': {'unresolved_calls': 0, 'calls': 1, 'max_calls': 4}}
        client.api.return_value = run
        portfolio = {'enabled': True, 'pending_lines': 2, 'active_run_ref': 'r'}
        with patch.object(monitor_worker.portfolio_worker, 'recover_portfolio', return_value=None), \
                patch.object(monitor_worker.portfolio_worker, 'execute_portfolio') as execute:
            monitor_worker.process_portfolio(client, 'm', portfolio)
            execute.assert_called_once_with(client, 'm', run=run)

    def test_unresolved_usage_or_an_used_up_call_budget_never_reaches_the_model(self):
        for budget in ({'unresolved_calls': 1, 'calls': 1, 'max_calls': 4}, {'unresolved_calls': 0, 'calls': 4, 'max_calls': 4}):
            client = Mock()
            client.api.return_value = {'run_ref': 'r', 'status': 'running', 'effect_receipt': None, 'budget': budget}
            with patch.object(monitor_worker.portfolio_worker, 'recover_portfolio', return_value=None), \
                    patch.object(monitor_worker.portfolio_worker, 'execute_portfolio') as execute:
                monitor_worker.process_portfolio(client, 'm', {'enabled': True, 'pending_lines': 1, 'active_run_ref': 'r'})
                execute.assert_not_called()
            self.assertEqual(client.log.call_args.args[0], 'monitor.portfolio_recovery_blocked')

    def test_a_run_that_already_finished_is_not_recovered_again(self):
        client = Mock()
        client.api.return_value = {'run_ref': 'r', 'status': 'verified', 'effect_receipt': {'orders': []},
                                   'budget': {'unresolved_calls': 0, 'calls': 1, 'max_calls': 4}}
        with patch.object(monitor_worker.portfolio_worker, 'recover_portfolio') as recover, \
                patch.object(monitor_worker.portfolio_worker, 'execute_portfolio') as execute:
            monitor_worker.process_portfolio(client, 'm', {'enabled': True, 'pending_lines': 0, 'active_run_ref': 'r'})
        recover.assert_not_called()
        execute.assert_not_called()

    def test_portfolio_and_task_clients_keep_their_own_routes_and_share_the_log(self):
        logger = logging.getLogger('monitor-portfolio-test')
        tasks = monitor_worker.MonitorClient({}, logger)
        portfolio = monitor_worker.MonitorPortfolioClient({}, logger)
        self.assertIsInstance(portfolio, monitor_worker.portfolio_worker.PortfolioClient)
        self.assertNotIsInstance(tasks, monitor_worker.portfolio_worker.PortfolioClient)
        with patch.object(runtime.ReplenishmentClient, 'api', return_value={}) as api:
            tasks.current_run = 'task-run'
            tasks.request('sdk/runs', 'task-run', 'event')
            self.assertEqual(api.call_args.args[:3], ('runs', 'task-run', 'event'))
            api.reset_mock()
            portfolio.current_run = 'portfolio-run'
            portfolio.request('sdk/runs', 'portfolio-run', 'event')
            self.assertEqual(api.call_args.args[:3], ('portfolio-runs', 'portfolio-run', 'event'))
        with self.assertLogs(logger, 'INFO') as captured:
            portfolio.log('monitor.portfolio_probe', value=1)
        self.assertIn('monitor.portfolio_probe', captured.output[0])

    def test_a_second_service_for_the_same_monitor_exits_without_scanning(self):
        import json
        import tempfile
        from pathlib import Path
        monitor = '12345678-1234-5678-1234-567812345678'
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, 'worker-config.json').write_text(json.dumps({'url': 'http://127.0.0.1:8069'}), encoding='utf-8')
            lock = Mock()
            lock.execute.return_value.fetchone.return_value = (False,)
            lock.__enter__ = Mock(return_value=lock)
            lock.__exit__ = Mock(return_value=False)
            with patch.object(monitor_worker, 'DIRECTORY', Path(directory)), \
                    patch.object(monitor_worker.psycopg, 'connect', return_value=lock), \
                    patch.object(monitor_worker, 'run_monitor') as run, patch.object(monitor_worker, 'prepare_runtime') as prepare, \
                    patch.object(monitor_worker, 'MonitorClient'), patch.object(monitor_worker, 'MonitorPortfolioClient'), \
                    patch.object(monitor_worker, 'RotatingFileHandler'), patch.object(monitor_worker.logging, 'getLogger'), \
                    patch('sys.argv', ['monitor_worker.py', '--monitor', monitor]), \
                    patch('builtins.print') as printed:
                monitor_worker.main()
        run.assert_not_called()
        prepare.assert_not_called()  # a service that does not serve the monitor leaves the store alone
        self.assertIn('already_running', printed.call_args.args[0])

    def run_main(self, directory, *arguments):
        from pathlib import Path
        monitor = '12345678-1234-5678-1234-567812345678'
        lock = Mock()
        lock.execute.return_value.fetchone.return_value = (False,)
        lock.__enter__ = Mock(return_value=lock)
        lock.__exit__ = Mock(return_value=False)
        with patch.object(monitor_worker, 'DIRECTORY', Path(directory)), \
                patch.object(monitor_worker.psycopg, 'connect', return_value=lock), \
                patch.object(monitor_worker, 'run_monitor'), patch.object(monitor_worker, 'prepare_runtime'), \
                patch.object(monitor_worker, 'MonitorClient') as client, patch.object(monitor_worker, 'MonitorPortfolioClient'), \
                patch.object(monitor_worker, 'RotatingFileHandler'), patch.object(monitor_worker.logging, 'getLogger'), \
                patch('sys.argv', ['monitor_worker.py', '--monitor', monitor, *arguments]), patch('builtins.print'):
            monitor_worker.main()
        return client.call_args.args[0]

    def test_a_separate_config_file_can_be_named_and_defaults_to_the_shared_one(self):
        import json
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, 'worker-config.json').write_text(json.dumps({'url': 'http://127.0.0.1:8069', 'which': 'shared'}), encoding='utf-8')
            other = Path(directory, 'other.json')
            other.write_text(json.dumps({'url': 'http://127.0.0.1:8069', 'which': 'other'}), encoding='utf-8')
            self.assertEqual(self.run_main(directory)['which'], 'shared')
            self.assertEqual(self.run_main(directory, '--config', str(other))['which'], 'other')

    def test_the_runtime_store_is_prepared_for_the_settings_the_monitor_runs_with_before_it_looks(self):
        import json
        import tempfile
        from pathlib import Path
        monitor = '12345678-1234-5678-1234-567812345678'
        order = Mock()
        with tempfile.TemporaryDirectory() as directory:
            Path(directory, 'worker-config.json').write_text(json.dumps({'url': 'http://127.0.0.1:8069'}), encoding='utf-8')
            lock = Mock()
            lock.execute.return_value.fetchone.return_value = (True,)  # this process owns the monitor
            lock.__enter__ = Mock(return_value=lock)
            lock.__exit__ = Mock(return_value=False)
            with patch.object(monitor_worker, 'DIRECTORY', Path(directory)), \
                    patch.object(monitor_worker.psycopg, 'connect', return_value=lock), \
                    patch.object(monitor_worker, 'run_monitor', order.look), patch.object(monitor_worker, 'prepare_runtime', order.prepare), \
                    patch.object(monitor_worker, 'MonitorClient') as client, patch.object(monitor_worker, 'MonitorPortfolioClient'), \
                    patch.object(monitor_worker, 'RotatingFileHandler'), patch.object(monitor_worker.logging, 'getLogger'), \
                    patch('sys.argv', ['monitor_worker.py', '--monitor', monitor]), patch('builtins.print'):
                client.return_value.run_ref = 'instance-1'  # the state file of the service is written as JSON
                monitor_worker.main()
        self.assertEqual([item[0] for item in order.mock_calls], ['prepare', 'look'])
        self.assertEqual(order.prepare.call_args.args, ({'url': 'http://127.0.0.1:8069'},))

    def test_a_named_config_file_is_still_limited_to_the_isolated_local_server(self):
        import json
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory:
            other = Path(directory, 'other.json')
            other.write_text(json.dumps({'url': 'https://erp.example.com'}), encoding='utf-8')
            with self.assertRaises(SystemExit):
                self.run_main(directory, '--config', str(other))

    def test_trace_directory_keeps_legacy_and_monitor_evidence_separate(self):
        self.assertEqual(runtime.trace_directory({'facts': {}}), runtime.DIRECTORY / 'traces')
        self.assertEqual(runtime.trace_directory({'facts': {'monitor': {'monitor_ref': 'm'}}}), monitor_worker.DIRECTORY / 'traces')
        client = monitor_worker.MonitorClient({}, logging.getLogger('monitor-test'))
        self.assertIsInstance(client, runtime.ReplenishmentClient)


if __name__ == '__main__':
    unittest.main()
