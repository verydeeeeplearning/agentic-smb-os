from odoo import api, fields, models

from .pos_record import BOUNDARY


class SmbReconcileJob(models.Model):
    _name = 'smb.reconcile.job'
    _inherit = 'smb.pos.record'
    _description = 'Synthetic POS received-fact reconciliation'
    _order = 'id desc'

    request_id = fields.Char(required=True, readonly=True)
    actor_id = fields.Many2one('res.users', required=True, readonly=True, ondelete='restrict')
    status = fields.Selection([('succeeded', 'Completed')], required=True, readonly=True)
    result = fields.Json(required=True, readonly=True)
    scope_manifest_hash = fields.Char(required=True, readonly=True)
    stream_revision = fields.Integer(required=True, readonly=True)
    created_at = fields.Datetime(required=True, readonly=True)
    match_state = fields.Selection([
        ('matched', '받은 자료 일치'), ('unresolved', '차이 또는 미해결'),
    ], compute='_compute_summary')
    source_captured_minor = fields.Char(compute='_compute_summary')
    source_refunded_minor = fields.Char(compute='_compute_summary')
    source_net_minor = fields.Char(compute='_compute_summary')
    projected_captured_minor = fields.Char(compute='_compute_summary')
    projected_refunded_minor = fields.Char(compute='_compute_summary')
    projected_net_minor = fields.Char(compute='_compute_summary')
    unresolved_event_count = fields.Integer(compute='_compute_summary')

    @api.depends('result')
    def _compute_summary(self):
        for job in self:
            result = job.result or {}
            source = result.get('source_expected', {})
            projected = result.get('projection_actual', {})
            job.match_state = 'matched' if result.get('is_match') is True else 'unresolved'
            job.source_captured_minor = source.get('captured_minor')
            job.source_refunded_minor = source.get('refunded_minor')
            job.source_net_minor = source.get('net_minor')
            job.projected_captured_minor = projected.get('captured_minor')
            job.projected_refunded_minor = projected.get('refunded_minor')
            job.projected_net_minor = projected.get('net_minor')
            job.unresolved_event_count = result.get('unresolved_event_count', 0)

    def _as_payload(self):
        self._check_read_scope()
        return {
            'reconcile_job_ref': self.public_id, 'connection_ref': self.connection_id.public_id,
            'status': self.status, 'result': self.result, 'scope_manifest_hash': self.scope_manifest_hash,
            'stream_revision': self.stream_revision, 'boundary': dict(BOUNDARY),
        }
