from odoo import fields, models


class DataSchemaChange(models.Model):
    _name = 'smb.data.schema.change'
    _inherit = 'smb.control.record'
    _description = '자료 가져오기로 만든 사용자 정의 항목'
    _order = 'id desc'

    session_ref = fields.Char(required=True, readonly=True, index=True)
    target_model = fields.Char(required=True, readonly=True, index=True)
    registry_model = fields.Char(required=True, readonly=True)
    registry_record_id = fields.Integer(required=True, readonly=True)
    name = fields.Char(required=True, readonly=True)
    state = fields.Selection([('active', '사용'), ('hidden', '숨김')], default='active', required=True, readonly=True)
