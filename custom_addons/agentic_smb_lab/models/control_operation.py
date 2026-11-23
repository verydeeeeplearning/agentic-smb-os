from odoo import fields, models

from odoo.addons.agentic_smb.models.control_record import BOUNDARY, BigEpoch, iso


class SmbOperation(models.Model):
    _name = 'smb.operation'
    _inherit = 'smb.control.record'
    _description = 'I2 persisted synthetic operation'

    goal_id = fields.Many2one('smb.goal', required=True, readonly=True, ondelete='restrict', check_company=True, index=True)
    delegation_id = fields.Many2one('smb.delegation', required=True, readonly=True, ondelete='restrict', check_company=True)
    budget_id = fields.Many2one('smb.budget.account', required=True, readonly=True, ondelete='restrict', check_company=True)
    semantic_key = fields.Char(required=True, readonly=True, index=True)
    tool_key = fields.Char(required=True, readonly=True)
    payload = fields.Json(required=True, readonly=True)
    payload_hash = fields.Char(required=True, readonly=True)
    status = fields.Selection([(s, label) for s, label in [
        ('prepared', '준비'), ('dispatched', '전송 인가'), ('confirmed', '효과 확인'),
        ('rejected', '미실행 확정'), ('unknown', '결과 불명'), ('aborted', '전송 전 중단'),
    ]], required=True, readonly=True)
    revision = fields.Integer(required=True, readonly=True)
    expected_goal_revision = fields.Integer(required=True, readonly=True)
    delegation_revision = fields.Integer(required=True, readonly=True)
    lease_epoch = BigEpoch(required=True, readonly=True)
    dispatch_ref = fields.Char(readonly=True)
    dispatch_token_hash = fields.Char(readonly=True, groups='base.group_system')
    dispatch_authorized_at = fields.Datetime(readonly=True)
    ticket_issued_at = fields.Datetime(readonly=True)
    actual_minor = fields.Char(readonly=True)
    policy_violation = fields.Char(readonly=True)
    reservation_ids = fields.One2many('smb.operation.reservation', 'operation_id', readonly=True)

    _semantic_unique = models.Constraint('UNIQUE(semantic_key)', 'This business intent already has an operation.')
    _dispatch_unique = models.Constraint('UNIQUE(dispatch_ref)', 'The dispatch is already assigned.')

    def _as_payload(self):
        record = self._scope()
        return {'operation_ref': record.public_id, 'goal_ref': record.goal_id.public_id,
                'status': record.status, 'revision': record.revision, 'semantic_key': record.semantic_key,
                'payload': record.payload, 'payload_hash': record.payload_hash,
                'dispatch_ref': record.dispatch_ref or None, 'dispatch_authorized_at': iso(record.dispatch_authorized_at),
                'actual_minor': record.actual_minor or None, 'policy_violation': record.policy_violation or None,
                'reservation_state': record.reservation_ids.state if record.reservation_ids else None,
                'boundary': dict(BOUNDARY)}
