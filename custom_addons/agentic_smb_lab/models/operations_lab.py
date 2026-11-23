from uuid import uuid4

from odoo import fields, models

from odoo.addons.agentic_smb.models.agent_profile import I4_PROFILE
from odoo.addons.agentic_smb.models.control_record import ControlError, atomic, canonical, lookup, now, remember, role
from odoo.addons.agentic_smb.models.provider_connection import BOUNDARY, MOCK_CREDENTIAL_REF


PROFILE = dict(I4_PROFILE, version='i7-readonly-luna-1', prompt_version='provider-window-diagnosis@1',
               tool_registry_version='provider-readonly@1')

class ProviderConnectionLab(models.Model):
    _inherit = 'smb.provider.connection'

    run_ids = fields.One2many('smb.operations.run', 'connection_id', readonly=True)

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
            'requested_by_id': record.owner_id.id,
            'actor_id': self.env.uid, 'thread_ref': str(uuid4()), 'execution_kind': execution_kind, 'status': 'running',
            'profile': PROFILE, 'sdk_versions': sdk_versions, 'started_at': now(self.env)})
        remember(self.env, record.store_id, 'operations.start:' + record.public_id, kh, rh, {'run_ref': run.public_id})
        return run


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

    store_id = fields.Many2one('smb.store', required=True, string='우리 사업장')
    name = fields.Char(required=True, string='연결 이름')
    provider = fields.Selection(selection=lambda self: self.env['smb.provider.connection']._provider_choices(),
                                default=lambda self: self._default_provider(),
                                required=True, string='공급자')
    merchant_ref = fields.Char(required=True, string='가상 환경 참조')
    mode = fields.Selection([('mock_contract', '공개 규격 가상 환경'), ('live_readonly', '실제 사업장 읽기 전용')], default='mock_contract', required=True, string='자료 구분')
    request_key = fields.Char(required=True, default=lambda self: str(uuid4()), readonly=True)

    def _default_provider(self):
        choices = dict(self.env['smb.provider.connection']._provider_choices())
        return 'toss_place' if 'toss_place' in choices else False

    def action_register(self):
        self.ensure_one()
        record = self.env['smb.provider.connection']._new(self.store_id, self.name, self.merchant_ref, self.mode, MOCK_CREDENTIAL_REF,
                                                          self.request_key, self.provider)
        return {'type': 'ir.actions.act_window', 'name': '공급자 자료·복구', 'res_model': record._name, 'res_id': record.id, 'view_mode': 'form'}
