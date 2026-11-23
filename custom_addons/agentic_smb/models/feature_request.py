from odoo import api, fields, models

from .control_record import ControlError, atomic, identifier, now


class FeatureRequest(models.Model):
    _name = 'smb.feature.request'
    _inherit = 'smb.control.record'
    _description = '고객 기능 요청'

    request_text = fields.Text(required=True, readonly=True, string='요청 내용')
    reason = fields.Text(required=True, readonly=True, string='지원하지 않는 이유')
    source_kind = fields.Selection([('studio_authoring', 'Studio 제작'), ('workflow_chat', '업무 흐름 제작 대화')],
                                   required=True, readonly=True)
    source_ref = fields.Char(required=True, readonly=True)
    observed_at = fields.Datetime(required=True, readonly=True)

    _source_unique = models.Constraint('UNIQUE(source_kind, source_ref)', 'The same source can create one feature request.')

    @api.model
    @atomic
    def _record_unsupported(self, store, source_kind, source_ref, text, reason):
        store.ensure_one()
        store.check_access('read')
        if store.company_id not in self.env.companies or self.env.user not in store.sudo().member_ids:
            raise ControlError('store_unavailable', 403)
        identifier(source_ref)
        if source_kind not in ('studio_authoring', 'workflow_chat') or any(
                not isinstance(item, str) or not 1 <= len(item.strip()) <= 1600 for item in (text, reason)):
            raise ControlError('invalid_feature_request', 422)
        existing = self.sudo().search([('source_kind', '=', source_kind), ('source_ref', '=', source_ref)], limit=1)
        if existing:
            if existing.store_id != store or (existing.request_text, existing.reason) != (text.strip(), reason.strip()):
                raise ControlError('feature_request_conflict')
            return existing.with_env(self.env)
        return self._make(store, {'source_kind': source_kind, 'source_ref': source_ref, 'request_text': text.strip(),
                                  'reason': reason.strip(), 'observed_at': now(self.env)})
