import hashlib
import json
import re
from datetime import datetime, timezone
from uuid import uuid4

import pytz
from psycopg2.errors import UniqueViolation

from odoo import api, fields, models
from odoo.exceptions import AccessError, ConcurrencyError, ValidationError
from odoo.tools.binary import BinaryBytes

from .pos_record import BOUNDARY
from odoo.addons.agentic_smb.models.control_record import IdempotencyConflict


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()


def _identifier(value):
    return isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}', value)


def _unique_json_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValidationError('Duplicate JSON keys are not allowed.')
        result[key] = value
    return result


class SmbConnectorConnection(models.Model):
    _name = 'smb.connector.connection'
    _description = 'Synthetic POS connection'
    _check_company_auto = True
    _order = 'name, id'

    name = fields.Char(required=True)
    public_id = fields.Char(required=True, readonly=True, copy=False, index=True)
    store_id = fields.Many2one('smb.store', required=True, ondelete='restrict', check_company=True, index=True, string='사업장')
    company_id = fields.Many2one('res.company', required=True, readonly=True, ondelete='restrict', index=True)
    provider = fields.Selection([('synthetic', 'Synthetic POS')], required=True, default='synthetic', readonly=True)
    provider_account_ref = fields.Char(required=True, readonly=True, default='local-synthetic')
    external_store_id = fields.Char(required=True)
    status = fields.Selection([('active', 'Active synthetic input'), ('disabled', 'Disabled')], required=True, readonly=True)
    revision = fields.Integer(required=True, readonly=True, default=1)
    stream_revision = fields.Integer(required=True, readonly=True, default=0)

    _public_unique = models.Constraint('UNIQUE(public_id)', 'The connection reference must be unique.')
    _binding_unique = models.Constraint('UNIQUE(provider, provider_account_ref, external_store_id)', 'This external store is already bound.')
    _revisions_valid = models.Constraint('CHECK(revision >= 1 AND stream_revision >= 0)', 'Connection revisions must be valid.')

    @api.model_create_multi
    def create(self, vals_list):
        if not self.env.user.has_group('agentic_smb.group_smb_manager') and not self.env.su:
            raise AccessError(self.env._('Only store managers can configure synthetic input.'))
        prepared = []
        for vals in vals_list:
            if set(vals) - {'name', 'store_id', 'external_store_id'}:
                raise AccessError(self.env._('Connection identity and state are assigned by the server.'))
            store = self.env['smb.store'].browse(vals.get('store_id')).with_user(self.env.user)
            store.ensure_one()
            store.check_access('read')
            if not store.active or store.company_id not in store.env.companies:
                raise AccessError(self.env._('An active, accessible store is required.'))
            if not _identifier(vals.get('external_store_id')):
                raise ValidationError(self.env._('Use a supported external store identifier.'))
            prepared.append(dict(
                vals, public_id=str(uuid4()), company_id=store.company_id.id,
                provider='synthetic', provider_account_ref='local-synthetic',
                status='active', revision=1, stream_revision=0,
            ))
        return super().create(prepared)

    def write(self, vals):
        if not self.env.user.has_group('agentic_smb.group_smb_manager'):
            raise AccessError(self.env._('Only store managers can configure synthetic input.'))
        self.check_access('write')
        if set(vals) - {'name', 'status'}:
            raise AccessError(self.env._('The connection binding and server revisions cannot be changed.'))
        for connection in self:
            super(SmbConnectorConnection, connection).write(dict(vals, revision=connection.revision + 1))
        return True

    def unlink(self):
        raise AccessError(self.env._('Disable synthetic connections instead of deleting them.'))

    def _scope(self, *, manager=False, active=False):
        connection = self.with_user(self.env.user)
        connection.ensure_one()
        if not connection.env.user.has_group('agentic_smb.group_smb_user'):
            raise AccessError(self.env._('SMB access is required.'))
        if manager and not connection.env.user.has_group('agentic_smb.group_smb_manager'):
            raise AccessError(self.env._('Only store managers can submit synthetic transactions.'))
        connection.check_access('read')
        connection.store_id.check_access('read')
        if connection.company_id not in connection.env.companies:
            raise AccessError(self.env._('The connection company is unavailable.'))
        if active and (connection.status != 'active' or not connection.store_id.active):
            raise AccessError(self.env._('Synthetic input is disabled.'))
        return connection

    def _scope_values(self):
        return {'connection_id': self.id, 'store_id': self.store_id.id, 'company_id': self.company_id.id}

    def _lock(self):
        # The record is ACL-checked before this lock; the table and identifier are server-owned.
        self.env.cr.execute('SELECT id FROM smb_connector_connection WHERE id = %s FOR UPDATE', [self.id])
        self.invalidate_recordset(['status', 'stream_revision'])

    def _advance_stream(self):
        # A changed stream row makes overlapping repeatable-read transactions retry safely.
        super(SmbConnectorConnection, self.sudo()).write({'stream_revision': self.stream_revision + 1})
        self.flush_recordset(['stream_revision'])

    def _parse_body(self, raw_body):
        if not isinstance(raw_body, str) or not 0 < len(raw_body.encode('utf-8')) <= 16384:
            raise ValidationError(self.env._('A synthetic JSON body of at most 16384 bytes is required.'))
        try:
            data = json.loads(raw_body, object_pairs_hook=_unique_json_pairs)
        except (ValueError, TypeError, RecursionError) as exc:
            raise ValidationError(self.env._('Invalid synthetic JSON body.')) from exc
        if not isinstance(data, dict):
            raise ValidationError(self.env._('A JSON object is required.'))
        expected = {'schema_version', 'event_id', 'event_type', 'external_store_id', 'order_id', 'payment_id', 'currency', 'amount_minor', 'occurred_at'}
        if data.get('event_type') == 'refund.confirmed':
            expected.add('refund_id')
        if set(data) != expected or type(data.get('schema_version')) is not int or data['schema_version'] != 1:
            raise ValidationError(self.env._('Unsupported synthetic schema or fields.'))
        if data.get('event_type') not in ('payment.captured', 'refund.confirmed') or data.get('currency') != 'KRW':
            raise ValidationError(self.env._('Only KRW capture and confirmed-refund facts are supported.'))
        if any(not _identifier(data[key]) for key in ('event_id', 'external_store_id', 'order_id', 'payment_id')):
            raise ValidationError(self.env._('Invalid synthetic transaction identifier.'))
        if 'refund_id' in data and not _identifier(data['refund_id']):
            raise ValidationError(self.env._('Invalid synthetic refund identifier.'))
        amount = data.get('amount_minor')
        if not isinstance(amount, str) or not re.fullmatch(r'[1-9][0-9]{0,18}', amount) or int(amount) > 9223372036854775807:
            raise ValidationError(self.env._('The amount must be a positive signed-64-bit integer string.'))
        stamp = data.get('occurred_at')
        if not isinstance(stamp, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])', stamp):
            raise ValidationError(self.env._('A timezone-aware RFC3339 fact timestamp is required.'))
        try:
            observed = datetime.fromisoformat(stamp.replace('Z', '+00:00'))
            occurred_at = observed.astimezone(timezone.utc).replace(tzinfo=None)
            business_day = observed.astimezone(pytz.timezone(self.store_id.timezone)).date()
        except ValueError as exc:
            raise ValidationError(self.env._('Invalid fact timestamp.')) from exc
        canonical = dict(data, occurred_at=occurred_at.isoformat() + 'Z')
        fact = {key: value for key, value in canonical.items() if key != 'event_id'}
        return canonical, occurred_at, business_day, _digest(fact)

    def _idempotency(self, route_key, key, request_hash):
        if not _identifier(key):
            raise ValidationError(self.env._('A supported Idempotency-Key is required.'))
        key_hash = hashlib.sha256(key.encode()).hexdigest()
        # The current connection ACL is checked first; this lookup is scoped to the same actor and route.
        record = self.env['smb.idempotency.record'].sudo().search([
            ('actor_id', '=', self.env.uid), ('route_key', '=', route_key), ('key_hash', '=', key_hash),
        ], limit=1)
        if record and record.request_hash != request_hash:
            raise IdempotencyConflict(self.env._('idempotency_conflict'))
        return record, key_hash

    def _save_idempotency(self, route_key, key_hash, request_hash, payload, job=None):
        self.env['smb.idempotency.record']._create_internal(dict(
            self._scope_values(), actor_id=self.env.uid, route_key=route_key,
            key_hash=key_hash, request_hash=request_hash, response_payload=payload,
            reconcile_job_id=job.id if job else False,
        ))

    def _ingest(self, raw_body, delivery_id, request_id, idempotency_key):
        connection = self._scope(manager=True, active=True)
        canonical, occurred_at, business_day, fact_hash = connection._parse_body(raw_body)
        if not _identifier(delivery_id) or not _identifier(request_id):
            raise ValidationError(self.env._('Delivery and server request identifiers are required.'))
        request_hash = _digest({'connection_ref': connection.public_id, 'raw_body': raw_body, 'delivery_id': delivery_id})
        try:
            with self.env.cr.savepoint():
                connection._lock()
                record, key_hash = connection._idempotency('synthetic_pos_ingest@1', idempotency_key, request_hash)
                if record:
                    return dict(record.response_payload, http_replayed=True)
                connection._advance_stream()
                result = connection._ingest_event(raw_body, canonical, occurred_at, business_day, fact_hash, delivery_id, request_id)
                connection._save_idempotency('synthetic_pos_ingest@1', key_hash, request_hash, result)
                return result
        except UniqueViolation as exc:
            raise ConcurrencyError('Concurrent POS receipt creation requires a fresh transaction.') from exc

    def _ingest_event(self, raw_body, data, occurred_at, business_day, fact_hash, delivery_id, request_id):
        scope = self._scope_values()
        raw_bytes = raw_body.encode('utf-8')
        raw_hash = hashlib.sha256(raw_bytes).hexdigest()
        event = self.env['smb.source.event'].search([
            ('connection_id', '=', self.id), ('dedupe_key', '=', data['event_id']),
        ], limit=1)
        receipts = self.env['smb.projection.receipt']
        error_code = None
        if event:
            if event.raw_hash != raw_hash:
                outcome, error_code = 'quarantined', 'event_hash_conflict'
            else:
                outcome = 'duplicate'
                error_code = event.error_code or None
                receipts = self._receipt_for_key(event.fact_kind, event.external_fact_id)
        else:
            kind = 'payment' if data['event_type'] == 'payment.captured' else 'refund'
            event = self.env['smb.source.event']._create_internal(dict(
                scope, dedupe_key=data['event_id'], event_type=data['event_type'],
                raw_bytes=BinaryBytes(raw_bytes), raw_hash=raw_hash,
                canonical_payload=data, processing_status='validated', fact_kind=kind,
                external_fact_id=data['payment_id'] if kind == 'payment' else data['refund_id'],
                fact_hash=fact_hash, occurred_at=occurred_at, business_day=business_day,
                received_at=fields.Datetime.now(),
            ))
            self.env['smb.consumer.inbox']._create_internal(dict(
                scope, source_event_id=event.id, consumer_name='synthetic_pos_projection@1',
                payload_hash=raw_hash, processing_status='pending', received_at=fields.Datetime.now(),
            ))
            if data['external_store_id'] != self.external_store_id:
                self._mark_event(event, 'quarantined', 'external_store_mismatch')
                outcome, error_code = 'quarantined', 'external_store_mismatch'
            else:
                outcome, error_code, receipts = self._accept_fact(event, data)
        delivery = self.env['smb.source.delivery']._create_internal(dict(
            scope, source_event_id=event.id, delivery_id=delivery_id, request_id=request_id,
            raw_bytes=BinaryBytes(raw_bytes), raw_hash=raw_hash, outcome=outcome,
            error_code=error_code, received_at=fields.Datetime.now(),
        ))
        return {
            'outcome': outcome, 'error_code': error_code,
            'event_ref': event.public_id, 'delivery_ref': delivery.public_id,
            'event_status': event.processing_status, 'waiting_reason': event.waiting_reason or None,
            'receipt_refs': receipts.mapped('public_id'), 'http_replayed': False,
            'boundary': dict(BOUNDARY),
        }

    def _accept_fact(self, event, data):
        kind = event.fact_kind
        Fact = self.env['smb.external.payment' if kind == 'payment' else 'smb.external.refund']
        fact = Fact.search([('connection_id', '=', self.id), ('external_id', '=', event.external_fact_id)], limit=1)
        if fact and fact.fact_hash != event.fact_hash:
            self._mark_event(event, 'quarantined', 'fact_hash_conflict')
            return 'quarantined', 'fact_hash_conflict', self.env['smb.projection.receipt']
        if fact:
            if kind == 'refund' and fact.projection_status != 'applied':
                return self._apply_refund(fact)
            receipt = self._receipt_for_key(kind, fact.external_id)
            if not receipt:
                self._mark_event(event, 'quarantined', 'projection_incomplete')
                return 'quarantined', 'projection_incomplete', receipt
            self._finish_fact_events(fact, kind, receipt)
            return 'duplicate', None, receipt
        values = dict(
            self._scope_values(), external_id=event.external_fact_id, source_event_id=event.id,
            amount_minor=data['amount_minor'], currency=data['currency'], fact_hash=event.fact_hash,
            occurred_at=event.occurred_at, business_day=event.business_day,
        )
        if kind == 'payment':
            order = self.env['smb.external.order'].search([
                ('connection_id', '=', self.id), ('external_id', '=', data['order_id']),
            ], limit=1)
            if not order:
                order = self.env['smb.external.order']._create_internal(dict(
                    self._scope_values(), external_id=data['order_id'], currency=data['currency'],
                ))
            fact = Fact._create_internal(dict(values, order_id=order.id))
            receipt = self._project_fact(fact, 'payment')
            pending = self.env['smb.external.refund'].search([
                ('connection_id', '=', self.id), ('payment_external_id', '=', fact.external_id),
                ('projection_status', '=', 'pending'),
            ], order='occurred_at, external_id')
            for refund in pending:
                _outcome, _error, extra = self._apply_refund(refund)
                receipt |= extra
            return 'projected', None, receipt
        fact = Fact._create_internal(dict(
            values, payment_external_id=data['payment_id'], order_external_id=data['order_id'],
            state='confirmed', projection_status='pending',
        ))
        return self._apply_refund(fact)

    def _apply_refund(self, refund):
        empty = self.env['smb.projection.receipt']
        if refund.projection_status == 'quarantined':
            self._finish_fact_events(refund, 'refund', empty, error_code=refund.error_code)
            return 'quarantined', refund.error_code, empty
        payment = self.env['smb.external.payment'].search([
            ('connection_id', '=', self.id), ('external_id', '=', refund.payment_external_id),
        ], limit=1)
        if not payment:
            self._finish_fact_events(refund, 'refund', empty, waiting=True)
            return 'pending', None, empty
        error = None
        if payment.currency != refund.currency or payment.order_id.external_id != refund.order_external_id:
            error = 'refund_parent_mismatch'
        applied = self.env['smb.external.refund'].search([
            ('connection_id', '=', self.id), ('payment_id', '=', payment.id), ('projection_status', '=', 'applied'),
        ])
        if not error and sum(int(item.amount_minor) for item in applied) + int(refund.amount_minor) > int(payment.amount_minor):
            error = 'refund_exceeds_capture'
        if error:
            refund._write_internal({'projection_status': 'quarantined', 'error_code': error})
            self._finish_fact_events(refund, 'refund', empty, error_code=error)
            return 'quarantined', error, empty
        refund._write_internal({'payment_id': payment.id, 'order_id': payment.order_id.id, 'projection_status': 'applied'})
        return 'projected', None, self._project_fact(refund, 'refund')

    def _projection_key(self, kind, external_id):
        return _digest([self.public_id, kind, external_id])

    def _receipt_for_key(self, kind, external_id):
        return self.env['smb.projection.receipt'].search([
            ('projection_key', '=', self._projection_key(kind, external_id)),
        ], limit=1)

    def _project_fact(self, fact, kind):
        key = self._projection_key(kind, fact.external_id)
        projection = self.env['smb.pos.projection']._create_internal(dict(
            self._scope_values(), projection_key=key, kind=kind, external_fact_id=fact.external_id,
            parent_payment_external_id=fact.external_id if kind == 'payment' else fact.payment_external_id,
            source_event_id=fact.source_event_id.id, amount_minor=fact.amount_minor, currency=fact.currency,
            occurred_at=fact.occurred_at, business_day=fact.business_day,
        ))
        receipt = self.env['smb.projection.receipt']._create_internal(dict(
            self._scope_values(), projection_key=key, source_event_id=fact.source_event_id.id,
            projection_id=projection.id, source_hash=fact.fact_hash, target_model='smb.pos.projection',
            target_record_id=projection.id, outcome='applied', applied_revision=self.stream_revision,
            occurred_at=fields.Datetime.now(),
        ))
        self.env['smb.outbox.event']._create_internal(dict(
            self._scope_values(), event_id=str(uuid4()), receipt_id=receipt.id,
            event_type='pos.projection.applied', schema_version=1, delivery_status='pending',
            payload={'receipt_ref': receipt.public_id, 'projection_ref': projection.public_id, 'projection_key': key, 'boundary': dict(BOUNDARY)},
            created_at=fields.Datetime.now(),
        ))
        self._finish_fact_events(fact, kind, receipt)
        return receipt

    def _finish_fact_events(self, fact, kind, receipt, *, waiting=False, error_code=None):
        events = self.env['smb.source.event'].search([
            ('connection_id', '=', self.id), ('fact_kind', '=', kind),
            ('external_fact_id', '=', fact.external_id), ('fact_hash', '=', fact.fact_hash),
        ])
        for event in events:
            if event.processing_status == 'quarantined' and event.error_code == 'external_store_mismatch':
                continue
            if waiting:
                event._write_internal({'processing_status': 'validated', 'waiting_reason': 'original_payment_missing'})
                continue
            self._mark_event(event, 'quarantined' if error_code else 'projected', error_code, receipt)

    def _mark_event(self, event, status, error_code=None, receipt=None):
        event._write_internal({'processing_status': status, 'waiting_reason': False, 'error_code': error_code or False})
        inbox = self.env['smb.consumer.inbox'].search([('source_event_id', '=', event.id)], limit=1)
        inbox._write_internal({
            'processing_status': 'quarantined' if error_code else ('applied' if receipt and receipt.source_event_id == event else 'duplicate'),
            'receipt_id': receipt.id if receipt else False, 'processed_at': fields.Datetime.now(),
        })

    def _reconcile(self, idempotency_key, request_id):
        connection = self._scope()
        if not _identifier(request_id):
            raise ValidationError(self.env._('A server request identifier is required.'))
        request_hash = _digest({'connection_ref': connection.public_id, 'scope': 'received_events_only'})
        try:
            with self.env.cr.savepoint():
                connection._lock()
                record, key_hash = connection._idempotency('synthetic_pos_reconcile@1', idempotency_key, request_hash)
                if record:
                    return record.reconcile_job_id.with_user(connection.env.user)
                result, manifest_hash = connection._reconcile_result()
                job = connection.env['smb.reconcile.job']._create_internal(dict(
                    connection._scope_values(), request_id=request_id, actor_id=self.env.uid,
                    status='succeeded', result=result, scope_manifest_hash=manifest_hash,
                    stream_revision=connection.stream_revision, created_at=fields.Datetime.now(),
                ))
                connection._save_idempotency('synthetic_pos_reconcile@1', key_hash, request_hash, job._as_payload(), job)
                return job
        except UniqueViolation as exc:
            raise ConcurrencyError('Concurrent reconciliation requires a fresh transaction.') from exc

    def _reconcile_result(self):
        records = {}
        # Fixed, ACL-checked connection scope; no raw content is returned to the caller.
        for model in ('smb.external.payment', 'smb.external.refund', 'smb.pos.projection', 'smb.projection.receipt', 'smb.outbox.event', 'smb.source.event', 'smb.source.delivery', 'smb.consumer.inbox'):
            records[model] = self.env[model].sudo().search([('connection_id', '=', self.id)])
        payments = records['smb.external.payment']
        refunds = records['smb.external.refund'].filtered(lambda item: item.projection_status == 'applied')
        projections = records['smb.pos.projection']
        receipts = records['smb.projection.receipt']
        outbox = records['smb.outbox.event']
        events = records['smb.source.event']
        deliveries = records['smb.source.delivery']
        expected = {}
        problems = []
        for kind, facts in (('payment', payments), ('refund', refunds)):
            for fact in facts:
                source = fact.source_event_id
                data = source.canonical_payload
                source_fact_id = data['payment_id'] if kind == 'payment' else data['refund_id']
                canonical_hash = _digest({name: value for name, value in data.items() if name != 'event_id'})
                parent_id = fact.external_id if kind == 'payment' else fact.payment_external_id
                if canonical_hash != fact.fact_hash or source.fact_hash != fact.fact_hash or fact.amount_minor != data['amount_minor'] or fact.currency != data['currency'] or fact.external_id != source_fact_id or parent_id != data['payment_id'] or fact.order_id.external_id != data['order_id'] or fact.occurred_at != source.occurred_at or fact.business_day != source.business_day:
                    problems.append('source_fact_content_mismatch')
                expected[self._projection_key(kind, fact.external_id)] = (
                    kind, source_fact_id, data['amount_minor'], data['currency'],
                    data['payment_id'], source.id, source.occurred_at, source.business_day, fact.fact_hash,
                )
        actual_keys = set(projections.mapped('projection_key'))
        for key in set(expected) | actual_keys:
            target = projections.filtered(lambda item: item.projection_key == key)
            receipt = receipts.filtered(lambda item: item.projection_key == key)
            expected_fact = expected.get(key)
            if not expected_fact or len(target) != 1 or len(receipt) != 1:
                problems.append('fact_projection_receipt_mismatch')
                continue
            actual = (target.kind, target.external_fact_id, target.amount_minor, target.currency, target.parent_payment_external_id, target.source_event_id.id, target.occurred_at, target.business_day)
            if actual != expected_fact[:8] or receipt.projection_id != target or receipt.target_model != 'smb.pos.projection' or receipt.target_record_id != target.id or receipt.source_hash != expected_fact[8] or receipt.source_event_id.id != expected_fact[5]:
                problems.append('projection_content_mismatch')
            outgoing = outbox.filtered(lambda item: item.receipt_id == receipt)
            if len(outgoing) != 1 or outgoing.payload.get('receipt_ref') != receipt.public_id or outgoing.payload.get('projection_ref') != target.public_id or outgoing.payload.get('projection_key') != key:
                problems.append('outbox_mismatch')
        if len(receipts) != len(expected) or len(outbox) != len(receipts):
            problems.append('receipt_outbox_count_mismatch')
        for event in events.filtered(lambda item: item.processing_status == 'projected'):
            inbox = records['smb.consumer.inbox'].filtered(lambda item: item.source_event_id == event)
            expected_receipt = receipts.filtered(lambda item: item.projection_key == self._projection_key(event.fact_kind, event.external_fact_id))
            if len(inbox) != 1 or inbox.receipt_id != expected_receipt or inbox.processing_status not in ('applied', 'duplicate'):
                problems.append('inbox_mismatch')
        pending = events.filtered(lambda item: item.processing_status in ('received', 'validated'))
        quarantined = events.filtered(lambda item: item.processing_status == 'quarantined')
        conflicted_deliveries = deliveries.filtered(lambda item: item.outcome == 'quarantined')
        unresolved = pending | quarantined | conflicted_deliveries.mapped('source_event_id')
        captured = sum(int(item.source_event_id.canonical_payload['amount_minor']) for item in payments)
        refunded = sum(int(item.source_event_id.canonical_payload['amount_minor']) for item in refunds)
        actual_captured = sum(int(item.amount_minor) for item in projections if item.kind == 'payment')
        actual_refunded = sum(int(item.amount_minor) for item in projections if item.kind == 'refund')
        totals = {'captured_minor': str(captured), 'refunded_minor': str(refunded), 'net_minor': str(captured - refunded)}
        actual_totals = {'captured_minor': str(actual_captured), 'refunded_minor': str(actual_refunded), 'net_minor': str(actual_captured - actual_refunded)}
        if totals != actual_totals:
            problems.append('amount_totals_mismatch')
        manifest = [(event.public_id, event.raw_hash, event.processing_status) for event in events.sorted('id')]
        return {
            'is_match': not problems and not unresolved,
            'source_expected': totals, 'projection_actual': actual_totals,
            'difference_count': len(problems), 'difference_codes': problems,
            'pending_event_count': len(pending), 'quarantined_event_count': len(quarantined),
            'conflict_delivery_count': len(conflicted_deliveries), 'unresolved_event_count': len(unresolved),
            'source_event_count': len(events), 'delivery_count': len(deliveries),
            'projection_count': len(projections), 'receipt_count': len(receipts), 'outbox_count': len(outbox),
            'coverage': 'received_events_only', 'boundary': dict(BOUNDARY),
        }, _digest({'stream_revision': self.stream_revision, 'events': manifest})

    def _as_payload(self):
        connection = self._scope()
        return {
            'connection_ref': connection.public_id, 'name': connection.name,
            'store_ref': connection.store_id.public_id, 'provider': connection.provider,
            'external_store_id': connection.external_store_id, 'status': connection.status,
            'revision': connection.revision, 'stream_revision': connection.stream_revision,
            'boundary': dict(BOUNDARY),
        }

    def action_reconcile(self):
        self.ensure_one()
        job = self._reconcile(str(uuid4()), str(uuid4()))
        return {'type': 'ir.actions.act_window', 'name': self.env._('Synthetic POS reconciliation'), 'res_model': 'smb.reconcile.job', 'res_id': job.id, 'view_mode': 'form', 'target': 'current'}
