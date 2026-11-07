"""Bounded local-synthetic release ledger; customer Odoo is only the target."""

import argparse
from contextlib import contextmanager
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import time
from uuid import UUID, uuid4

from i2_worker import ControlClient


ROOT = Path(__file__).resolve().parents[2]
DIRECTORY = ROOT / '.local/smb-os/i6'
FROZEN = ('request_ref', 'environment', 'deployment_ref', 'expected_revision',
          'previous_snapshot_ref', 'previous_version_ref', 'version_ref', 'artifact_hash',
          'candidate_bundle_hash', 'manifest', 'authorizer_ref', 'expires_at')


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def digest(value):
    return hashlib.sha256(encoded(value).encode()).hexdigest()


def reference(value):
    if not isinstance(value, str) or str(UUID(value)) != value:
        raise ValueError('invalid_reference')
    return value


def frozen(payload):
    result = {key: payload[key] for key in FROZEN}
    if result['environment'] != 'local-synthetic' or type(result['expected_revision']) is not int or result['expected_revision'] < 1:
        raise ValueError('invalid_target')
    for key in ('request_ref', 'deployment_ref', 'previous_snapshot_ref', 'previous_version_ref', 'version_ref'):
        reference(result[key])
    for key in ('artifact_hash', 'candidate_bundle_hash'):
        if not isinstance(result[key], str) or len(result[key]) != 64 or any(c not in '0123456789abcdef' for c in result[key]):
            raise ValueError('invalid_artifact')
    if not isinstance(result['manifest'], dict) or not result['manifest'] or not result['authorizer_ref']:
        raise ValueError('invalid_manifest')
    manifest = result['manifest']
    bundle = {key: manifest[key] for key in ('target', 'candidate', 'expected_revision', 'previous_snapshot_ref', 'policy_version')}
    if (digest(bundle) != result['candidate_bundle_hash'] or manifest['target'].get('environment') != result['environment']
            or manifest['target'].get('deployment_ref') != result['deployment_ref']
            or manifest['candidate'].get('version_ref') != result['version_ref']
            or manifest['candidate'].get('artifact_hash') != result['artifact_hash']
            or manifest['previous'].get('snapshot_ref') != result['previous_snapshot_ref']
            or manifest['previous'].get('version_ref') != result['previous_version_ref']
            or manifest['expected_revision'] != result['expected_revision']
            or manifest['previous_snapshot_ref'] != result['previous_snapshot_ref']
            or manifest['authorization'] != {'authorizer_ref': result['authorizer_ref'], 'expires_at': result['expires_at']}):
        raise ValueError('manifest_binding_mismatch')
    datetime.fromisoformat(result['expires_at'].replace('Z', '+00:00'))
    return result


def settings(path):
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    if (data.get('url') != 'http://127.0.0.1:8069'
            or Path(data.get('ledger', '')).resolve() != (DIRECTORY / 'release-control.sqlite').resolve()
            or not isinstance(data.get('release_executor_key'), str) or len(data['release_executor_key']) < 20
            or data.get('environment') != 'local-synthetic' or data.get('allowed_database') != 'smb_os_dev'):
        raise ValueError('invalid_local_release_configuration')
    for key in ('allowed_deployment_ref', 'allowed_store_ref'):
        reference(data.get(key))
    return data


class TargetRejected(RuntimeError):
    pass


class ReleaseClient(ControlClient):
    def target(self, request_ref, action, body=None, key=None):
        try:
            return self.request('release-target/requests', reference(request_ref), action, body, key, 'release_executor')
        except RuntimeError as error:
            if str(error) == 'control_transport_error':
                raise
            raise TargetRejected(str(error)) from error


class ReleaseControl:
    def __init__(self, path, client, clock=time.time):
        self.path, self.client, self.clock = Path(path), client, clock
        self.allowed = client.settings
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.transaction() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS releases (
                    release_ref TEXT PRIMARY KEY, request_ref TEXT UNIQUE NOT NULL,
                    manifest TEXT NOT NULL, manifest_hash TEXT NOT NULL,
                    revision INTEGER NOT NULL, state TEXT NOT NULL, reason TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS operations (
                    operation_ref TEXT PRIMARY KEY, release_ref TEXT NOT NULL REFERENCES releases,
                    action TEXT NOT NULL CHECK(action IN ('apply','rollback')),
                    payload TEXT NOT NULL, payload_hash TEXT NOT NULL,
                    status TEXT NOT NULL, lease_owner TEXT NOT NULL, lease_epoch INTEGER NOT NULL,
                    lease_expires REAL NOT NULL, receipt TEXT, verification TEXT,
                    UNIQUE(release_ref,action));
                CREATE TABLE IF NOT EXISTS events (
                    ordinal INTEGER PRIMARY KEY, release_ref TEXT NOT NULL,
                    event TEXT NOT NULL, payload TEXT NOT NULL, observed_at REAL NOT NULL);
            ''')

    @contextmanager
    def transaction(self):
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('PRAGMA synchronous=FULL')
        db.execute('BEGIN IMMEDIATE')
        try:
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def event(self, db, release_ref, event, payload=None):
        db.execute('INSERT INTO events(release_ref,event,payload,observed_at) VALUES(?,?,?,?)',
                   (release_ref, event, encoded(payload or {}), self.clock()))

    def transition(self, db, release_ref, state, reason):
        db.execute('UPDATE releases SET revision=revision+1,state=?,reason=? WHERE release_ref=?', (state, reason, release_ref))
        self.event(db, release_ref, state, {'reason': reason})

    def record(self, db, release_ref):
        row = db.execute('SELECT * FROM releases WHERE release_ref=?', (reference(release_ref),)).fetchone()
        if row is None:
            raise ValueError('release_not_found')
        if digest(json.loads(row['manifest'])) != row['manifest_hash']:
            raise ValueError('ledger_manifest_changed')
        return row

    def inspect(self, release_ref):
        with self.transaction() as db:
            row = dict(self.record(db, release_ref))
            row['manifest'] = json.loads(row['manifest'])
            row['operations'] = []
            for operation in db.execute('SELECT * FROM operations WHERE release_ref=? ORDER BY rowid', (release_ref,)):
                item = dict(operation)
                for key in ('payload', 'receipt', 'verification'):
                    item[key] = json.loads(item[key]) if item[key] else None
                if digest(item['payload']) != item['payload_hash']:
                    raise ValueError('ledger_operation_changed')
                row['operations'].append(item)
            row['events'] = [dict(event, payload=json.loads(event['payload'])) for event in
                             db.execute('SELECT * FROM events WHERE release_ref=? ORDER BY ordinal', (release_ref,))]
            return row

    def target(self, record):
        current = self.client.target(record['request_ref'], 'read')
        manifest = frozen(current)
        self.allowlist(manifest)
        if digest(manifest) != record['manifest_hash']:
            raise ValueError('target_manifest_changed')
        return current

    def allowlist(self, manifest):
        target = manifest['manifest']['target']
        expected = {'environment': self.allowed['environment'], 'database': self.allowed['allowed_database'],
                    'deployment_ref': self.allowed['allowed_deployment_ref'], 'store_ref': self.allowed['allowed_store_ref']}
        if any(target.get(key) != value for key, value in expected.items()):
            raise ValueError('target_not_allowlisted')

    def register(self, request_ref):
        manifest = frozen(self.client.target(reference(request_ref), 'read'))
        self.allowlist(manifest)
        if manifest['request_ref'] != request_ref:
            raise ValueError('target_request_mismatch')
        self.authorization(manifest)
        with self.transaction() as db:
            prior = db.execute('SELECT * FROM releases WHERE request_ref=?', (request_ref,)).fetchone()
            if prior:
                if prior['manifest_hash'] != digest(manifest):
                    raise ValueError('target_manifest_changed')
                release_ref = prior['release_ref']
            else:
                release_ref = str(uuid4())
                db.execute('INSERT INTO releases VALUES(?,?,?,?,?,?,?)',
                           (release_ref, request_ref, encoded(manifest), digest(manifest), 1, 'candidate', 'registered'))
                self.event(db, release_ref, 'candidate', {'manifest_hash': digest(manifest), 'source_kind': 'agent_asset'})
                self.transition(db, release_ref, 'authorized', 'target_authorization_frozen')
        return self.inspect(release_ref)

    def authorization(self, manifest):
        deadline = datetime.fromisoformat(manifest['expires_at'].replace('Z', '+00:00'))
        if deadline.tzinfo is None or deadline.timestamp() <= self.clock():
            raise ValueError('release_authorization_expired')

    def execute(self, release_ref, action, crash_after_target=False):
        if action not in ('apply', 'rollback'):
            raise ValueError('invalid_action')
        before = self.inspect(release_ref)
        prior = next((op for op in before['operations'] if op['action'] == action), None)
        if prior:
            return self.reconcile(release_ref) if prior['status'] in ('dispatched', 'unknown') else before
        target = self.target(before)
        manifest = before['manifest']
        self.authorization(manifest)
        current = target['current']
        if action == 'apply':
            expected = {'deployment_ref': manifest['deployment_ref'], 'revision': manifest['expected_revision'],
                        'snapshot_ref': manifest['previous_snapshot_ref'], 'version_ref': manifest['previous_version_ref']}
            if before['state'] != 'authorized':
                raise ValueError('release_not_authorized')
        else:
            applied = next((op for op in before['operations'] if op['action'] == 'apply' and op['status'] == 'confirmed'), None)
            if before['state'] != 'accepted' or not applied:
                raise ValueError('release_not_accepted')
            receipt = applied['receipt']
            expected = {'deployment_ref': manifest['deployment_ref'], 'revision': receipt['deployment_revision'],
                        'snapshot_ref': receipt['snapshot_ref'], 'version_ref': receipt['version_ref']}
        if any(current.get(key) != value for key, value in expected.items()):
            raise ValueError('target_revision_changed')
        owner, operation_ref = str(uuid4()), str(uuid4())
        epoch = max((operation['lease_epoch'] for operation in before['operations']), default=0) + 1
        payload = {'release_ref': release_ref, 'operation_ref': operation_ref, 'lease_epoch': epoch,
                   'expected_revision': expected['revision'], 'candidate_bundle_hash': manifest['candidate_bundle_hash']}
        with self.transaction() as db:
            current_record = self.record(db, release_ref)
            if current_record['revision'] != before['revision']:
                raise ValueError('release_revision_conflict')
            db.execute('INSERT INTO operations VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                       (operation_ref, release_ref, action, encoded(payload), digest(payload), 'prepared', owner, epoch,
                        self.clock() + 30, None, None))
            self.transition(db, release_ref, 'deploying' if action == 'apply' else 'blocked', action + '_intent_prepared')
        self.mark_dispatched(release_ref, operation_ref, owner, epoch)
        try:
            receipt = self.client.target(before['request_ref'], action, payload, operation_ref)
        except TargetRejected as error:
            with self.transaction() as db:
                db.execute("UPDATE operations SET status='rejected' WHERE operation_ref=? AND status='dispatched'", (operation_ref,))
                self.transition(db, release_ref, 'blocked', 'target_rejected:' + str(error)[:100])
            return self.inspect(release_ref)
        except Exception:
            self.unknown(release_ref, operation_ref, 'target_response_unknown')
            return self.inspect(release_ref)
        if crash_after_target:
            os._exit(86)
        self.confirm(release_ref, operation_ref, receipt)
        return self.inspect(release_ref)

    def mark_dispatched(self, release_ref, operation_ref, owner, epoch):
        with self.transaction() as db:
            updated = db.execute("UPDATE operations SET status='dispatched' WHERE operation_ref=? AND release_ref=? "
                                 "AND status='prepared' AND lease_owner=? AND lease_epoch=? AND lease_expires>?",
                                 (operation_ref, release_ref, owner, epoch, self.clock())).rowcount
            if updated != 1:
                raise ValueError('release_lease_fenced')
            self.event(db, release_ref, 'operation.dispatched', {'operation_ref': operation_ref, 'lease_epoch': epoch})

    def unknown(self, release_ref, operation_ref, reason):
        with self.transaction() as db:
            updated = db.execute("UPDATE operations SET status='unknown' WHERE operation_ref=? AND status IN ('dispatched','unknown')", (operation_ref,)).rowcount
            if updated:
                self.transition(db, release_ref, 'blocked', reason)

    def confirm(self, release_ref, operation_ref, receipt):
        before = self.inspect(release_ref)
        operation = next(op for op in before['operations'] if op['operation_ref'] == operation_ref)
        manifest = before['manifest']
        expected = {'action': operation['action'], 'request_ref': before['request_ref'], 'release_ref': release_ref,
                    'operation_ref': operation_ref, 'lease_epoch': operation['lease_epoch'],
                    'bundle_hash': manifest['candidate_bundle_hash'], 'execution_mode': 'synthetic'}
        expected['request_hash'] = digest(dict(operation['payload'], action=operation['action'], request_ref=before['request_ref']))
        expected['version_ref'] = manifest['version_ref'] if operation['action'] == 'apply' else manifest['previous_version_ref']
        expected['artifact_hash'] = manifest['artifact_hash'] if operation['action'] == 'apply' else manifest['manifest']['previous']['artifact_hash']
        expected['target_bundle_hash'] = manifest['candidate_bundle_hash'] if operation['action'] == 'apply' else manifest['manifest']['previous_bundle_hash']
        if (not isinstance(receipt, dict) or any(receipt.get(key) != value for key, value in expected.items())
                or not receipt.get('snapshot_ref') or type(receipt.get('deployment_revision')) is not int
                or receipt['deployment_revision'] != operation['payload']['expected_revision'] + 1):
            self.unknown(release_ref, operation_ref, 'target_receipt_mismatch')
            raise ValueError('target_receipt_mismatch')
        with self.transaction() as db:
            current = db.execute('SELECT * FROM operations WHERE operation_ref=?', (operation_ref,)).fetchone()
            if current['status'] == 'confirmed':
                if json.loads(current['receipt']) != receipt:
                    raise ValueError('target_receipt_changed')
                return
            if current['status'] not in ('dispatched', 'unknown'):
                raise ValueError('operation_not_dispatched')
            db.execute("UPDATE operations SET status='confirmed',receipt=?,lease_expires=0 WHERE operation_ref=?", (encoded(receipt), operation_ref))
            self.transition(db, release_ref, 'verifying' if operation['action'] == 'apply' else 'blocked', operation['action'] + '_awaiting_business_verification')

    def reconcile(self, release_ref):
        before = self.inspect(release_ref)
        self.target(before)
        for operation in before['operations']:
            if operation['status'] in ('dispatched', 'unknown'):
                receipt = self.client.target(before['request_ref'], 'read-receipt', {'operation_ref': operation['operation_ref']})
                if receipt is None:
                    self.unknown(release_ref, operation['operation_ref'], 'receipt_absent_no_resend')
                else:
                    self.confirm(release_ref, operation['operation_ref'], receipt)
        return self.inspect(release_ref)

    def verify(self, release_ref, action, goal_ref):
        before = self.inspect(release_ref)
        target = self.target(before)
        operation = next((op for op in before['operations'] if op['action'] == action), None)
        if not operation or operation['status'] != 'confirmed':
            raise ValueError('confirmed_application_required')
        receipt = operation['receipt']
        current = {'deployment_ref': before['manifest']['deployment_ref'], 'status': 'active',
                   'revision': receipt['deployment_revision'], 'snapshot_ref': receipt['snapshot_ref'],
                   'version_ref': receipt['version_ref'], 'artifact_hash': receipt['artifact_hash']}
        if any(target['current'].get(key) != value for key, value in current.items()):
            raise ValueError('verification_target_changed')
        evidence = self.client.target(before['request_ref'], 'verify', {'goal_ref': reference(goal_ref), 'action': action})
        expected = {key: receipt[key] for key in ('action', 'request_ref', 'release_ref', 'operation_ref', 'snapshot_ref',
                    'snapshot_hash', 'version_ref', 'artifact_hash', 'candidate_bundle_hash', 'target_bundle_hash')}
        expected.update(verified=True, goal_ref=goal_ref, actual_amount_minor='10000', execution_kind='real')
        if (not isinstance(evidence, dict) or any(evidence.get(key) != value for key, value in expected.items())
                or not evidence.get('run_ref') or not evidence.get('thread_ref') or not evidence.get('trace_event_refs')
                or not evidence.get('trace_hash') or not evidence.get('operation_refs')
                or not isinstance(evidence.get('model_budget'), dict) or not isinstance(evidence.get('business_budget'), dict)):
            raise ValueError('business_verification_mismatch')
        with self.transaction() as db:
            current = self.record(db, release_ref)
            old = db.execute('SELECT verification FROM operations WHERE operation_ref=?', (operation['operation_ref'],)).fetchone()['verification']
            if old:
                if json.loads(old) != evidence:
                    raise ValueError('business_verification_changed')
            else:
                if current['revision'] != before['revision']:
                    raise ValueError('release_revision_conflict')
                db.execute('UPDATE operations SET verification=? WHERE operation_ref=?', (encoded(evidence), operation['operation_ref']))
                self.transition(db, release_ref, 'accepted' if action == 'apply' else 'rolled_back', action + '_business_verified')
        return self.inspect(release_ref)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', default=str(DIRECTORY / 'release-config.json'))
    commands = parser.add_subparsers(dest='command', required=True)
    commands.add_parser('register').add_argument('--request', required=True)
    for name in ('execute', 'reconcile', 'verify', 'inspect'):
        command = commands.add_parser(name)
        command.add_argument('--release', required=True)
        if name in ('execute', 'verify'):
            command.add_argument('--action', choices=('apply', 'rollback'), required=True)
        if name == 'execute':
            command.add_argument('--crash-after-target', action='store_true')
        if name == 'verify':
            command.add_argument('--goal', required=True)
    args = parser.parse_args()
    try:
        config = settings(args.config)
        control = ReleaseControl(config['ledger'], ReleaseClient(config))
        if args.command == 'register':
            result = control.register(args.request)
        elif args.command == 'execute':
            result = control.execute(args.release, args.action, args.crash_after_target)
        elif args.command == 'verify':
            result = control.verify(args.release, args.action, args.goal)
        else:
            result = getattr(control, args.command)(args.release)
        output = result if args.command == 'inspect' else {key: result[key] for key in ('release_ref', 'request_ref', 'revision', 'state', 'reason')}
        if args.command != 'inspect':
            output['operations'] = [{key: op[key] for key in ('operation_ref', 'action', 'status', 'lease_epoch')} for op in result['operations']]
        print(json.dumps(output, ensure_ascii=False), flush=True)
    except (ValueError, RuntimeError, sqlite3.Error, KeyError) as error:
        # Credentials and transport response bodies must never reach the release log.
        print(json.dumps({'event': 'release.error', 'code': str(error)[:100] if isinstance(error, (ValueError, TargetRejected)) else type(error).__name__}), flush=True)
        raise SystemExit(1) from None


if __name__ == '__main__':
    main()
