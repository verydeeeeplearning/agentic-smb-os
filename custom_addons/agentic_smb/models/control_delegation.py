from odoo import fields, models

from .control_record import BOUNDARY, ControlError, now, role


class SmbDelegation(models.Model):
    _name = 'smb.delegation'
    _inherit = 'smb.control.record'
    _description = 'I2 scoped synthetic delegation'

    grantor_id = fields.Many2one('res.users', required=True, readonly=True, ondelete='restrict')
    budget_id = fields.Many2one('smb.budget.account', required=True, readonly=True, ondelete='restrict', check_company=True)
    permitted_action_keys = fields.Json(required=True, readonly=True)
    allowed_counterparty_refs = fields.Json(required=True, readonly=True)
    amount_limit_minor = fields.Char(required=True, readonly=True)
    valid_from = fields.Datetime(required=True, readonly=True)
    valid_until = fields.Datetime(required=True, readonly=True)
    status = fields.Selection([('active', '유효'), ('revoked', '철회'), ('expired', '만료')], required=True, readonly=True)
    revision = fields.Integer(required=True, readonly=True)
    revoked_at = fields.Datetime(readonly=True)
    reason = fields.Char(readonly=True)

    _time_valid = models.Constraint('CHECK(valid_until > valid_from)', 'The delegation period must be valid.')

    def _revoke(self, expected_revision, reason):
        role(self.env, 'manager')
        delegation = self._scope()
        delegation._lock()
        if delegation.status == 'revoked':
            return delegation
        if type(expected_revision) is not int or expected_revision != delegation.revision or not isinstance(reason, str):
            raise ControlError('revision_conflict')
        delegation._set({'status': 'revoked', 'revision': delegation.revision + 1, 'revoked_at': now(self.env), 'reason': reason[:256]})
        delegation._event('delegation.revoked', {'delegation_ref': delegation.public_id})
        return delegation

    def action_revoke(self):
        self.ensure_one()
        self._revoke(self.revision, '사용자 철회')
        return True

    def _as_payload(self):
        record = self._scope()
        return {'delegation_ref': record.public_id, 'status': record.status, 'revision': record.revision,
                'budget_ref': record.budget_id.public_id, 'boundary': dict(BOUNDARY)}
