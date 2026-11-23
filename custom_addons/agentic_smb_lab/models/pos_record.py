from uuid import uuid4

from odoo import api, fields, models
from odoo.exceptions import AccessError


BOUNDARY = {
    'provider': 'synthetic',
    'target_kind': 'synthetic_projection',
    'accounting_posted': False,
    'stock_moved': False,
    'external_api_called': False,
}


class SmbPosRecord(models.AbstractModel):
    _name = 'smb.pos.record'
    _description = 'Private synthetic POS processing record'
    _check_company_auto = True
    _rec_name = 'public_id'

    public_id = fields.Char(required=True, readonly=True, copy=False, index=True)
    connection_id = fields.Many2one('smb.connector.connection', required=True, readonly=True, ondelete='restrict', check_company=True, index=True)
    store_id = fields.Many2one('smb.store', required=True, readonly=True, ondelete='restrict', check_company=True, index=True, string='사업장')
    company_id = fields.Many2one('res.company', required=True, readonly=True, ondelete='restrict', index=True)

    _public_id_unique = models.Constraint('UNIQUE(public_id)', 'The processing reference must be unique.')

    @api.model_create_multi
    def create(self, vals_list):
        raise AccessError(self.env._('Processing records can only be created by the synthetic POS service.'))

    def write(self, vals):
        raise AccessError(self.env._('Processing records cannot be edited directly.'))

    def unlink(self):
        raise AccessError(self.env._('Processing records cannot be deleted.'))

    def _create_internal(self, vals):
        # Callers supply only validated, server-built scalar values after connection ACL checks.
        return super(SmbPosRecord, self.sudo()).create(dict(vals, public_id=str(uuid4()))).with_env(self.env)

    def _write_internal(self, vals):
        # Internal state transitions never accept raw request dictionaries.
        return super(SmbPosRecord, self.sudo()).write(vals)

    def _check_read_scope(self):
        self.ensure_one()
        self.check_access('read')
        self.store_id.check_access('read')
