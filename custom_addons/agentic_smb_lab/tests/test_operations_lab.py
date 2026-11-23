import json
from datetime import timedelta
from uuid import uuid4

from odoo.addons.agentic_smb.models.control_record import ControlError, now
from odoo.addons.agentic_smb.tests.test_operations import OperationsCommon
from odoo.addons.agentic_smb.tests.test_provider_registry import MOCK_REF, SAMPLE, registered


class TestOperationsLab(OperationsCommon):
    def start_run(self, connection):
        return connection.with_user(self.worker)._start_run({'fixture': 'Unit test only; no model called'}, str(uuid4()), execution_kind='stub')

    def trace_fixture(self, run, result):
        # Explicit unit trace records exercise validation; they are not evidence of an actual model call.
        call = run._reserve(str(uuid4()))
        call._settle(100, 20, 'fixture-reported-usage')
        run._log('model.input', {'call_ref': call.public_id, 'messages': [[{'role': 'human', 'content': 'Unit fixture only'}]]}, str(uuid4()))
        for name, data in [('read_connection_window', run.sync_id._as_payload()), ('read_alert_status', run.connection_id._as_payload())]:
            run._log('tool.end', {'result': {'name': name, 'content': json.dumps(data)}}, str(uuid4()))
        run._log('model.output', {'call_ref': call.public_id, 'response_id': call.response_id,
            'input_tokens': call.input_tokens, 'output_tokens': call.output_tokens,
            'message': {'tool_calls': [{'name': 'OperationsDecision', 'args': result}]}}, str(uuid4()))

    def test_diagnosis_pins_immutable_window_and_thread_across_new_collection(self):
        connection = self.connection()
        original = self.ingest(connection)
        run = self.start_run(connection)
        thread = run.thread_ref
        latest = self.ingest(connection)
        self.assertNotEqual(original, latest)
        self.assertEqual(run.sync_id, original)
        self.assertEqual(run.thread_ref, thread)
        payload = run._as_payload()
        self.assertEqual(payload['window_ref'], original.public_id)
        self.assertEqual(payload['current']['latest_window_ref'], latest.public_id)
        result = {'connection_ref': connection.public_id, 'window_ref': original.public_id, 'health': 'blocked',
                  'approved_amount_minor': '10000', 'cancelled_amount_minor': '2500', 'summary': 'Unit fixture only',
                  'evidence_refs': [connection.public_id, original.public_id]}
        self.trace_fixture(run, result)
        with self.assertRaises(ControlError):
            run._finish('verified', dict(result, health='healthy'))
        run._finish('verified', result)
        self.assertEqual(run.result['health'], 'blocked')

    def test_saved_report_must_match_received_structured_model_output(self):
        connection = self.connection()
        self.ingest(connection)
        run = self.start_run(connection)
        result = {'connection_ref': connection.public_id, 'window_ref': run.sync_id.public_id, 'health': 'healthy',
                  'approved_amount_minor': '10000', 'cancelled_amount_minor': '2500', 'summary': 'Unit fixture only',
                  'evidence_refs': [connection.public_id, run.sync_id.public_id]}
        self.trace_fixture(run, result)
        with self.assertRaises(ControlError) as caught:
            run._finish('verified', dict(result, summary='Changed after the model response'))
        self.assertEqual(caught.exception.code, 'operations_decision_not_received')
        run._finish('verified', result)
        self.assertEqual(run.result, result)

    def test_model_usage_reservation_replay_unknown_and_late_settlement_are_durable(self):
        connection = self.connection()
        self.ingest(connection)
        run = self.start_run(connection)
        key = str(uuid4())
        call = run._reserve(key)
        self.assertEqual(run._reserve(key), call)
        call._unknown()
        with self.assertRaises(ControlError):
            run._reserve(str(uuid4()))
        self.assertEqual(run._budget()['unresolved_calls'], 1)
        call._settle(100, 100, 'fixture-usage')
        call._settle(100, 100, 'fixture-usage')
        self.assertEqual(run._budget()['unresolved_calls'], 0)
        self.assertEqual(run._budget()['used_or_held_micro_usd'], 60)
        with self.assertRaises(ControlError):
            call._settle(101, 100, 'fixture-usage')

    def test_model_call_count_and_reported_overrun_stop_further_calls(self):
        connection = self.connection()
        self.ingest(connection)
        run = self.start_run(connection)
        for number in range(4):
            run._reserve(str(uuid4()))._settle(1, 1, 'fixture-limit-' + str(number))
        with self.assertRaises(ControlError):
            run._reserve(str(uuid4()))
        overrun = self.start_run(connection)
        call = overrun._reserve(str(uuid4()))
        call._settle(10001, 1000, 'fixture-overrun')
        self.assertTrue(call.overrun)
        with self.assertRaises(ControlError):
            overrun._reserve(str(uuid4()))

    def test_trace_receipt_is_idempotent_filters_provider_secrets_and_requires_actual_evidence(self):
        connection = self.connection()
        self.ingest(connection)
        run = self.start_run(connection)
        key = str(uuid4())
        event = run._log('checkpoint', {'phase': 'unit fixture'}, key)
        self.assertEqual(run._log('checkpoint', {'phase': 'unit fixture'}, key), event)
        for field in ('x-secret-key', 'x-access-key', 'authorization', 'reasoning'):
            with self.assertRaises(ControlError):
                run._log('model.input', {field: 'unit-fake-sensitive-value'}, str(uuid4()))
        result = {'connection_ref': connection.public_id, 'window_ref': run.sync_id.public_id, 'health': 'healthy',
                  'approved_amount_minor': '10000', 'cancelled_amount_minor': '2500', 'summary': 'Unit fixture only',
                  'evidence_refs': [connection.public_id, run.sync_id.public_id]}
        with self.assertRaises(ControlError):
            run._finish('verified', result)
        self.assertEqual(run.status, 'running')
        self.assertEqual(self.ops_env()['smb.control.event'].search_count([('public_id', '=', event), ('operations_run_id', '=', run.id)]), 1)

    def test_expired_freshness_is_detected_without_manual_check_at_start_read_and_finish(self):
        for boundary in ('start', 'read', 'finish'):
            connection = self.connection()
            sync = self.ingest(connection)
            run = self.start_run(connection) if boundary != 'start' else None
            result = {'connection_ref': connection.public_id, 'window_ref': sync.public_id, 'health': 'healthy',
                      'approved_amount_minor': '10000', 'cancelled_amount_minor': '2500', 'summary': 'Unit fixture only',
                      'evidence_refs': [connection.public_id, sync.public_id]}
            if boundary == 'finish':
                self.trace_fixture(run, result)
            connection._set({'last_success_at': now(self.env) - timedelta(seconds=connection.stale_after_seconds + 1)})
            if boundary == 'start':
                run = self.start_run(connection)
            elif boundary == 'read':
                self.assertEqual(run._as_payload()['current']['state'], 'data_stale')
            else:
                with self.assertRaises(ControlError):
                    run._finish('verified', result)
                self.assertEqual(run.status, 'running')
                self.assertEqual(run._as_payload()['current']['state'], 'data_stale')
            # No manual action_check call occurs in this regression.
            self.assertEqual(connection.status, 'data_stale')
            incident = connection.incident_ids.filtered(lambda item: item.status == 'open' and item.kind == 'data_stale')
            self.assertEqual(len(incident), 1)
            self.assertEqual(connection.latest_sync_id, sync)

    def test_same_start_key_does_not_launch_parallel_inference_but_replays_terminal_result(self):
        connection = self.connection()
        self.ingest(connection)
        worker = connection.with_user(self.worker)
        versions, key = {'fixture': 'No actual model called'}, str(uuid4())
        run = worker._start_run(versions, key, execution_kind='stub')
        with self.assertRaises(ControlError) as caught:
            worker._start_run(versions, key, execution_kind='stub')
        self.assertEqual(caught.exception.code, 'operations_run_in_progress')
        self.assertEqual(len(connection.run_ids), 1)
        self.assertFalse(run.call_ids)
        result = {'reason': 'Unit process ended before making any model call'}
        run._finish('failed', result)
        replay = worker._start_run(versions, key, execution_kind='stub')
        self.assertEqual(replay, run)
        self.assertEqual(replay.result, result)
        self.assertFalse(replay.call_ids)

    def test_the_registration_window_takes_the_provider(self):
        registered(self, SAMPLE)
        intake = self.env['smb.operations.intake'].with_user(self.owner)
        self.assertEqual(intake.default_get(['provider'])['provider'], 'toss_place')
        action = intake.create({'store_id': self.store.id, 'name': 'Unit window', 'merchant_ref': 'SHOP-78', 'provider': 'sample_pos'}).action_register()
        connection = self.env['smb.provider.connection'].sudo().browse(action['res_id'])
        self.assertEqual((connection.provider, connection.merchant_ref, connection.credential_ref), ('sample_pos', 'SHOP-78', MOCK_REF))
