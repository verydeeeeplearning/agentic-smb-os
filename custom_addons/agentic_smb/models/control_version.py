from odoo import fields, models


class SmbAgentVersion(models.Model):
    _name = 'smb.agent.version'
    _inherit = 'smb.control.record'
    _description = 'Immutable I2 synthetic agent asset'

    name = fields.Char(required=True, readonly=True)
    definition = fields.Json(required=True, readonly=True)
    artifact_hash = fields.Char(required=True, readonly=True)
    execution_mode = fields.Selection([('synthetic', '합성 실행')], required=True, readonly=True)
    publication_kind = fields.Char(required=True, readonly=True)

    def _set(self, values):
        raise ValueError('Agent versions are immutable.')
