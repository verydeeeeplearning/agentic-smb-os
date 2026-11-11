import re
from datetime import datetime, timedelta, timezone
from uuid import uuid4

from odoo import api, fields, models

from ..provider_registry import REGISTRY, ProviderError, register_module_providers
from .agent_profile import I4_PROFILE
from .control_record import ControlError, atomic, canonical, digest, identifier, iso, lookup, money, now, remember, role

register_module_providers(__file__)

CONTRACT = 'toss-place-payments@1'
# Where the credentials of a connection are. The mock reference belongs to a controlled copy of a provider. Any other
# connection names a secret of the control plane; the customer database never holds the credentials themselves.
MOCK_CREDENTIAL_REF = 'local:mock-contract'
CREDENTIAL_REF = re.compile(r'control:[a-z][a-z0-9_/]{0,63}')
PROFILE = dict(I4_PROFILE, version='i7-readonly-luna-1', prompt_version='provider-window-diagnosis@1',
               tool_registry_version='provider-readonly@1')
HASH = re.compile(r'[a-f0-9]{64}')
BOUNDARY = {'source_mode': 'mock_contract', 'real_store_verified': False, 'financial_effects': False,
            'supplier_writes': False, 'external_alert_delivery': False}
# What a worker reports when the provider refused the keys or did not answer (`_failure` of the connection). An alert with
# one of these details is about reaching the provider, not about the content of a collection.
REPORTED_FAILURES = ('authentication_failed', 'transport_failed', 'incomplete_window')


def timestamp(value):
    if not isinstance(value, str) or not 10 <= len(value) <= 40:
        raise ControlError('invalid_provider_time', 422)
    try:
        # Reject invalid offsets that fromisoformat would silently normalize.
        if not re.fullmatch(r'[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]+)?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])', value):
            raise ValueError()
        parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
        if parsed.tzinfo is None:
            raise ValueError()
        return parsed.astimezone(timezone.utc).replace(tzinfo=None)
    except (ValueError, OverflowError) as exc:  # the second: the instant is outside the calendar once it is written in UTC
        raise ControlError('invalid_provider_time', 422) from exc


def known_provider(provider_id, status=422):
    """The registry entry of a provider, or the refusal the routes report."""
    try:
        return REGISTRY.require(provider_id)
    except ProviderError as error:
        raise ControlError(error.code, status) from error


class ProviderConnection(models.Model):
    _name = 'smb.provider.connection'
    _inherit = 'smb.control.record'
    _description = 'Read-only provider contract connection, separate from synthetic POS effects'
    _rec_name = 'name'

    name = fields.Char(required=True, readonly=True, string='연결 이름')
    provider = fields.Selection(selection='_provider_choices', required=True, readonly=True, string='공급자')
    capability_text = fields.Text(compute='_compute_capability_text', string='공급자 기능 상태')
    merchant_ref = fields.Char(required=True, readonly=True, string='공급자 매장 참조')
    mode = fields.Selection([('mock_contract', '공개 규격 가상 매장'), ('live_readonly', '실제 매장 읽기 전용')], required=True, readonly=True, string='자료 구분')
    credential_ref = fields.Char(required=True, readonly=True, string='인증 설정 참조')
    owner_id = fields.Many2one('res.users', required=True, readonly=True, ondelete='restrict', string='경보 수신 담당자')
    status = fields.Selection([('pending', '첫 수집 전'), ('ready', '최근 구간 확인'), ('auth_failed', '인증 확인 필요'),
                               ('data_stale', '자료 지연'), ('recovering', '대조 필요')], required=True, readonly=True, string='현재 상태')
    latest_sync_id = fields.Many2one('smb.provider.sync', readonly=True, ondelete='restrict', check_company=True, string='현재 확인 구간')
    cursor_at = fields.Datetime(readonly=True, string='완료한 수집 시각')
    last_success_at = fields.Datetime(readonly=True, string='마지막 수집 성공')
    stale_after_seconds = fields.Integer(required=True, readonly=True, default=300, string='지연 기준(초)')
    sync_ids = fields.One2many('smb.provider.sync', 'connection_id', readonly=True)
    incident_ids = fields.One2many('smb.operations.incident', 'connection_id', readonly=True)
    run_ids = fields.One2many('smb.operations.run', 'connection_id', readonly=True)

    @api.model
    def _provider_choices(self):
        """The providers this database knows: the registry entries of the installed modules."""
        return [(provider.provider_id, provider.title) for provider in REGISTRY.providers()]

    @api.depends('provider')
    def _compute_capability_text(self):
        for record in self:
            entry = REGISTRY.get(record.provider)
            record.capability_text = ('\n'.join('%s: %s' % row for row in entry.describe()) if entry
                                      else '등록되지 않은 공급자입니다. 이 연결은 사용할 수 없습니다.')

    def _capability(self, name):
        """Refuse to take data of a capability the provider may not use in the mode of this connection."""
        try:
            known_provider(self.provider).require(name, self.mode)
        except ProviderError as error:
            raise ControlError(error.code, 403) from error

    @atomic
    def _new(self, store, name, merchant_ref, mode, credential_ref, key, provider='toss_place'):
        role(self.env, 'manager')
        store = store.with_user(self.env.user)
        store.check_access('read')
        if not store.active or self.env.user not in store.sudo().member_ids or store.company_id not in self.env.companies:
            raise ControlError('store_unavailable', 403)
        entry = known_provider(provider)
        if not entry.allows(mode):
            # A real store is opened per provider, when one of its capabilities was verified with a real account.
            raise ControlError('provider_not_usable' if mode == 'mock_contract' else 'actual_store_authorization_not_configured', 403)
        try:
            entry.check_merchant_ref(merchant_ref)
        except ProviderError as error:
            raise ControlError(error.code, 422) from error
        referenced = (credential_ref == MOCK_CREDENTIAL_REF and mode == 'mock_contract'
                      or isinstance(credential_ref, str) and CREDENTIAL_REF.fullmatch(credential_ref))
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 100 or not referenced:
            raise ControlError('invalid_provider_setup', 422)
        cached, kh, rh = lookup(self.env, 'operations.new', key, [store.public_id, name, merchant_ref, mode, credential_ref, provider])
        if cached:
            return self.search([('public_id', '=', cached.response_payload['connection_ref'])], limit=1)._scope()
        record = self._make(store, {'name': name.strip(), 'provider': provider, 'merchant_ref': merchant_ref,
            'mode': mode, 'credential_ref': credential_ref, 'owner_id': self.env.uid, 'status': 'pending', 'stale_after_seconds': 300})
        remember(self.env, store, 'operations.new', kh, rh, {'connection_ref': record.public_id})
        return record

    def _enabled(self):
        record = self._scope(active=True)
        owner = record.owner_id.sudo()
        if (not owner.active or owner not in record.store_id.sudo().member_ids or record.company_id not in owner.company_ids
                or not owner.with_user(owner).has_group('agentic_smb.group_smb_manager')):
            raise ControlError('operations_authorization_revoked', 403)
        if not known_provider(record.provider).allows(record.mode):
            raise ControlError('actual_store_authorization_not_configured', 403)
        return record

    def _incident(self, kind, detail):
        active_key = self.public_id + ':' + kind
        incident = self.env['smb.operations.incident'].search([('active_key', '=', active_key)], limit=1)
        if not incident:
            incident = self.env['smb.operations.incident']._make(self.store_id, {'connection_id': self.id,
                'kind': kind, 'status': 'open', 'active_key': active_key, 'owner_id': self.owner_id.id,
                'detail': detail, 'opened_at': now(self.env), 'delivered_at': now(self.env)})
            self._event('operations.incident_delivered', {'incident_ref': incident.public_id, 'kind': kind,
                'delivery': 'local_owner_inbox', 'owner_ref': self.owner_id.id})
        return incident

    @atomic
    def _failure(self, code, key):
        role(self.env, 'operations_worker')
        record = self._enabled()
        if code not in REPORTED_FAILURES:
            raise ControlError('invalid_provider_failure', 422)
        record._lock()
        cached, kh, rh = lookup(self.env, 'operations.failure:' + record.public_id, key, [code])
        if cached:
            return self.env['smb.operations.incident'].search([('public_id', '=', cached.response_payload['incident_ref'])], limit=1)
        record._set({'status': 'auth_failed' if code == 'authentication_failed' else 'recovering'})
        incident = record._incident('auth_failure' if code == 'authentication_failed' else 'data_gap', code)
        remember(self.env, record.store_id, 'operations.failure:' + record.public_id, kh, rh, {'incident_ref': incident.public_id})
        return incident

    def _validate_envelope(self, envelope):
        required = {'sync_ref', 'merchant_ref', 'mode', 'contract_version', 'window', 'pages', 'payments',
                    'completed_at', 'complete_window', 'quarantines', 'observations'}
        if (not isinstance(envelope, dict) or set(envelope) != required or len(canonical(envelope).encode()) > 2000000
                or envelope['merchant_ref'] != self.merchant_ref or envelope['mode'] != self.mode
                or envelope['contract_version'] != CONTRACT):
            raise ControlError('provider_envelope_mismatch', 422)
        identifier(envelope['sync_ref'])
        window = envelope['window']
        if not isinstance(window, dict) or set(window) != {'from', 'to'}:
            raise ControlError('invalid_provider_window', 422)
        start, end, completed = timestamp(window['from']), timestamp(window['to']), timestamp(envelope['completed_at'])
        if start >= end or end - start > timedelta(days=31):
            raise ControlError('invalid_provider_window', 422)
        pages, payments = envelope['pages'], envelope['payments']
        if not isinstance(pages, list) or not 1 <= len(pages) <= 100 or not isinstance(payments, list) or len(payments) > 10000:
            raise ControlError('provider_window_bound', 422)
        for ordinal, page in enumerate(pages, 1):
            if (not isinstance(page, dict) or set(page) != {'page_index', 'total_pages', 'raw_hash', 'raw_ref', 'received_at', 'item_count', 'terminal'}
                    or type(page['page_index']) is not int or page['page_index'] != ordinal
                    or type(page['total_pages']) is not int or page['total_pages'] != len(pages)
                    or not isinstance(page['raw_hash'], str) or not HASH.fullmatch(page['raw_hash'])
                    or not isinstance(page['raw_ref'], str) or not re.fullmatch(r'[A-Za-z0-9_./-]{1,240}', page['raw_ref'])
                    or '..' in page['raw_ref'].split('/') or page['raw_ref'].startswith('/')
                    or type(page['item_count']) is not int or not 0 <= page['item_count'] <= 10000
                    or type(page['terminal']) is not bool):
                raise ControlError('invalid_provider_page', 422)
            timestamp(page['received_at'])
        seen = set()
        for payment in payments:
            required_payment = {'payment_id', 'order_id', 'status', 'amount_minor', 'updated_at', 'created_at',
                                'approved_at', 'cancelled_at', 'raw_hash'}
            if (not isinstance(payment, dict) or set(payment) != required_payment or payment['status'] not in ('APPROVED', 'CANCELLED')
                    or not isinstance(payment['raw_hash'], str) or not HASH.fullmatch(payment['raw_hash'])):
                raise ControlError('invalid_provider_payment', 422)
            identifier(payment['payment_id'])
            identifier(payment['order_id'])
            money(payment['amount_minor'], zero=True)
            created, updated = timestamp(payment['created_at']), timestamp(payment['updated_at'])
            if payment['payment_id'] in seen or updated < created:
                raise ControlError('provider_payment_scope', 422)
            seen.add(payment['payment_id'])
            for field in ('approved_at', 'cancelled_at'):
                if payment[field] is not None:
                    timestamp(payment[field])
        if type(envelope['complete_window']) is not bool or not isinstance(envelope['quarantines'], list) or not isinstance(envelope['observations'], list):
            raise ControlError('invalid_provider_completeness', 422)
        terminal = pages[-1]['terminal'] and pages[-1]['item_count'] == 0 and not any(p['terminal'] for p in pages[:-1])
        return start, end, completed, bool(envelope['complete_window'] and terminal and not envelope['quarantines'])

    @atomic
    def _ingest(self, envelope, key):
        role(self.env, 'operations_worker')
        record = self._enabled()
        record._lock()
        record._capability('payments')
        start, end, completed, complete = record._validate_envelope(envelope)
        cached, kh, rh = lookup(self.env, 'operations.ingest:' + record.public_id, key, envelope)
        if cached:
            return self.env['smb.provider.sync'].search([('public_id', '=', cached.response_payload['window_ref'])], limit=1)
        existing = self.env['smb.provider.sync'].search([('connection_id', '=', record.id), ('sync_ref', '=', envelope['sync_ref'])], limit=1)
        if existing:
            if existing.envelope_hash != digest(envelope):
                raise ControlError('provider_sync_conflict')
            return existing
        problems, effective, updates = [], [], []
        if not complete:
            problems.append('incomplete_or_quarantined_source')
        if record.cursor_at and end < record.cursor_at:
            problems.append('older_window')
        for item in envelope['payments']:
            previous = self.env['smb.provider.payment'].search([('connection_id', '=', record.id), ('payment_ref', '=', item['payment_id'])], limit=1)
            stamp = timestamp(item['updated_at'])
            if previous and stamp == previous.updated_at and (previous.source_hash != item['raw_hash'] or previous.snapshot != item):
                problems.append('same_version_conflict')
            if previous and stamp < previous.updated_at:
                effective.append(previous.snapshot)
            else:
                effective.append(item)
                updates.append((previous, item, stamp))
        aggregate = {'approved_amount_minor': str(sum(int(p['amount_minor']) for p in effective if p['status'] == 'APPROVED')),
                     'cancelled_amount_minor': str(sum(int(p['amount_minor']) for p in effective if p['status'] == 'CANCELLED')),
                     'payment_count': len(effective), 'currency': 'KRW',
                     'meaning': 'current_payment_status_of_selected_orders_not_cash_settlement'}
        sync = self.env['smb.provider.sync']._make(record.store_id, {'connection_id': record.id, 'sync_ref': envelope['sync_ref'],
            'envelope_hash': digest(envelope), 'status': 'quarantined' if problems else 'complete',
            'window_from': start, 'window_to': end, 'completed_at': completed, 'page_receipts': envelope['pages'],
            'payments': effective or [], 'aggregate': aggregate, 'problem_codes': problems or [],
            'observations_count': len(envelope['observations']) + sum(1 for p in effective if p not in envelope['payments'])})
        if problems:
            record._set({'status': 'recovering'})
            record._incident('data_gap', ','.join(sorted(set(problems))))
        else:
            for previous, item, stamp in updates:
                values = {'snapshot': item, 'source_hash': item['raw_hash'], 'updated_at': stamp}
                if previous:
                    previous._set(values)
                else:
                    self.env['smb.provider.payment']._make(record.store_id, dict(values, connection_id=record.id, payment_ref=item['payment_id']))
            record._set({'latest_sync_id': sync.id, 'cursor_at': end, 'last_success_at': now(self.env), 'status': 'ready'})
            for incident in record.incident_ids.filtered(lambda i: i.status == 'open' and i.kind in ('auth_failure', 'data_gap', 'data_stale')):
                incident._set({'status': 'resolved', 'active_key': False, 'resolved_at': now(self.env), 'recovery_sync_id': sync.id})
            record._event('operations.window_completed', {'connection_ref': record.public_id, 'window_ref': sync.public_id, 'envelope_hash': sync.envelope_hash})
        remember(self.env, record.store_id, 'operations.ingest:' + record.public_id, kh, rh, {'window_ref': sync.public_id})
        return sync

    @atomic
    def _check_freshness(self):
        record = self._scope()
        record._lock()
        if not record.last_success_at or now(self.env) - record.last_success_at > timedelta(seconds=record.stale_after_seconds):
            if record.status != 'data_stale':
                record._set({'status': 'data_stale'})
            record._incident('data_stale', 'No complete window within configured freshness interval')
        return record

    @atomic
    def action_check(self):
        role(self.env, 'manager')
        self._enabled()._check_freshness()
        return True

    def _as_payload(self):
        record = self._check_freshness()
        return {'connection_ref': record.public_id, 'name': record.name, 'provider': record.provider, 'merchant_ref': record.merchant_ref,
            'state': record.status, 'source_mode': record.mode, 'window': record.latest_sync_id._as_payload() if record.latest_sync_id else None,
            'cursor_at': iso(record.cursor_at), 'alerts': [i._as_payload() for i in record.incident_ids if i.status == 'open'], 'boundary': dict(BOUNDARY)}

    @atomic
    def _start_run(self, sdk_versions, key, execution_kind='real'):
        role(self.env, 'operations_worker')
        record = self._enabled()
        record._lock()
        record._check_freshness()
        if not record.latest_sync_id or execution_kind not in ('real', 'stub') or not isinstance(sdk_versions, dict) or len(canonical(sdk_versions)) > 4000:
            raise ControlError('operations_run_unavailable', 422)
        cached, kh, rh = lookup(self.env, 'operations.start:' + record.public_id, key, [sdk_versions, execution_kind])
        if cached:
            previous = self.env['smb.operations.run'].search([('public_id', '=', cached.response_payload['run_ref'])], limit=1)
            if previous.status == 'running':
                raise ControlError('operations_run_in_progress')
            return previous
        run = self.env['smb.operations.run']._make(record.store_id, {'connection_id': record.id, 'sync_id': record.latest_sync_id.id,
            'actor_id': self.env.uid, 'thread_ref': str(uuid4()), 'execution_kind': execution_kind, 'status': 'running',
            'profile': PROFILE, 'sdk_versions': sdk_versions, 'started_at': now(self.env)})
        remember(self.env, record.store_id, 'operations.start:' + record.public_id, kh, rh, {'run_ref': run.public_id})
        return run


class ProviderSync(models.Model):
    _name = 'smb.provider.sync'
    _inherit = 'smb.control.record'
    _description = 'Immutable provider query coverage and current-status snapshot'
    _order = 'id desc'

    connection_id = fields.Many2one('smb.provider.connection', required=True, readonly=True, check_company=True, ondelete='restrict')
    sync_ref = fields.Char(required=True, readonly=True)
    envelope_hash = fields.Char(required=True, readonly=True)
    status = fields.Selection([('complete', '수집 구간 확인'), ('quarantined', '일부 자료·충돌 확인 필요')], required=True, readonly=True)
    window_from = fields.Datetime(required=True, readonly=True)
    window_to = fields.Datetime(required=True, readonly=True)
    completed_at = fields.Datetime(required=True, readonly=True)
    page_receipts = fields.Json(required=True, readonly=True)
    payments = fields.Json(readonly=True)
    aggregate = fields.Json(required=True, readonly=True)
    problem_codes = fields.Json(readonly=True)
    observations_count = fields.Integer(readonly=True)
    _sync_unique = models.Constraint('UNIQUE(connection_id,sync_ref)', 'This provider query is already recorded.')

    def _set(self, values):
        raise ControlError('provider_window_is_immutable')

    def _as_payload(self):
        record = self._scope()
        return dict(record.aggregate, window_ref=record.public_id, connection_ref=record.connection_id.public_id,
            complete=record.status == 'complete', window_from=iso(record.window_from), window_to=iso(record.window_to),
            as_of=iso(record.completed_at), source_mode=record.connection_id.mode, envelope_hash=record.envelope_hash,
            page_count=len(record.page_receipts), observations_count=record.observations_count, boundary=dict(BOUNDARY))


class ProviderPayment(models.Model):
    _name = 'smb.provider.payment'
    _inherit = 'smb.control.record'
    _description = 'Latest normalized read-only provider payment status; never a money posting'

    connection_id = fields.Many2one('smb.provider.connection', required=True, readonly=True, check_company=True, ondelete='restrict')
    payment_ref = fields.Char(required=True, readonly=True)
    updated_at = fields.Datetime(required=True, readonly=True)
    source_hash = fields.Char(required=True, readonly=True)
    snapshot = fields.Json(required=True, readonly=True)
    _payment_unique = models.Constraint('UNIQUE(connection_id,payment_ref)', 'This provider payment snapshot already exists.')


class OperationsIncident(models.Model):
    _name = 'smb.operations.incident'
    _inherit = 'smb.control.record'
    _description = 'Local responsible-owner inbox with actual acknowledgement and recovery evidence'
    _order = 'id desc'

    connection_id = fields.Many2one('smb.provider.connection', required=True, readonly=True, check_company=True, ondelete='restrict')
    kind = fields.Selection([(s, s) for s in ('auth_failure', 'data_gap', 'data_stale', 'trace_missing')], required=True, readonly=True)
    status = fields.Selection([('open', '확인 필요'), ('resolved', '자료 복구 확인')], required=True, readonly=True)
    active_key = fields.Char(readonly=True)
    owner_id = fields.Many2one('res.users', required=True, readonly=True, ondelete='restrict', string='수신 담당자')
    detail = fields.Char(required=True, readonly=True)
    opened_at = fields.Datetime(required=True, readonly=True)
    delivered_at = fields.Datetime(required=True, readonly=True, string='앱 수신함 도착')
    acknowledged_at = fields.Datetime(readonly=True, string='담당자 확인 시각')
    acknowledged_by_id = fields.Many2one('res.users', readonly=True, ondelete='restrict', string='확인한 담당자')
    resolved_at = fields.Datetime(readonly=True)
    recovery_sync_id = fields.Many2one('smb.provider.sync', readonly=True, check_company=True, ondelete='restrict')
    _active_unique = models.Constraint('UNIQUE(active_key)', 'This active incident is already in the owner inbox.')

    @atomic
    def action_acknowledge(self):
        record = self._scope()
        if record.owner_id.id != self.env.uid:
            raise ControlError('incident_recipient_required', 403)
        record._lock()
        if not record.acknowledged_at:
            record._set({'acknowledged_at': now(self.env), 'acknowledged_by_id': self.env.uid})
            record._event('operations.incident_acknowledged', {'incident_ref': record.public_id, 'recipient_ref': self.env.uid})
        return True

    def _as_payload(self):
        record = self._scope()
        return {'incident_ref': record.public_id, 'kind': record.kind, 'status': record.status,
            'delivery': 'local_owner_inbox', 'delivered_at': iso(record.delivered_at), 'acknowledged_at': iso(record.acknowledged_at),
            'resolved_at': iso(record.resolved_at), 'owner_ref': record.owner_id.id,
            'recovery_window_ref': record.recovery_sync_id.public_id or None}


class OperationsRun(models.Model):
    _name = 'smb.operations.run'
    _inherit = 'smb.inference.run'
    _description = 'Bounded read-only provider diagnosis with received SDK trace'
    _order = 'id desc'

    connection_id = fields.Many2one('smb.provider.connection', required=True, readonly=True, check_company=True, ondelete='restrict')
    sync_id = fields.Many2one('smb.provider.sync', required=True, readonly=True, check_company=True, ondelete='restrict')
    call_ids = fields.One2many('smb.operations.call', 'run_id', readonly=True)

    _inference_call_model = 'smb.operations.call'
    _inference_namespace = 'operations'
    _inference_trace_field = 'operations_run_id'
    _inference_required_tools = frozenset({'read_connection_window', 'read_alert_status'})

    def _trace_context(self):
        return {'window_ref': self.sync_id.public_id, 'connection_ref': self.connection_id.public_id}

    def _owned(self):
        role(self.env, 'operations_worker')
        record = self._scope(active=True)
        if record.actor_id.id != self.env.uid:
            raise ControlError('operations_run_owner', 403)
        record.connection_id._enabled()
        record._lock()
        return record


    def _as_payload(self):
        record = self._scope()
        current = record.connection_id._check_freshness()
        return {'run_ref': record.public_id, 'connection_ref': record.connection_id.public_id, 'window_ref': record.sync_id.public_id,
            'thread_ref': record.thread_ref, 'status': record.status, 'execution_kind': record.execution_kind,
            'profile': record.profile, 'sdk_versions': record.sdk_versions, 'window': record.sync_id._as_payload(),
            'current': {'state': current.status, 'latest_window_ref': current.latest_sync_id.public_id,
                        'alerts': [i._as_payload() for i in current.incident_ids if i.status == 'open']},
            'budget': record._budget(), 'result': record.result or None, 'boundary': dict(BOUNDARY)}


    @atomic
    def _finish(self, status, result):
        record = self._owned()
        if status not in ('verified', 'blocked', 'failed') or not isinstance(result, dict):
            raise ControlError('invalid_result', 422)
        if record.status != 'running':
            if record.status != status or record.result != result:
                raise ControlError('run_already_finished')
            return record
        if status == 'verified':
            required = {'connection_ref', 'window_ref', 'health', 'approved_amount_minor', 'cancelled_amount_minor', 'summary', 'evidence_refs'}
            if set(result) != required or result['health'] not in ('healthy', 'blocked') or not isinstance(result['summary'], str) or not 1 <= len(result['summary']) <= 2000:
                raise ControlError('invalid_operations_report', 422)
            events = record._trace_ready()
            decisions = [call for event in events if event.kind == 'operations.agent.model.output'
                         for call in event.payload.get('message', {}).get('tool_calls', [])
                         if call.get('name') == 'OperationsDecision' and call.get('args') == result]
            if len(decisions) != 1:
                raise ControlError('operations_decision_not_received')
            if not record.call_ids or record.call_ids.filtered(lambda c: c.status != 'settled' or c.overrun) or record._budget()['used_or_held_micro_usd'] > 6000:
                raise ControlError('model_usage_unresolved')
            current = record.connection_id._check_freshness()
            ready = current.status == 'ready' and current.latest_sync_id == record.sync_id and not current.incident_ids.filtered(lambda i: i.status == 'open')
            aggregate = record.sync_id.aggregate
            if (result['connection_ref'] != current.public_id or result['window_ref'] != record.sync_id.public_id
                    or result['approved_amount_minor'] != aggregate['approved_amount_minor']
                    or result['cancelled_amount_minor'] != aggregate['cancelled_amount_minor']
                    or set(result['evidence_refs']) != {current.public_id, record.sync_id.public_id}
                    or (result['health'] == 'healthy') != ready):
                raise ControlError('operations_report_mismatch')
        record._set({'status': status, 'result': result, 'finished_at': now(self.env)})
        return record


class OperationsCall(models.Model):
    _name = 'smb.operations.call'
    _inherit = 'smb.inference.call'
    _description = 'Read-only diagnosis inference reservation and reported usage'

    run_id = fields.Many2one('smb.operations.run', required=True, readonly=True, check_company=True, ondelete='restrict')


class OperationsEvent(models.Model):
    _inherit = 'smb.control.event'

    operations_run_id = fields.Many2one('smb.operations.run', readonly=True, check_company=True, ondelete='restrict')

    def _make(self, store, values):
        if values.get('kind', '').startswith('operations.agent.'):
            run = self.env['smb.operations.run'].search([('public_id', '=', values.get('payload', {}).get('run_ref'))], limit=1)._scope()
            if run.store_id != store:
                raise ControlError('operations_event_scope')
            values = dict(values, operations_run_id=run.id)
        return super()._make(store, values)


class OperationsIntake(models.TransientModel):
    _name = 'smb.operations.intake'
    _description = 'Register one explicitly labelled public-contract virtual store'

    store_id = fields.Many2one('smb.store', required=True, string='우리 매장')
    name = fields.Char(required=True, string='연결 이름')
    provider = fields.Selection(selection=lambda self: self.env['smb.provider.connection']._provider_choices(), default='toss_place',
                                required=True, string='공급자')
    merchant_ref = fields.Char(required=True, string='가상 매장 참조')
    mode = fields.Selection([('mock_contract', '공개 규격 가상 매장'), ('live_readonly', '실제 매장 읽기 전용')], default='mock_contract', required=True, string='자료 구분')
    request_key = fields.Char(required=True, default=lambda self: str(uuid4()), readonly=True)

    def action_register(self):
        self.ensure_one()
        record = self.env['smb.provider.connection']._new(self.store_id, self.name, self.merchant_ref, self.mode, MOCK_CREDENTIAL_REF,
                                                          self.request_key, self.provider)
        return {'type': 'ir.actions.act_window', 'name': '공급자 자료·복구', 'res_model': record._name, 'res_id': record.id, 'view_mode': 'form'}
