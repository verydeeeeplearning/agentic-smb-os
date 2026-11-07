import copy
from datetime import datetime, timezone
import json
from pathlib import Path
import tempfile
import unittest
from uuid import uuid4

from release_control import DIRECTORY, ReleaseControl, TargetRejected, digest, encoded, settings


class FakeTarget:
    def __init__(self):
        self.calls, self.receipts, self.fault, self.bad_evidence = [], {}, None, False
        self.data = {'request_ref': str(uuid4()), 'environment': 'local-synthetic', 'deployment_ref': str(uuid4()),
                     'expected_revision': 2, 'previous_snapshot_ref': str(uuid4()), 'previous_version_ref': str(uuid4()),
                     'version_ref': str(uuid4()), 'artifact_hash': 'a' * 64,
                     'authorizer_ref': 2, 'expires_at': datetime.fromtimestamp(2000, timezone.utc).isoformat()}
        store_ref = str(uuid4())
        bundle = {'target': {'environment': 'local-synthetic', 'database': 'smb_os_dev', 'deployment_ref': self.data['deployment_ref'], 'store_ref': store_ref},
                  'candidate': {'version_ref': self.data['version_ref'], 'artifact_hash': self.data['artifact_hash']},
                  'expected_revision': 2, 'previous_snapshot_ref': self.data['previous_snapshot_ref'], 'policy_version': 'test@1'}
        self.data['candidate_bundle_hash'] = digest(bundle)
        self.data['manifest'] = dict(bundle, code_fingerprint='c' * 64, previous_bundle_hash='d' * 64,
                                    previous={'snapshot_ref': self.data['previous_snapshot_ref'], 'version_ref': self.data['previous_version_ref'], 'artifact_hash': '0' * 64},
                                    authorization={'authorizer_ref': self.data['authorizer_ref'], 'expires_at': self.data['expires_at']})
        self.settings = {'allowed_deployment_ref': self.data['deployment_ref'], 'allowed_store_ref': store_ref,
                         'allowed_database': 'smb_os_dev', 'environment': 'local-synthetic'}
        self.data['current'] = {'deployment_ref': self.data['deployment_ref'], 'revision': 2, 'status': 'active',
                                'snapshot_ref': self.data['previous_snapshot_ref'], 'version_ref': self.data['previous_version_ref']}

    def target(self, request_ref, action, body=None, key=None):
        self.calls.append((action, copy.deepcopy(body)))
        if request_ref != self.data['request_ref']:
            raise TargetRejected('target_not_found')
        if action == 'read':
            return copy.deepcopy(self.data)
        if action == 'read-receipt':
            return copy.deepcopy(self.receipts.get(body['operation_ref']))
        if action == 'verify':
            receipt = next(value for value in self.receipts.values() if value['action'] == body['action'])
            result = {key: receipt[key] for key in ('action', 'request_ref', 'release_ref', 'operation_ref', 'snapshot_ref',
                       'snapshot_hash', 'version_ref', 'artifact_hash', 'candidate_bundle_hash', 'target_bundle_hash')}
            result.update(verified=True, goal_ref=body['goal_ref'], actual_amount_minor='10000', execution_kind='real',
                          run_ref=str(uuid4()), thread_ref=str(uuid4()), trace_event_refs=[str(uuid4())], trace_hash='e' * 64,
                          operation_refs=[str(uuid4())], model_budget={'committed': '0.001'}, business_budget={'committed_minor': '10000'})
            if self.bad_evidence:
                result['snapshot_ref'] = str(uuid4())
            return result
        if action not in ('apply', 'rollback'):
            raise AssertionError(action)
        if self.fault == 'rejected':
            raise TargetRejected('authorization_revoked')
        if self.fault == 'before':
            raise OSError('network')
        receipt = dict(body, action=action, request_ref=request_ref, bundle_hash=body['candidate_bundle_hash'],
                       request_hash=digest(dict(body, action=action, request_ref=request_ref)),
                       target_bundle_hash=body['candidate_bundle_hash'] if action == 'apply' else 'd' * 64,
                       execution_mode='synthetic', snapshot_ref=str(uuid4()), snapshot_hash='f' * 64,
                       version_ref=self.data['version_ref'] if action == 'apply' else self.data['previous_version_ref'],
                       artifact_hash='a' * 64 if action == 'apply' else '0' * 64,
                       deployment_revision=body['expected_revision'] + 1, received_at='2026-11-07T00:00:00Z')
        self.receipts[body['operation_ref']] = receipt
        self.data['current'].update(revision=receipt['deployment_revision'], snapshot_ref=receipt['snapshot_ref'],
                                    version_ref=receipt['version_ref'], artifact_hash=receipt['artifact_hash'])
        if self.fault == 'after':
            raise OSError('response_lost')
        return copy.deepcopy(receipt)


class TestReleaseControl(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.path = Path(self.directory.name) / 'release.sqlite'
        self.target = FakeTarget()
        self.clock = 1000
        self.control = ReleaseControl(self.path, self.target, lambda: self.clock)

    def register(self):
        return self.control.register(self.target.data['request_ref'])['release_ref']

    def test_apply_replay_and_business_verified_rollback(self):
        release_ref = self.register()
        self.assertEqual(self.register(), release_ref)
        result = self.control.execute(release_ref, 'apply')
        self.assertEqual(result['state'], 'verifying')
        self.assertEqual(self.control.execute(release_ref, 'apply')['state'], 'verifying')
        self.assertEqual(sum(action == 'apply' for action, _ in self.target.calls), 1)
        accepted = self.control.verify(release_ref, 'apply', str(uuid4()))
        self.assertEqual(accepted['state'], 'accepted')
        self.assertEqual(self.control.execute(release_ref, 'rollback')['state'], 'blocked')
        restored = self.control.verify(release_ref, 'rollback', str(uuid4()))
        self.assertEqual(restored['state'], 'rolled_back')
        self.assertEqual(len(restored['operations']), 2)
        self.assertEqual([operation['lease_epoch'] for operation in restored['operations']], [1, 2])
        self.assertEqual(sum(action == 'rollback' for action, _ in self.target.calls), 1)

    def test_response_lost_restart_queries_same_operation(self):
        release_ref = self.register()
        self.target.fault = 'after'
        lost = self.control.execute(release_ref, 'apply')
        self.assertEqual(lost['state'], 'blocked')
        operation_ref = lost['operations'][0]['operation_ref']
        self.assertEqual(lost['operations'][0]['status'], 'unknown')
        restarted = ReleaseControl(self.path, self.target, lambda: self.clock)
        recovered = restarted.reconcile(release_ref)
        self.assertEqual(recovered['state'], 'verifying')
        self.assertEqual(recovered['operations'][0]['operation_ref'], operation_ref)
        self.assertEqual(sum(action == 'apply' for action, _ in self.target.calls), 1)

    def test_crash_boundary_dispatched_is_recovered_without_reapplication(self):
        release_ref = self.register()
        self.target.fault = 'after'
        lost = self.control.execute(release_ref, 'apply')
        with self.control.transaction() as db:
            db.execute("UPDATE operations SET status='dispatched',receipt=NULL")
        restarted = ReleaseControl(self.path, self.target, lambda: self.clock)
        recovered = restarted.execute(release_ref, 'apply')
        self.assertEqual(recovered['operations'][0]['operation_ref'], lost['operations'][0]['operation_ref'])
        self.assertEqual(recovered['operations'][0]['status'], 'confirmed')
        self.assertEqual(sum(action == 'apply' for action, _ in self.target.calls), 1)

    def test_absent_receipt_never_resends_or_rejects_unknown(self):
        release_ref = self.register()
        self.target.fault = 'before'
        self.control.execute(release_ref, 'apply')
        self.control.reconcile(release_ref)
        result = self.control.execute(release_ref, 'apply')
        self.assertEqual(result['operations'][0]['status'], 'unknown')
        self.assertEqual(result['reason'], 'receipt_absent_no_resend')
        self.assertEqual(sum(action == 'apply' for action, _ in self.target.calls), 1)

    def test_target_rejection_stays_rejected_on_replay(self):
        release_ref = self.register()
        self.target.fault = 'rejected'
        self.control.execute(release_ref, 'apply')
        result = self.control.execute(release_ref, 'apply')
        self.assertEqual(result['operations'][0]['status'], 'rejected')
        self.assertEqual(result['state'], 'blocked')
        self.assertEqual(sum(action == 'apply' for action, _ in self.target.calls), 1)

    def test_stale_manifest_revision_and_expiry_stop_before_dispatch(self):
        for fault in ('manifest', 'revision', 'expiry'):
            with self.subTest(fault=fault):
                target = FakeTarget()
                control = ReleaseControl(Path(self.directory.name) / (fault + '.sqlite'), target, lambda: self.clock)
                release_ref = control.register(target.data['request_ref'])['release_ref']
                if fault == 'manifest':
                    target.data['manifest']['code_fingerprint'] = '9' * 64
                elif fault == 'revision':
                    target.data['current']['revision'] += 1
                else:
                    self.clock = 3000
                with self.assertRaises(ValueError):
                    control.execute(release_ref, 'apply')
                self.assertFalse(any(action == 'apply' for action, _ in target.calls))
                self.clock = 1000

    def test_evidence_for_different_snapshot_never_accepted(self):
        release_ref = self.register()
        self.control.execute(release_ref, 'apply')
        self.target.bad_evidence = True
        with self.assertRaisesRegex(ValueError, 'business_verification_mismatch'):
            self.control.verify(release_ref, 'apply', str(uuid4()))
        self.assertEqual(self.control.inspect(release_ref)['state'], 'verifying')

    def test_pinned_goal_cannot_accept_a_target_that_changed_again(self):
        release_ref = self.register()
        self.control.execute(release_ref, 'apply')
        for key, value in (('snapshot_ref', str(uuid4())), ('version_ref', str(uuid4())), ('revision', 99),
                           ('status', 'paused'), ('artifact_hash', '9' * 64)):
            original = self.target.data['current'][key]
            self.target.data['current'][key] = value
            with self.assertRaisesRegex(ValueError, 'verification_target_changed'):
                self.control.verify(release_ref, 'apply', str(uuid4()))
            self.target.data['current'][key] = original
        self.assertEqual(self.control.inspect(release_ref)['state'], 'verifying')
        self.assertFalse(any(action == 'verify' for action, _ in self.target.calls))
        self.control.verify(release_ref, 'apply', str(uuid4()))
        self.target.data['current']['snapshot_ref'] = str(uuid4())
        with self.assertRaisesRegex(ValueError, 'verification_target_changed'):
            self.control.verify(release_ref, 'apply', str(uuid4()))

    def test_lease_owner_epoch_expiry_are_fenced(self):
        release_ref = self.register()
        operation_ref = str(uuid4())
        payload = {'sample': 1}
        with self.control.transaction() as db:
            db.execute('INSERT INTO operations VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                       (operation_ref, release_ref, 'apply', encoded(payload), digest(payload), 'prepared', 'owner', 2, 1001, None, None))
        for owner, epoch, stamp in (('wrong', 2, 1000), ('owner', 1, 1000), ('owner', 2, 1002)):
            self.clock = stamp
            with self.assertRaisesRegex(ValueError, 'release_lease_fenced'):
                self.control.mark_dispatched(release_ref, operation_ref, owner, epoch)
        self.clock = 1000
        self.control.mark_dispatched(release_ref, operation_ref, 'owner', 2)

    def test_config_and_target_are_local_allowlisted(self):
        path = Path(self.directory.name) / 'config.json'
        config = dict(self.target.settings, url='http://127.0.0.1:8069', ledger=str(DIRECTORY / 'release-control.sqlite'), release_executor_key='x' * 24)
        path.write_text(json.dumps(config), encoding='utf-8')
        self.assertEqual(settings(path)['url'], config['url'])
        for key, value in (('url', 'https://other.test'), ('ledger', str(self.path)), ('release_executor_key', '')):
            path.write_text(json.dumps(dict(config, **{key: value})), encoding='utf-8')
            with self.assertRaises(ValueError):
                settings(path)
        self.target.data['environment'] = 'production'
        with self.assertRaisesRegex(ValueError, 'invalid_target'):
            self.register()

    def test_copied_executor_key_cannot_select_another_target(self):
        release_ref = self.register()
        for name in ('allowed_deployment_ref', 'allowed_store_ref', 'allowed_database'):
            original = self.target.settings[name]
            self.target.settings[name] = str(uuid4())
            with self.assertRaisesRegex(ValueError, 'target_not_allowlisted'):
                self.control.execute(release_ref, 'apply')
            with self.assertRaisesRegex(ValueError, 'target_not_allowlisted'):
                self.control.reconcile(release_ref)
            with self.assertRaisesRegex(ValueError, 'target_not_allowlisted'):
                self.register()
            self.target.settings[name] = original
        self.assertFalse(any(action == 'apply' for action, _ in self.target.calls))

    def test_ledger_manifest_and_operation_tampering_detected(self):
        release_ref = self.register()
        self.control.execute(release_ref, 'apply')
        with self.control.transaction() as db:
            db.execute("UPDATE operations SET payload='{}'")
        with self.assertRaisesRegex(ValueError, 'ledger_operation_changed'):
            self.control.inspect(release_ref)
        with self.control.transaction() as db:
            db.execute("UPDATE releases SET manifest='{}'")
        with self.assertRaisesRegex(ValueError, 'ledger_manifest_changed'):
            self.control.inspect(release_ref)


if __name__ == '__main__':
    unittest.main()
